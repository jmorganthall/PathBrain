"""Shotgun Sweep endpoints: kick off a fast, broad shaper sweep and watch it.

The sweep applies each variant for real, benchmarks it, then restores the original
config (see ``pathbrain.sweep``). Results are returned ranked by SOPS with a
time-adjusted "vs typical" reading per variant.
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import frozen, job_queue
from .. import sweep as sweep_mod
from ..config_store import get_config
from ..database import get_session
from ..firewall_write import apply_changes
from ..logging_config import get_logger
from ..models import Run, RunStatus, Sweep
from ..providers import get_provider
from ..runner import MAX_ITERATIONS
from ..trends import local_bucket, relative_reading
from .routes_trends import _load_points

router = APIRouter()
log = get_logger("api.sweep")


def _recent_per_iteration_ms(session: Session) -> float | None:
    rows = session.scalars(
        select(Run)
        .where(Run.status == RunStatus.COMPLETE, Run.per_iteration_ms.is_not(None))
        .order_by(Run.created_at.desc())
        .limit(5)
    ).all()
    vals = [r.per_iteration_ms for r in rows if r.per_iteration_ms]
    return round(sum(vals) / len(vals), 3) if vals else None


def _sweep_out(session: Session, sweep_id: int, tz_offset: int = 0) -> dict | None:
    sw = session.get(Sweep, sweep_id)
    if sw is None:
        return None
    cfg = get_config(session).get("trends", {}) or {}
    min_samples = int(cfg.get("min_samples", 3) or 3)
    days = int(cfg.get("lookback_days", 90) or 90)
    points = _load_points(session, days)

    enriched = []
    for r in sw.results or []:
        run = session.get(Run, r["run_id"]) if r.get("run_id") else None
        relative = None
        if run is not None and r.get("sops") is not None:
            wd, hr = local_bucket(run.created_at, tz_offset)
            relative = relative_reading(points, "sops", r["sops"], tz_offset, wd, hr, min_samples)
        enriched.append(
            {
                **r,
                "created_at": run.created_at.isoformat() if run else None,
                "relative": relative,
            }
        )
    # Rank by SOPS (highest first); unscored variants sink to the bottom.
    enriched.sort(key=lambda r: (r["sops"] is None, -(r["sops"] or 0.0)))

    return {
        "id": sw.id,
        "status": sw.status.value if hasattr(sw.status, "value") else str(sw.status),
        "dry_run": sw.dry_run,
        "iterations": sw.iterations,
        "dwell_s": sw.dwell_s,
        "pipe_uuid": sw.pipe_uuid,
        "total_variants": sw.total_variants,
        "completed_variants": sw.completed_variants,
        "baseline": sw.baseline,
        "error": sw.error,
        "created_at": sw.created_at.isoformat(),
        "started_at": sw.started_at.isoformat() if sw.started_at else None,
        "finished_at": sw.finished_at.isoformat() if sw.finished_at else None,
        "active": sweep_mod.active_sweep_id() == sw.id,
        "results": enriched,
    }


@router.get("/sweep/pipes")
def sweep_pipes() -> dict:
    """The shaper pipes available to sweep (download/upload/…), for the pipe picker.

    Only pipes with a stable uuid are returned — those are the ones we can target.
    """
    try:
        configs = get_provider().discover()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502, detail=f"Could not discover pipes: {type(exc).__name__}: {exc}"
        ) from exc
    pipes = []
    for c in configs:
        extra = c.extra or {}
        uuid = extra.get("uuid")
        if not uuid:
            continue
        label = extra.get("description") or extra.get("pipe") or extra.get("direction") or uuid
        pipes.append({"uuid": uuid, "label": label, "direction": extra.get("direction")})
    return {"pipes": pipes}


@router.get("/sweep/fields")
def sweep_fields() -> dict:
    """The shaper fields the sweep can vary, from the registry — so the UI renders a control
    per sweepable field with no hardcoding. Each carries a label, unit, and a sensible
    starting range. Marking a field ``sweepable`` in ``shaper_fields`` surfaces it here."""
    from ..shaper_fields import SHAPER_FIELDS

    default_range = {"enabled": False, "min": 0, "max": 0, "step": 1}
    return {
        "fields": [
            {
                "key": f.key,
                "label": f.label,
                "unit": f.unit or f.sweep_unit,
                "default": f.sweep_default or default_range,
                # Only ever swept downward from the live value (bandwidth): the page says so.
                "never_above_live": f.never_above_live,
            }
            for f in SHAPER_FIELDS
            if f.sweepable
        ]
    }


@router.post("/sweep/preview")
def sweep_preview(body: dict = Body(...), session: Session = Depends(get_session)) -> dict:
    """Variant count + ETA for a sweep spec, without starting it."""
    spec = body.get("spec") or {}
    iterations = max(1, min(int(body.get("iterations") or sweep_mod.DEFAULT_SWEEP_ITERATIONS), MAX_ITERATIONS))
    dwell_s = max(0.0, float(body.get("dwell_minutes") or 0) * 60.0)
    variants = sweep_mod.generate_variants(spec)
    # The same ceiling the sweep applies at start, so the preview never lists a variant
    # the sweep will not run. Best-effort: an unreadable firewall previews every variant.
    skipped: list[dict] = []
    if any(f in sweep_mod.NEVER_ABOVE_LIVE for v in variants for f in v):
        try:
            baseline = sweep_mod._baseline(get_provider(), body.get("pipe_uuid"))
            variants, skipped = sweep_mod.drop_above_live(variants, baseline, body.get("pipe_uuid"))
        except Exception:  # noqa: BLE001
            log.warning("sweep preview: could not read the live rate to cap bandwidth", exc_info=True)
    per = _recent_per_iteration_ms(session)
    est = sweep_mod.estimate(variants, iterations, dwell_s, per)
    return {
        "iterations": iterations,
        "variants": variants,
        "skipped_above_live": skipped,
        "total_variants": est["total_variants"],
        "eta_ms": est["eta_ms"],
        "per_iteration_ms": per,
        "cap": sweep_mod.MAX_VARIANTS,
    }


@router.post("/sweep", dependencies=[Depends(frozen.guard("sweep"))])
def start_sweep(
    body: dict = Body(...),
    tz_offset: int = Query(0),
    session: Session = Depends(get_session),
) -> dict:
    """Start an immediate foreground sweep. 409 if one is already running."""
    spec = body.get("spec") or {}
    iterations = max(1, min(int(body.get("iterations") or sweep_mod.DEFAULT_SWEEP_ITERATIONS), MAX_ITERATIONS))
    dwell_s = max(0.0, float(body.get("dwell_minutes") or 0) * 60.0)
    dry_run = bool(body.get("dry_run", False))
    pipe_uuid = body.get("pipe_uuid") or None
    try:
        submission = job_queue.submit(
            "sweep",
            f"Shotgun sweep · {iterations} iteration(s)",
            spec={"spec": spec, "iterations": iterations, "dwell_s": dwell_s, "dry_run": dry_run, "pipe_uuid": pipe_uuid},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — provider discovery etc.
        log.exception("Could not start sweep")
        raise HTTPException(
            status_code=502, detail=f"Could not start sweep: {type(exc).__name__}: {exc}"
        ) from exc
    if not submission.started:
        return {"id": None, "status": "queued", **submission.placement()}
    return {**(_sweep_out(session, submission.result, tz_offset) or {}), **submission.placement()}


@router.get("/sweep/current")
def current_sweep(tz_offset: int = Query(0), session: Session = Depends(get_session)) -> dict:
    """The active sweep, or the most recent one, enriched with ranked results."""
    sw = session.scalars(select(Sweep).order_by(Sweep.created_at.desc()).limit(1)).first()
    return {"sweep": _sweep_out(session, sw.id, tz_offset) if sw else None}


@router.get("/sweep/{sweep_id}")
def get_sweep(sweep_id: int, tz_offset: int = Query(0), session: Session = Depends(get_session)) -> dict:
    out = _sweep_out(session, sweep_id, tz_offset)
    if out is None:
        raise HTTPException(status_code=404, detail=f"Sweep {sweep_id} not found")
    return {"sweep": out}


@router.post("/sweep/{sweep_id}/cancel")
def cancel_sweep(sweep_id: int) -> dict:
    """Signal the sweep to stop after the current variant; it then restores baseline."""
    return {"cancelling": sweep_mod.cancel(sweep_id)}


@router.post("/sweep/{sweep_id}/apply-best", dependencies=[Depends(frozen.guard("sweep"))])
def apply_best(sweep_id: int, session: Session = Depends(get_session)) -> dict:
    """Apply the highest-SOPS variant's swept fields to the firewall."""
    from ..shaper_fields import SWEEPABLE_FIELDS

    sw = session.get(Sweep, sweep_id)
    if sw is None:
        raise HTTPException(status_code=404, detail=f"Sweep {sweep_id} not found")
    ranked = sorted(
        (r for r in (sw.results or []) if r.get("sops") is not None),
        key=lambda r: -(r["sops"] or 0.0),
    )
    if not ranked:
        raise HTTPException(status_code=400, detail="No scored variant to apply yet.")
    best = ranked[0]
    provider = get_provider()
    pipe = best.get("pipe_uuid") or sw.pipe_uuid or None
    applied: dict = {}
    try:
        # One switch, one shaper reload — not one reload per field.
        written = apply_changes(provider, [
            {"pipe_uuid": pipe, "param": param, "value": best.get(param)} for param in SWEEPABLE_FIELDS
        ])
        applied = {ch["param"]: ch["value"] for ch in written}
    except Exception as exc:  # noqa: BLE001
        log.exception("apply-best failed for sweep %s", sweep_id)
        raise HTTPException(
            status_code=502, detail=f"Apply failed: {type(exc).__name__}: {exc}"
        ) from exc
    return {
        "ok": True, "applied": applied, "pipe": best.get("pipe_label"),
        "run_id": best.get("run_id"), "sops": best.get("sops"),
    }
