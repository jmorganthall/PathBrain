"""Crown follower: keep the firewall on the crowned "best" profile as it changes.

The Settings-Impact crown (``compute_profiles`` → ``best_fingerprint``) is the confident
profile — total iterations ≥ ``correlation.min_iterations`` — with the highest Overall.
This module makes that verdict *actionable*: whenever a check runs (see the event-driven
design below) it will

1. **Track** — recompute the standings and, when the crown differs from the last one
   recorded, write a ``CrownEvent`` ledger row. The ledger powers the crown-**churn**
   statistics (``stats``): how often the best profile changes, how long a reign lasts.
   Tracking is read-only and always on, so the stat accrues *before* the user ever arms
   the follower — exactly the number they need to decide whether auto-following would
   thrash the firewall.
2. **Follow** (only when config ``crown_follow.enabled``) — if the firewall isn't
   semantically on the crown (``plan_apply`` finds writable diffs), apply the crown's
   writable fields via ``provider.apply()`` under the coordination lock. This is a
   one-way write, exactly like the Settings-Impact "Apply this profile" button — there
   is no baseline to restore, because *being on the crown* is the desired steady state.
   Three profiles are never auto-applied: the collapsed **"SQM off"** profile (the follower
   must not disable shaping — that's the baseline test's supervised job), one that would run a pipe
   **slower** than it runs now (that slows every download, so it waits for a person's press) and any profile
   **unreachable** from the live environment (differs in a non-writable field, the same
   ``environment_signature`` guard the challenger race uses).

When the PC's pairs decide, whoever is in front is applied, by any margin: switching costs nothing,
and if the lead moves back, so does the firewall (Josh, 2026-12-27).

The apply is deliberately **mirror, no hysteresis**: the crown itself has none (the
profile that wins, wins — see ``settings_profile``), and the follower just keeps the
firewall on whoever that is. The churn ledger is what tells the user whether that
verdict is stable enough to hand the keys to; ``co_leaders``/``crown_confidence`` on the
profiles response show whether a flip was signal or noise.

**Event-driven, not polled.** The crown can only move when new data lands (a run
completes) or the grading changes (methodology / re-grade), so the follower doesn't sit
on a hot timer. The runner calls ``notify_run_complete`` as each run finishes (a pure
in-memory queue); on the next scheduler tick a **quick filter** (``_needs_full_check``)
decides whether that run could have moved the crown. Under the current ``weighted``
crown, profiles' Overalls are independent — a run changes exactly one profile — so the
filter recomputes just that profile's Overall (one indexed query, ``_profile_overall``)
and compares it against the cached crown/runner-up from the last full check. Only when
the filter can't rule movement out does the full ``compute_profiles`` verdict run
(which also records the ledger row and performs the apply). Percentile-corner
methodologies are field-relative (one run can move every profile's Overall), so there
the filter always escalates — still only on run completion, never on a clock. A slow
**backstop** full check (``crown_follow.interval_minutes``, default 6h) catches what
events can't see: re-grades finishing, external firewall edits between runs, config
changes. Quiet scheduler ticks cost zero I/O (an in-memory flag test).

Concurrency: checks run on the scheduler thread and take the coordination lock
non-blocking (``try_hold``) for the write — a busy pipeline defers the apply and the
follower retries shortly after (``RETRY_SECONDS``) rather than queueing behind a long
sweep. A crash mid-apply needs no reconciliation (nothing to restore), and re-applying
the crown is a no-op.
"""
from __future__ import annotations

import threading
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from statistics import mean, median
from typing import Literal

from sqlalchemy import select

from . import coordinator
from .config_store import get_config
from .database import session_scope
from .logging_config import get_logger
from .methodology import (
    ensure_current_methodology,
    overall_method,
    overall_metrics,
    overall_weights,
    weighted_score,
)
from .domain.churn import Churn, ChurnEntry
from .models import CrownEvent
from .profile_test import _apply_all
from .providers import get_provider
from .shaper_fields import rate_bits
from .settings_profile import (
    SQM_OFF_FINGERPRINT,
    environment_signature,
    fingerprint,
    normalize,
    plan_apply,
)

log = get_logger("crown_follower")

# Module state: backstop bookkeeping, the last check's result for status display, and the
# quick-filter cache (the last full check's verdict — crown fp/Overall, runner-up Overall,
# and the methodology/config it was computed under).
_state: dict = {
    "last_full_check": 0.0,
    "backstop_s": None,  # cached backstop interval; None until the first config read
    "retry_at": None,    # soon-retry after a deferred/failed apply
    "last_result": None,
    "cache": None,
}
# Fingerprints of runs completed since the last evaluation (pure memory; the runner
# appends, the scheduler tick drains). Guarded by its own lock — never blocks a run.
_pending: list[str | None] = []
_pending_lock = threading.Lock()
# One check at a time (scheduler tick vs. a manual "sync now" from the API).
_check_lock = threading.Lock()

MIN_INTERVAL_MINUTES = 5
# How soon to retry a full check whose apply was deferred (coordinator busy) or failed —
# instead of waiting out the multi-hour backstop.
RETRY_SECONDS = 120


def _follow_config(session) -> dict:
    cfg = get_config(session).get("crown_follow", {}) or {}
    try:
        interval = float(cfg.get("interval_minutes", 360) or 360)
    except (TypeError, ValueError):
        interval = 360.0
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "interval_minutes": max(interval, MIN_INTERVAL_MINUTES),
    }


def _compute_field(session) -> dict:
    """The full Settings-Impact standings (lazy import — routes_settings imports widely)."""
    from .api.routes_settings import compute_profiles

    return compute_profiles(session, complete_only=True, include_weather=False)


def _last_change(session) -> tuple[str | None, str | None]:
    """(fingerprint, label) of the most recently *recorded* crown (None if never tracked)."""
    row = session.scalars(
        select(CrownEvent).where(CrownEvent.kind == "change").order_by(CrownEvent.id.desc())
    ).first()
    return (row.fingerprint, row.label) if row else (None, None)


def notify_run_complete(fingerprint: str | None) -> None:
    """Called by the runner as a run completes: queue a cheap crown re-evaluation for the
    next scheduler tick. Pure memory — never blocks or fails the finishing run."""
    with _pending_lock:
        _pending.append(fingerprint)


def _grade_medians(
    med: dict[str, float], iters: int,
    crown_metrics: list[str], crown_required: list[str], weights: dict,
) -> tuple[float | None, int]:
    """The weighted-crown grade from one profile's **median** subscore per metric.

    The single place the crown grade is formed, and the single place its rounding is
    decided — so a grade taken from a stored rollup and one taken from a fresh scan of the
    runs are the same arithmetic, not two implementations that agree until one is edited.
    """
    med = {m: round(v, 2) for m, v in med.items() if v is not None}
    if any(med.get(m) is None for m in crown_required):
        return None, iters
    return weighted_score([(med.get(m), float(weights.get(m, 1.0))) for m in crown_metrics]), iters


def _grade_samples(
    samples: dict[str, list[float]], iters: int,
    crown_metrics: list[str], crown_required: list[str], weights: dict,
) -> tuple[float | None, int]:
    """The weighted-crown grade for one profile's collected subscore samples.

    Shared by the single- and many-profile accessors so the two can never drift into
    grading the same runs differently.
    """
    return _grade_medians(
        {m: median(vs) for m, vs in samples.items() if vs},
        iters, crown_metrics, crown_required, weights,
    )


def _collect(rows, crown_metrics: list[str]) -> tuple[dict[str, list[float]], int]:
    """Accumulate ``(iterations, subscores, comparability)`` rows into samples + iterations.

    Still the shape the explore ledger reads: it filters each run by ``created_at`` before
    grading, so it needs the runs themselves rather than a profile-level rollup. The crown
    accessors read ``profile_aggregates`` instead.
    """
    iters = 0
    samples: dict[str, list[float]] = {}
    for iterations, subscores, comparability in rows:
        if comparability == "incomparable":
            continue
        iters += int(iterations or 1)
        for m in crown_metrics:
            v = (subscores or {}).get(m)
            if v is not None:
                samples.setdefault(m, []).append(float(v))
    return samples, iters


def _profile_overall(
    session, fp: str | None, version: str,
    crown_metrics: list[str], crown_required: list[str], weights: dict,
) -> tuple[float | None, int]:
    """``(overall, iterations)`` for **one** profile under the current *weighted* crown —
    the same median-subscore weighted average ``compute_profiles`` grades, over just this
    profile's comparable runs. Delegates to the batched accessor rather than keeping a
    second query of its own: this runs on the crown follower's quick filter after *every*
    completed run, so it is the hottest caller of the rollup and the one that most needs
    the two paths to be the same path."""
    if not fp:
        return None, 0
    return profile_overalls(
        session, [fp], version, crown_metrics, crown_required, weights
    ).get(fp, (None, 0))


def profile_overalls(
    session, fingerprints, version: str,
    crown_metrics: list[str], crown_required: list[str], weights: dict,
) -> dict[str, tuple[float | None, int]]:
    """The same grade for **many** profiles, off the per-profile rollup.

    Three layers of this have been peeled back, and the order tells the story. It began as
    ``_profile_overall`` in a loop — an N+1, 143 round trips on a 150-profile ledger. One
    batched ``IN (...)`` fixed the round trips but still decoded a JSON document per run in
    all of history to read three numbers. Extracting those in SQL cut that 3.8x but left the
    cost proportional to *every run ever taken*, for a question about ~150 profiles that
    never grew.

    So it now reads ``profile_aggregates``, which answers in one row per profile and
    verifies each against what it should have been built from. The grade itself is still
    ``_grade_medians`` over the same medians, so the answer is unchanged — only the number
    of rows it took to get there.
    """
    wanted = [fp for fp in dict.fromkeys(fingerprints) if fp]
    if not wanted:
        return {}
    from . import profile_aggregates

    rolled = profile_aggregates.medians(session, version, wanted)
    out: dict[str, tuple[float | None, int]] = {}
    for fp in wanted:
        med, iters = rolled.get(fp, ({}, 0))
        out[fp] = _grade_medians(med, iters, crown_metrics, crown_required, weights)
    return out


def _needs_full_check(fp: str | None) -> tuple[bool, str]:
    """The cheap post-run filter: could the run that just completed on ``fp`` have moved
    the crown — or does the follower owe the firewall a write? Exact under a ``weighted``
    crown (profile Overalls are independent, so only ``fp``'s own standing changed);
    anything it can't rule out cheaply escalates to the full check. Ties escalate too
    (``<=``/``>=``), since the crown's exact-tie break (iterations, recency) needs the
    full field."""
    from . import lab, verdict

    with session_scope() as session:
        if lab.lab_config(get_config(session)).decides_crown:
            leader = verdict.current(session, None).fingerprint
            moved = leader != verdict.crown_fingerprint(session)
            return moved, "the PC's pairs put another profile in front" if moved else "the same profile is in front"
    cache = _state.get("cache")
    if not cache:
        return True, "no cached standings yet"
    with session_scope() as session:
        config = get_config(session)
        methodology = ensure_current_methodology(session, config)
        min_iter = int((config.get("correlation", {}) or {}).get("min_iterations", 15) or 15)
        if (
            cache.get("methodology_version") != methodology.version
            or cache.get("min_iterations") != min_iter
        ):
            return True, "methodology or confidence bar changed"
        definition = methodology.definition or {}
        if overall_method(definition) != "weighted":
            # A percentile-corner crown is field-relative: one run re-ranks every profile,
            # so there is no sound incremental shortcut — always take the full verdict.
            return True, "field-relative (corner) crown"
        if fp is None:
            # A run that captured no settings joins no profile and can't move the crown.
            return False, "run has no settings fingerprint"
        crown_fp = cache.get("crown_fp")
        on_crown_fps = {f for f in (crown_fp, cache.get("crown_live_fp")) if f}
        if _follow_config(session)["enabled"] and crown_fp and fp not in on_crown_fps:
            # Following is armed yet a run measurably happened off-crown — the firewall
            # drifted or an engine raced other profiles; the full check re-applies.
            return True, "firewall was off the crown while following"
        crown_metrics, crown_required = overall_metrics(definition)
        weights = overall_weights(definition)
        overall, iters = _profile_overall(
            session, fp, methodology.version, crown_metrics, crown_required, weights
        )
        if fp in on_crown_fps:
            if overall is None:
                return True, "crown Overall no longer computable"
            cache["crown_overall"] = overall  # keep the cached bar fresh
            runner_up = cache.get("runner_up_overall")
            if runner_up is not None and overall <= runner_up:
                return True, "crown fell to the runner-up"
            return False, "crown still leads"
        if crown_fp is None:
            if overall is not None and iters >= min_iter:
                return True, "first confident profile (crown was vacant)"
            return False, "no confident crown yet"
        bar = cache.get("crown_overall")
        if overall is not None and iters >= min_iter and (bar is None or overall >= bar):
            return True, "profile reached the crown's Overall"
        return False, "still below the crown"


def step() -> bool:
    """Scheduler tick entry point. Quiet ticks cost zero I/O: work happens only when a
    run completed since the last tick (event queue), a deferred apply is due a retry, or
    the slow backstop interval elapsed. Completed runs go through the quick filter first;
    the full standings recompute runs only when the filter can't rule crown movement out.

    Returns True only when the firewall was written (so the scheduler yields the tick);
    everything else returns False and monitoring proceeds normally.
    """
    now = time.time()
    with _pending_lock:
        pending = list(dict.fromkeys(_pending))
        _pending.clear()
    backstop = _state.get("backstop_s")
    retry_at = _state.get("retry_at")
    due = (
        backstop is None
        or (now - _state["last_full_check"]) >= backstop
        # While something else has the firewall a retry would only be put off again. It stays due,
        # so the first free moment between two tests is its.
        or (retry_at is not None and now >= retry_at and coordinator.owner() is None)
    )
    if not pending and not due:
        return False

    # A re-grade is rewriting the field in place: every profile it has reached is scored
    # under the current version and every profile it has not is not, so any crown read now
    # is a crown over a partial field — the one thing the follower must never write. Hold,
    # and retry soon; the re-grade pokes a full check the moment it finishes.
    regrade = _regrade_in_progress()
    if regrade is not None:
        log.info("Crown follower: holding — %s is running (the field is partial)", regrade)
        _state["retry_at"] = now + RETRY_SECONDS
        return False

    # We're doing work anyway — refresh the cached backstop interval from config.
    try:
        with session_scope() as session:
            cfg = _follow_config(session)
        _state["backstop_s"] = cfg["interval_minutes"] * 60.0
    except Exception:  # noqa: BLE001 — config read must never kill the scheduler
        log.debug("Crown follower: could not read config", exc_info=True)
        return False

    if pending and not due:
        try:
            reason = None
            for fp in pending:
                need, why = _needs_full_check(fp)
                if need:
                    reason = why
                    break
            if reason is None:
                log.debug(
                    "Crown follower: %d completed run(s), crown unaffected", len(pending)
                )
                return False
            log.info("Crown follower: full check — %s", reason)
        except Exception:  # noqa: BLE001 — a broken filter must degrade to the full check
            log.exception("Crown follower: quick check failed; falling back to full check")

    _state["last_full_check"] = now
    _state["retry_at"] = None
    try:
        result = check()
    except Exception:  # noqa: BLE001 — never let a check kill the scheduler loop
        log.exception("Crown follower check failed")
        return False
    if result.get("skipped"):
        _state["retry_at"] = now + RETRY_SECONDS
        return False
    # A deferred (pipeline busy) or failed apply retries soon, not hours away at the
    # next backstop.
    if (result.get("apply_skipped") or "").startswith("deferred") or (
        result.get("enabled") and result.get("error")
    ):
        _state["retry_at"] = now + RETRY_SECONDS
    return bool(result.get("applied"))


def poke(reason: str | None = None) -> None:
    """Make the next scheduler tick run a full check (used when config just changed, a
    re-grade / methodology switch may have re-ranked the field, or a duel just finished with a
    verdict — any change to the evidence that arrives without a run completing). ``reason``
    is logged only.

    The duel used to call ``poke("duel verdict")`` against a signature that took no argument;
    the TypeError was swallowed at debug level, so a finished duel never prompted a crown
    re-check and the ring's verdict waited for the next run or the backstop."""
    _state["last_full_check"] = 0.0
    if reason:
        log.info("Crown follower: full check requested (%s)", reason)


def check() -> dict:
    """One full tracking (+ follow, when enabled) pass. Safe to call from any thread; also
    stamps the backstop clock, so a manual sync counts as a fresh full check."""
    with _check_lock:
        _state["last_full_check"] = time.time()
        return _do_check()


def _regrade_in_progress() -> str | None:
    """The running re-grade / re-score / re-derive job as a label, or None. A field being
    rewritten in place is partial until the job ends: whatever it has reached is scored
    under the current version and whatever it has not is not, so a crown read mid-pass can
    name a profile crowned on half the history. Best-effort: an unreadable registry reads
    as nothing running (the check then proceeds as it always did)."""
    try:
        from . import jobs

        job = jobs.regrading()
    except Exception:  # noqa: BLE001
        return None
    return None if job is None else f"job #{job.id} ({job.label})"


def _do_check() -> dict:  # noqa: PLR0912, PLR0915 — one linear decision ladder
    now = datetime.now(timezone.utc)
    result: dict = {
        "checked_at": now.isoformat(),
        "enabled": False,
        "crown_fingerprint": None,
        "crown_label": None,
        "crown_changed": False,
        "live_fingerprint": None,
        "on_crown": None,
        "applied": False,
        "apply_skipped": None,
        "skipped": None,
        "error": None,
    }

    # Neither track nor follow on a partial field (see `_regrade_in_progress`): a crown
    # "change" read halfway through a re-grade is the pass's progress, not the field's
    # verdict, and would be written to the churn ledger as a change that never happened.
    regrade = _regrade_in_progress()
    if regrade is not None:
        result["skipped"] = f"{regrade} is re-grading the field; checking again when it finishes"
        _state["last_result"] = result
        return result

    with session_scope() as session:
        result["enabled"] = _follow_config(session)["enabled"]
        meth_version = ensure_current_methodology(session, get_config(session)).version
        field = _compute_field(session)
        prev_fp, prev_label = _last_change(session)

    best_fp = field.get("best_fingerprint")
    best = next(
        (p for p in field.get("profiles", []) if p.get("fingerprint") == best_fp), None
    )
    from . import verdict

    with session_scope() as session:
        governing = verdict.current(session, best_fp)
    lab_decides = governing.policy == verdict.LAB_POLICY
    if best is None and lab_decides:
        best_fp, best = prev_fp, {}  # the old scores name nobody, and the PC doesn't need them to
    elif best is None:
        # No confident crown right now (bootstrap, or a methodology change quarantined
        # history). Nothing to record — a vacancy isn't a crown change — and nothing to
        # follow. The last applied profile simply stays on the firewall.
        _cache_standings(field, meth_version, None, None)
        _state["last_result"] = result
        return result

    result["crown_fingerprint"] = best_fp
    result["crown_label"] = best.get("label") if best else prev_label
    changed = best_fp != prev_fp

    # ── The Verdict: which profile does the FOLLOWER act on? ────────────────────────
    # The pooled crown above stays the tracked statistic (ledger + churn stats). The
    # governing target — what an armed follower actually applies — is the Verdict's
    # crown, which the overnight ring decides (`crowning.resolve`). One write path.
    # With the PC deciding, no winner means nothing to follow: the pooled crown never stands in.
    target_fp = governing.fingerprint if lab_decides else governing.fingerprint or best_fp
    target_profile = next(
        (p for p in field.get("profiles", []) if p.get("fingerprint") == target_fp), None
    )
    if target_profile is None and not lab_decides:
        # The governing verdict names a profile the measured field has no row for — thin,
        # or quarantined by a methodology change — so there are no stored settings to
        # apply. Fall back to the pooled crown, and **say pooled**: reporting a duel
        # verdict while writing a profile the duel did not pick is the worst of both, and
        # it is invisible precisely when it matters (the status still reads "duel").
        governing = governing.fallen_back(
            best_fp, "pooled",
            f"the {governing.source} crown is not in the measured field "
            "(no comparable runs) — falling back to the pooled crown",
        )
        target_fp, target_profile = best_fp, best
    if target_profile is None and target_fp is not None:
        from .allday import _settings_of
        from .profile_names import names_for

        if (stored := _settings_of(target_fp)) is not None:  # the old scores have no row for it
            with session_scope() as session:
                target_profile = {"fingerprint": target_fp, "settings": stored,
                                  "label": names_for(session, [target_fp])[target_fp]}
    result["policy"] = governing.policy
    result["governing_fingerprint"] = target_fp
    result["governing_label"] = target_profile.get("label") if target_profile else None
    result["governing_source"] = governing.source
    result["governing_detail"] = governing.detail
    result["duel_champion"] = dict(governing.duel_champion) if governing.duel_champion else None
    try:  # the verdict history: one row whenever the governing answer changes
        from .methodology import ensure_current_methodology as _current_methodology

        with session_scope() as session:
            version = _current_methodology(session, get_config(session)).version
            verdict.record(session, governing, version)
    except Exception:  # noqa: BLE001 — a history row must never stop a crown check
        log.warning("Crown follower: the verdict could not be recorded", exc_info=True)

    # Where is the firewall right now? Best-effort; a discovery failure only skips the
    # follow half (tracking still records the change).
    provider = None
    live = None
    live_norm = None
    try:
        provider = get_provider()
        live = provider.discover()
        live_norm = normalize(live)
        result["live_fingerprint"] = fingerprint(live_norm)
    except Exception as exc:  # noqa: BLE001
        log.warning("Crown follower: discovery failed: %s", exc)
        result["error"] = f"discovery failed: {type(exc).__name__}: {exc}"

    target = (target_profile.get("settings") if target_profile else None) or []
    pending: list[dict] = []
    applied = False
    apply_error: str | None = None
    skip: str | None = None
    on_crown: bool | None = None

    if target_fp is None:
        skip = "the PC hasn't compared two profiles yet, so the settings in use stay"
    elif live_norm is not None:
        # "On the crown" is judged *semantically* — no remaining writable diffs and the
        # same non-writable environment — not by fingerprint hash, which is
        # format-sensitive ("5ms" vs "5") and would read a matching firewall as off-crown.
        # Exception: when either side is the collapsed "SQM off" profile the shaper params
        # are inert and invisible to plan_apply, so only the fingerprint can tell them apart.
        pending, _ = plan_apply(target, live)
        same_env = environment_signature(target) == environment_signature(live_norm)
        target_sqm_off = target_fp == SQM_OFF_FINGERPRINT or any(
            (p or {}).get("enabled") is False for p in target
        )
        live_sqm_off = result["live_fingerprint"] == SQM_OFF_FINGERPRINT
        if target_sqm_off or live_sqm_off:
            on_crown = result["live_fingerprint"] == target_fp
        else:
            on_crown = not pending and same_env
        result["on_crown"] = on_crown

        if not on_crown and result["enabled"]:
            if target_sqm_off:
                skip = "crown is the 'SQM off' profile — the follower never disables shaping"
            elif live_sqm_off:
                skip = "SQM is currently off on a pipe — the follower never toggles shaping on/off"
            elif not target:
                skip = "crown profile has no stored settings"
            elif any(_slows(c) for c in pending):
                skip = "the winner runs the line slower than now, so it waits for you to apply it"
            elif not same_env:
                skip = "unreachable: the crown differs in a non-writable field"
            else:
                try:
                    # Non-blocking: a busy pipeline (sweep/race/monitoring run) defers the
                    # apply to the next interval instead of queueing the scheduler thread.
                    with coordinator.try_hold("crown-follow"):
                        _apply_all(provider, pending)
                        live_after = provider.discover()
                        remaining, _ = plan_apply(target, live_after)
                        if remaining:
                            missed = ", ".join(
                                f"{c['label']}·{c['field']} (wanted {c.get('to')}, is {c.get('from')})"
                                for c in remaining
                            )
                            raise RuntimeError(
                                f"firewall did not accept {len(remaining)} field(s): {missed}"
                            )
                        result["live_fingerprint"] = fingerprint(normalize(live_after))
                        result["on_crown"] = True
                        applied = True
                        log.info(
                            "Crown follower applied %s crown %s (%s change(s))",
                            governing.source,
                            target_fp,
                            len(pending),
                        )
                except coordinator.CoordinatorBusy as exc:
                    skip = f"deferred: {exc}"
                except Exception as exc:  # noqa: BLE001
                    log.exception("Crown follower: apply failed")
                    apply_error = f"{type(exc).__name__}: {exc}"
        elif not on_crown:
            skip = "following disabled — crown not applied"

    result["crown_changed"] = changed and prev_fp is not None
    result["applied"] = applied
    result["apply_skipped"] = skip
    if apply_error:
        result["error"] = apply_error

    # Ledger: a "change" row per crown change (the churn stat's raw data; the first-ever
    # observation gets previous=None and only marks when tracking began), plus an "apply"
    # row when the follower wrote the firewall *without* a crown change (just enabled, or
    # the firewall had drifted off-crown).
    overall = best.get("overall")
    detail = skip if not applied else f"{len(pending)} change(s) written"
    # `applied` on a CHANGE row means "**this** crown was written to the firewall", because
    # that is how anyone reading the ledger will take it. Under a policy whose governing
    # target isn't the pooled crown, the write went somewhere else entirely, so copying the
    # flag across made the popover report *"Voyaging Echo → Eternal Emu · applied"* for a
    # profile that never touched the firewall — the pooled crown changed, and the duel
    # champion was applied. The actual write gets its own row below.
    crown_applied = applied and target_fp == best_fp
    recorded_by_change = changed and crown_applied
    crown_detail = (
        f"followed the {governing.source} crown instead ({len(pending)} change(s) written)"
        if applied and not crown_applied
        else detail
    )
    try:
        with session_scope() as session:
            if changed:
                session.add(
                    CrownEvent(
                        kind="change",
                        fingerprint=best_fp,
                        previous_fingerprint=prev_fp,
                        label=(best.get("label") or "")[:255] or None,
                        previous_label=prev_label,
                        overall=float(overall) if overall is not None else None,
                        applied=crown_applied,
                        error=apply_error,
                        detail=crown_detail,
                    )
                )
            if (applied or apply_error) and not recorded_by_change:
                session.add(
                    CrownEvent(
                        kind="apply",
                        # The apply event records what the follower actually wrote — the
                        # policy-governing target (== the pooled crown under "pooled").
                        fingerprint=target_fp,
                        previous_fingerprint=result["live_fingerprint"] if not applied else None,
                        label=((target_profile.get("label") if target_profile else None) or "")[:255] or None,
                        overall=float(overall) if overall is not None else None,
                        applied=applied,
                        error=apply_error,
                        detail=f"[{governing.source}] {detail}" if detail else detail,
                    )
                )
    except Exception:  # noqa: BLE001 — a ledger write must never fail the check
        log.exception("Crown follower: could not record crown event")

    _cache_standings(field, meth_version, best, result)
    _state["last_result"] = result
    return result


def _slows(change: dict) -> bool:
    """Would this write run a pipe slower than it runs now?"""
    if change["param"] != "download_bandwidth":
        return False
    now, new = rate_bits(change["from"]), rate_bits(change["to"], like=change["from"])
    return now is None or new is None or new < now


def _cache_standings(field: dict, meth_version: str, best: dict | None, result: dict | None) -> None:
    """Refresh the quick-filter cache from a full check's verdict: the crown + runner-up
    Overalls the cheap post-run filter compares a single profile's recomputation against,
    stamped with the methodology/config they were computed under (a mismatch invalidates)."""
    best_fp = best.get("fingerprint") if best else None
    runner_up = None
    try:
        runner_up = max(
            (
                float(p["overall"])
                for p in field.get("profiles", [])
                if p.get("confident")
                and p.get("overall") is not None
                and p.get("fingerprint") != best_fp
            ),
            default=None,
        )
    except (TypeError, ValueError):  # malformed field (unit-test stubs) — cache without it
        runner_up = None
    _state["cache"] = {
        "methodology_version": meth_version,
        "min_iterations": int(field.get("min_iterations") or 0),
        "crown_fp": best_fp,
        "crown_overall": (
            float(best["overall"]) if best and best.get("overall") is not None else None
        ),
        "runner_up_overall": runner_up,
        # Where the firewall's echo actually hashes when it sits on the crown — a run
        # completed on this fingerprint is an on-crown run even if the hash differs from
        # the stored profile's (format-sensitive echoes).
        # Only when the firewall is on the POOLED crown: ``on_crown`` is judged against the
        # governing target, and under the fused or duel policy that can be a different
        # profile. Caching its fingerprint here made every monitoring run on it read as "a
        # run on the crown", compared its pooled Overall against the pooled runner-up, and
        # escalated to a full field pass after every run — a CPU-bound pass, every five
        # minutes, for a crown that had not moved.
        "crown_live_fp": (
            (result or {}).get("live_fingerprint")
            if (result or {}).get("on_crown")
            and (result or {}).get("governing_fingerprint", best_fp) == best_fp
            else None
        ),
    }


# ── Status + statistics ───────────────────────────────────────────────────────────────


def status() -> dict:
    """The last full check's result + when it ran (module state; None before the first)."""
    last = _state.get("last_full_check") or 0.0
    return {
        "last_check_at": (
            datetime.fromtimestamp(last, tz=timezone.utc).isoformat() if last else None
        ),
        "last_result": _state.get("last_result"),
    }


def _as_utc(dt: datetime) -> datetime:
    """SQLite hands back naive datetimes; they're stored UTC (project convention)."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def stats(session, now: datetime | None = None) -> dict:
    """Crown-churn statistics — "how often does the crown change?".

    Counted on **the Verdict** (the crown Auto-apply follows), from its history
    (``verdict.history`` rows, one per changed answer), once that history exists. Until the
    first Verdict is recorded it falls back to the pooled crown's ``CrownEvent`` ledger, and
    ``basis`` says which was counted (``"verdict"`` or ``"pooled"``), so the number is never
    passed off as the other.

    * ``total_changes`` / ``changes_24h`` / ``changes_7d`` / ``changes_30d`` — real crown
      changes (the first observation, ``previous_fingerprint=None``, is when tracking
      began, not a change).
    * ``mean_reign_hours`` / ``median_reign_hours`` — over *completed* reigns: the gaps
      between consecutive ledger timestamps (tracking start → first change → … → latest
      change). ``current_reign_hours`` is the still-open reign of the sitting crown.
    * ``changes_per_day`` — changes over the tracked window (capped at the last 30 days),
      per day. The obvious "will auto-follow thrash?" number.

    Changes are *observed at check time* (after completed runs that could move the crown,
    plus the backstop audit), so a flip that reverts entirely between two checks is
    invisible — this is a sampled statistic.
    """
    from .models import VerdictRecord

    now = _as_utc(now or datetime.now(timezone.utc))
    verdicts = session.scalars(select(VerdictRecord).order_by(VerdictRecord.id.asc())).all()
    if verdicts:
        entries = [ChurnEntry(_as_utc(v.decided_at), v.fingerprint, v.previous_fingerprint, None)
                   for v in verdicts]
        # A changed source or policy with the same crown is a new answer, not a new crown.
        entries = [e for i, e in enumerate(entries)
                   if i == 0 or e.fingerprint != entries[i - 1].fingerprint]
        basis: Literal["verdict", "pooled"] = "verdict"
    else:
        rows = session.scalars(
            select(CrownEvent).where(CrownEvent.kind == "change").order_by(CrownEvent.id.asc())
        ).all()
        entries = [ChurnEntry(_as_utc(r.created_at), r.fingerprint, r.previous_fingerprint, r.label)
                   for r in rows]
        basis = "pooled"
    return asdict(_churn(entries, now, basis))


def _churn(rows: list[ChurnEntry], now: datetime, basis: Literal["verdict", "pooled"]) -> Churn:
    """The churn numbers over observed crowns, oldest first."""
    changes = [r for r in rows if r.previous is not None]

    def _within(hours: float) -> int:
        cutoff = now - timedelta(hours=hours)
        return sum(1 for r in changes if r.at >= cutoff)

    tracked_since = rows[0].at if rows else None
    last_change_at = changes[-1].at if changes else None
    current_crown = rows[-1].fingerprint if rows else None
    current_label = rows[-1].label if rows else None

    # Completed reigns: gaps between consecutive ledger rows (first row = tracking start).
    times = [r.at for r in rows]
    reigns = [
        (b - a).total_seconds() / 3600.0 for a, b in zip(times, times[1:]) if b > a
    ]
    reign_start = times[-1] if times else None
    current_reign_h = (
        (now - reign_start).total_seconds() / 3600.0 if reign_start else None
    )

    changes_30d = _within(24 * 30)
    per_day = None
    if tracked_since is not None:
        window_days = min((now - tracked_since).total_seconds() / 86400.0, 30.0)
        if window_days >= 1.0:
            per_day = round(changes_30d / window_days, 2)

    cutoff_30d = now - timedelta(days=30)
    distinct_30d = len({r.fingerprint for r in changes if r.at >= cutoff_30d and r.fingerprint})

    def _round(x: float | None) -> float | None:
        return round(x, 1) if x is not None else None

    return Churn(
        basis=basis,
        tracked_since=tracked_since.isoformat() if tracked_since else None,
        total_changes=len(changes),
        changes_24h=_within(24),
        changes_7d=_within(24 * 7),
        changes_30d=changes_30d,
        changes_per_day=per_day,
        distinct_crowns_30d=distinct_30d,
        last_change_at=last_change_at.isoformat() if last_change_at else None,
        current_crown_fingerprint=current_crown,
        current_crown_label=current_label,
        current_reign_hours=_round(current_reign_h),
        mean_reign_hours=_round(mean(reigns)) if reigns else None,
        median_reign_hours=_round(median(reigns)) if reigns else None,
    )


def current_crown(session) -> dict | None:
    """The pooled crown as last *observed*, straight from the churn ledger.

    The follower writes a ``kind="change"`` row every time the crowned profile changes —
    tracking is always on, independent of whether following is armed — so the newest such
    row names the sitting crown, its Overall at that moment, and when its reign began.
    Reading it costs one indexed query, which is why the Dashboard can show the crown
    without paying for a full ``compute_profiles`` pass on every page load.

    Returns ``{fingerprint, label, overall, since, reign_hours}`` or None before the very
    first observation (a fresh install that hasn't completed a crown check yet).
    """
    row = session.scalars(
        select(CrownEvent)
        .where(CrownEvent.kind == "change")
        .order_by(CrownEvent.id.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    since = _as_utc(row.created_at) if row.created_at else None
    return {
        "fingerprint": row.fingerprint,
        "label": row.label,
        "overall": row.overall,
        "since": since.isoformat() if since else None,
        "reign_hours": (
            round((_as_utc(datetime.now(timezone.utc)) - since).total_seconds() / 3600.0, 1)
            if since
            else None
        ),
    }


def recent_events(session, limit: int = 20) -> list[dict]:
    """The newest ledger rows (changes + applies interleaved), newest first."""
    rows = session.scalars(
        select(CrownEvent).order_by(CrownEvent.id.desc()).limit(max(1, int(limit)))
    ).all()
    return [
        {
            "id": r.id,
            "created_at": _as_utc(r.created_at).isoformat() if r.created_at else None,
            "kind": r.kind,
            "fingerprint": r.fingerprint,
            "previous_fingerprint": r.previous_fingerprint,
            "label": r.label,
            "previous_label": r.previous_label,
            "overall": r.overall,
            "applied": r.applied,
            "error": r.error,
            "detail": r.detail,
        }
        for r in rows
    ]


__all__ = [
    "step",
    "check",
    "poke",
    "notify_run_complete",
    "status",
    "stats",
    "current_crown",
    "profile_overalls",
    "recent_events",
]
