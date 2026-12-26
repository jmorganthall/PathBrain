"""Shotgun Sweep: a fast, supervised, foreground sweep of shaper parameters.

Kicked off on demand (not window-gated like ``experiment.py``): for each variant in
a quantum × target grid it applies the value for real, lets it settle, runs the
normal benchmark suite, records the score, and — always, in a ``finally`` — restores
the pre-sweep baseline. A background thread drives it; the scheduler yields while a
sweep is ``active()`` so benchmark runs never overlap. The ``Sweep`` DB row persists
the baseline so a crash mid-sweep can still restore the firewall on startup
(``reconcile_interrupted_sweeps``).
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from sqlalchemy import select

from . import coordinator, frozen
from .config_store import get_config
from .database import session_scope
from .duel import _run_overall
from .firewall_write import apply_changes
from .logging_config import get_logger
from .methodology import ensure_current_methodology
from .session_runtime import describe_failure
from .models import Run, RunStatus, Sweep, SweepStatus
from .providers import get_provider
from .runner import create_run, execute_run
from .settings_profile import normalize
from .shaper_fields import NEVER_ABOVE_LIVE, SWEEPABLE_FIELDS, above_live, format_display, format_value

log = get_logger("sweep")

# A broad sweep is fine; a runaway grid is not. Cap the variant count.
MAX_VARIANTS = 64

# Single sweep at a time. Module state coordinates with the scheduler thread.
_state: dict = {"active": False, "sweep_id": None, "cancel": None, "thread": None}


def active() -> bool:
    return bool(_state.get("active"))


def active_sweep_id() -> int | None:
    return _state.get("sweep_id") if active() else None


# ── pure helpers (unit-tested) ───────────────────────────────────────────────


def _value_range(spec: dict) -> list[float]:
    """Inclusive numeric range [min, max] by step, robust to float drift."""
    lo, hi, step = float(spec["min"]), float(spec["max"]), float(spec["step"])
    if step <= 0 or hi < lo:
        return [lo]
    out: list[float] = []
    i = 0
    while True:
        v = lo + i * step
        if v > hi + 1e-9 or len(out) >= MAX_VARIANTS + 1:
            break
        out.append(round(v, 6))
        i += 1
    return out


def _param_combos(spec: dict) -> list[dict]:
    """Cartesian product of the enabled sweepable parameters' value ranges.

    Iterates the shaper-field registry's ``SWEEPABLE_FIELDS`` and formats each field's
    values per the registry (ints, or ``"<n>ms"`` for unit fields) — so adding a sweepable
    field is one registry entry, not a hardcoded branch here. Returns ``[]`` when nothing
    is enabled.
    """
    dims: list[tuple[str, list]] = []
    for key in SWEEPABLE_FIELDS:
        p = spec.get(key) or {}
        if p.get("enabled"):
            dims.append((key, [format_value(key, v) for v in _value_range(p)]))
    if not dims:
        return []
    combos: list[dict] = [{}]
    for name, vals in dims:
        combos = [{**v, name: val} for v in combos for val in vals]
    return combos


def generate_variants(spec: dict) -> list[dict]:
    """All sweep variants: the parameter grid applied to each selected pipe.

    ``spec`` adds an optional ``"pipes": [{"uuid", "label"}, …]`` — when present, each
    parameter combo is run on *each* pipe (one pipe varied at a time, others left at
    baseline), so sweeping 3 quantum values across 2 pipes yields 6 variants. Without
    ``pipes`` it's the legacy single-pipe behavior (the run's ``pipe_uuid``). Returns
    ``[]`` when no parameter is enabled.
    """
    combos = _param_combos(spec)
    if not combos:
        return []
    pipes = spec.get("pipes") or []
    if not pipes:
        return combos  # legacy: single pipe (sweep.pipe_uuid)
    return [
        {**c, "pipe_uuid": p.get("uuid"), "pipe_label": p.get("label")}
        for p in pipes
        for c in combos
    ]


#: Iterations a sweep variant runs by default — one `runner.CHUNK_ITERATIONS` block, the
#: same length as Explore's "Test now". Two was the default for years, and a 13-variant
#: sweep at two iterations minted thirteen permanent field members too thin for anything
#: to rank or race (the review's E10).
DEFAULT_SWEEP_ITERATIONS = 5


def estimate(variants: list[dict], iterations: int, dwell_s: float, per_iteration_ms: float | None) -> dict:
    """Total variants + wall-clock ETA (None until we have a per-iteration timing)."""
    per_variant_ms = (dwell_s * 1000.0) + iterations * (per_iteration_ms or 0.0)
    eta = round(len(variants) * per_variant_ms, 1) if per_iteration_ms else None
    return {"total_variants": len(variants), "eta_ms": eta}


# ── baseline / apply ─────────────────────────────────────────────────────────


def _pipe_label(cfg) -> str | None:
    extra = cfg.extra or {}
    return extra.get("description") or extra.get("pipe") or extra.get("direction")


def _baseline(provider, pipe_uuid: str | None = None) -> dict:
    """Snapshot every pipe's current quantum + target (keyed by uuid), so any pipe a
    variant touches can be restored. Keeps the primary pipe's quantum/target at the
    top level for back-compat with the single-pipe display/restore path."""
    configs = provider.discover()
    pipes: dict[str, dict] = {}
    for c in configs:
        uuid = (c.extra or {}).get("uuid")
        if uuid:
            pipes[uuid] = {**{k: getattr(c, k, None) for k in SWEEPABLE_FIELDS}, "label": _pipe_label(c)}
    primary = None
    if pipe_uuid:
        primary = next((c for c in configs if (c.extra or {}).get("uuid") == pipe_uuid), None)
    primary = primary or (configs[0] if configs else None)
    return {
        "pipes": pipes,
        # Top-level baseline of each sweepable field for the legacy single-pipe restore path.
        **{k: (getattr(primary, k, None) if primary else None) for k in SWEEPABLE_FIELDS},
        "settings": normalize(configs),
    }


def _changes(pipe_uuid: str | None, values: dict) -> list[dict]:
    """One change per sweepable field present in ``values`` (``None`` values are dropped
    by ``firewall_write``)."""
    return [{"pipe_uuid": pipe_uuid or None, "param": key, "value": values.get(key)}
            for key in SWEEPABLE_FIELDS if key in values]


def drop_above_live(variants: list[dict], baseline: dict, pipe_uuid: str | None) -> tuple[list[dict], list[dict]]:
    """Split ``variants`` into (kept, dropped): a variant is dropped when it would raise a
    ``never_above_live`` field (bandwidth) past the value its pipe is on now."""
    kept: list[dict] = []
    dropped: list[dict] = []
    for v in variants:
        uuid = v.get("pipe_uuid") or pipe_uuid
        live = (baseline.get("pipes") or {}).get(uuid) if uuid else None
        if live is None:
            live = baseline
        if any(above_live(k, v[k], live.get(k)) for k in SWEEPABLE_FIELDS if k in v):
            dropped.append(v)
        else:
            kept.append(v)
    return kept, dropped


def _label(variant: dict, pipe_label: str | None = None) -> str:
    parts = []
    if pipe_label:
        parts.append(str(pipe_label))
    # One short tag per swept field present (e.g. q1514 t5ms), in registry order. The variant
    # value is the bare wire number; format_display re-adds the unit for the human label.
    for key in SWEEPABLE_FIELDS:
        val = variant.get(key)
        if val is not None:
            parts.append(f"{key[0]}{format_display(key, val)}")
    return "sweep · " + " ".join(parts)


def _restore_changes(baseline: dict, uuid: str | None) -> list[dict]:
    """The changes that put one pipe back to its baseline value for every sweepable field."""
    base = (baseline.get("pipes") or {}).get(uuid) if uuid else None
    if base is None:  # legacy baseline (no per-pipe map): use the top-level values
        base = baseline
    return _changes(uuid, {key: base.get(key) for key in SWEEPABLE_FIELDS})


def baseline_restore_changes(baseline: dict, pipe_uuid: str | None) -> list[dict]:
    """Every change needed to put the whole sweep back to its baseline — one switch."""
    pipes = baseline.get("pipes") or {}
    if pipes:
        return [ch for uuid in pipes for ch in _restore_changes(baseline, uuid)]
    return _changes(pipe_uuid, {key: baseline.get(key) for key in SWEEPABLE_FIELDS})


def _run_sops(run_id: int) -> float | None:
    """The variant run's score: its versioned Score under the current methodology (the
    persisted Overall), not ``run.score.sops``, which a re-grade overwrites in place. A
    run with no Score row for that version reads as missing (None), as in the duel's
    reader; the results ranking and apply-best already skip None variants."""
    with session_scope() as session:
        version = ensure_current_methodology(session, get_config(session)).version
    return _run_overall(run_id, version)


def _restore(provider, sweep_id: int) -> None:
    """Restore every swept pipe to its baseline quantum + target (best-effort)."""
    try:
        with session_scope() as session:
            sw = session.get(Sweep, sweep_id)
            baseline = (sw.baseline or {}) if sw else {}
            dry_run = sw.dry_run if sw else False
            pipe_uuid = sw.pipe_uuid if sw else None
        apply_changes(provider, baseline_restore_changes(baseline, pipe_uuid), dry_run=dry_run)
        log.info("Sweep %s: restored baseline", sweep_id)
    except Exception:  # noqa: BLE001 — never raise out of cleanup
        log.exception("Sweep %s: baseline restore failed", sweep_id)


def _wait_for_idle(cancel: threading.Event, timeout_s: float = 120.0) -> None:
    """Wait until no run is RUNNING/PENDING (e.g. a scheduler run finishing)."""
    start = time.time()
    while time.time() - start < timeout_s:
        if cancel.is_set():
            return
        with session_scope() as session:
            busy = session.scalar(
                select(Run.id).where(Run.status.in_([RunStatus.RUNNING, RunStatus.PENDING])).limit(1)
            )
        if busy is None:
            return
        time.sleep(2.0)


# ── lifecycle ────────────────────────────────────────────────────────────────


def start(spec: dict, iterations: int, dwell_s: float, dry_run: bool, pipe_uuid: str | None) -> int:
    """Validate, snapshot the baseline, create the Sweep row, and launch the driver.

    Raises ``RuntimeError`` if a sweep is already running, ``ValueError`` for an
    invalid spec, or propagates provider discovery errors.
    """
    frozen.refuse("sweep")
    if active():
        raise RuntimeError("A sweep is already running.")
    variants = generate_variants(spec)
    if not variants:
        raise ValueError("Enable at least one parameter with a valid range.")
    if len(variants) > MAX_VARIANTS:
        raise ValueError(f"{len(variants)} variants exceeds the cap of {MAX_VARIANTS}.")

    provider = get_provider()
    baseline = _baseline(provider, pipe_uuid)  # may raise (discovery) — surfaced to caller
    variants, skipped = drop_above_live(variants, baseline, pipe_uuid)
    if not variants:
        raise ValueError(
            "Every variant would raise a pipe's bandwidth above the rate it is on now. "
            "A sweep only ever lowers bandwidth: above the real line rate the shaper stops "
            "shaping, and the live rate is the highest one PathBrain can vouch for."
        )
    if skipped:
        log.info("Sweep: dropped %d variant(s) that would raise bandwidth above the live rate", len(skipped))

    with session_scope() as session:
        sweep = Sweep(
            status=SweepStatus.PENDING,
            dry_run=dry_run,
            iterations=iterations,
            dwell_s=dwell_s,
            pipe_uuid=pipe_uuid,
            spec={**spec, "variants": variants, "skipped_above_live": skipped},
            baseline=baseline,
            total_variants=len(variants),
            completed_variants=0,
            results=[],
        )
        session.add(sweep)
        session.flush()
        sweep_id = sweep.id

    cancel = threading.Event()
    _state.update({"active": True, "sweep_id": sweep_id, "cancel": cancel})
    thread = threading.Thread(target=_drive, args=(sweep_id,), name="pathbrain-sweep", daemon=True)
    _state["thread"] = thread
    thread.start()
    log.info("Sweep %s started: %s variant(s), dry_run=%s", sweep_id, len(variants), dry_run)
    return sweep_id


def cancel(sweep_id: int) -> bool:
    """Signal the active sweep to stop after the current variant (it then restores)."""
    if _state.get("sweep_id") == sweep_id and _state.get("cancel") is not None:
        _state["cancel"].set()
        return True
    return False


def _drive(sweep_id: int) -> None:
    provider = get_provider()
    cancel_evt: threading.Event = _state["cancel"]
    final_status = SweepStatus.COMPLETE
    err: str | None = None
    try:
        # Hold the coordination lock for the whole sweep (apply → benchmark →
        # restore) so no other firewall/benchmark session overlaps it. Queues
        # behind any in-progress session.
        with coordinator.hold(f"sweep#{sweep_id}"):
            try:
                _wait_for_idle(cancel_evt)
                with session_scope() as session:
                    sw = session.get(Sweep, sweep_id)
                    sw.status = SweepStatus.RUNNING
                    sw.started_at = datetime.now(timezone.utc)
                    variants = list((sw.spec or {}).get("variants") or [])
                    iterations, dwell_s, dry_run, pipe_uuid = (
                        sw.iterations, sw.dwell_s, sw.dry_run, sw.pipe_uuid
                    )
                    baseline = dict(sw.baseline or {})
                    results = list(sw.results or [])

                last_pipe: str | None = None
                for idx, variant in enumerate(variants):
                    if cancel_evt.is_set():
                        final_status = SweepStatus.CANCELLED
                        break
                    # Each variant varies ONE pipe; reset the previously-varied pipe to
                    # its baseline first so only this variant's pipe is off-baseline.
                    pipe = variant.get("pipe_uuid") or pipe_uuid
                    pipe_label = variant.get("pipe_label")
                    # One switch: the previous pipe back to baseline and this variant's
                    # values, with a single shaper reload.
                    switch: list[dict] = []
                    if last_pipe is not None and last_pipe != pipe:
                        switch += _restore_changes(baseline, last_pipe)
                    switch += _changes(pipe, variant)
                    apply_changes(provider, switch, dry_run=dry_run)
                    last_pipe = pipe
                    # Let the change settle (and serve as a cancel checkpoint).
                    if dwell_s > 0 and cancel_evt.wait(dwell_s):
                        final_status = SweepStatus.CANCELLED
                        break

                    run_id = create_run(
                        label=_label(variant, pipe_label),
                        notes=f"Shotgun sweep #{sweep_id} variant {idx + 1}/{len(variants)}",
                        iterations=iterations,
                    )
                    execute_run(run_id)  # blocking; captures the applied settings onto the run
                    results.append(
                        {
                            "index": idx,
                            # Every swept field's value (quantum/target + any future field).
                            **{k: variant.get(k) for k in SWEEPABLE_FIELDS},
                            "pipe_uuid": pipe, "pipe_label": pipe_label,
                            "run_id": run_id, "sops": _run_sops(run_id),
                        }
                    )
                    with session_scope() as session:
                        sw = session.get(Sweep, sweep_id)
                        sw.completed_variants = idx + 1
                        sw.results = results
            except Exception as exc:  # noqa: BLE001 — record + restore, never crash the thread
                log.exception("Sweep %s failed", sweep_id)
                final_status = SweepStatus.FAILED
                err = describe_failure(exc)
            finally:
                _restore(provider, sweep_id)
    finally:
        with session_scope() as session:
            sw = session.get(Sweep, sweep_id)
            if sw is not None:
                sw.status = final_status
                sw.error = err
                sw.finished_at = datetime.now(timezone.utc)
        _state.update({"active": False, "sweep_id": None, "cancel": None})
        log.info("Sweep %s finished: %s", sweep_id, final_status.value)


def reconcile_interrupted_sweeps() -> int:
    """Restore the baseline for any sweep left RUNNING by a previous process.

    Called once at startup, like ``runner.reconcile_interrupted_runs``. The driving
    thread is gone, so the firewall may be stranded on a test value — set it back.
    """
    provider = None
    restored = 0
    with session_scope() as session:
        sweeps = session.scalars(
            select(Sweep).where(Sweep.status.in_([SweepStatus.RUNNING, SweepStatus.PENDING]))
        ).all()
        for sw in sweeps:
            baseline = sw.baseline or {}
            if not sw.dry_run:
                try:
                    provider = provider or get_provider()
                    # Every sweepable field, not a hard-coded quantum + target: a sweep
                    # over CoDel interval used to be left stranded on its test value.
                    apply_changes(provider, baseline_restore_changes(baseline, sw.pipe_uuid))
                except Exception:  # noqa: BLE001
                    log.exception("Sweep %s: restore on reconcile failed", sw.id)
            sw.status = SweepStatus.FAILED
            sw.error = "Interrupted — service restarted mid-sweep; baseline restored (best-effort)."
            sw.finished_at = datetime.now(timezone.utc)
            restored += 1
    if restored:
        log.warning("Reconciled %s interrupted sweep(s); baseline restored", restored)
    return restored
