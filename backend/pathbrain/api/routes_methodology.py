"""Methodology endpoints — the versioned interpretation layer.

Read access to the published methodologies: how raw becomes a score at each point
in time. "Here's the methodology used when this was collected." Snapshots are
created by the scoring path / startup; these endpoints are read-only (plus a lazy
ensure so the current methodology always appears, even on a fresh database).
"""
from __future__ import annotations

import copy
from collections.abc import Mapping

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import crown_agreement, idle_audit, instrument_drift, instrument_health, jobs, reachability, warm_agreement
from .. import publish_followthrough
from ..config_store import get_config, save_config
from ..database import get_session, session_scope
from ..logging_config import get_logger
from ..methodology import (
    CURRENT_METHODOLOGY,
    METHODOLOGY_REGISTRY,
    current_version,
    ensure_current_methodology,
    publish_sites,
    CROWN_MEASURES,
    publish_crown_measure,
    publish_unshaped_crown,
    serialize,
    summarize,
)
from ..models import Methodology

router = APIRouter()
log = get_logger(__name__)

# Every publish route kicks the same job: grade history under the now-current version, then
# finish the publish — re-read the duel ledger under it and queue the prior version's winners
# for their first chunk (``publish_followthrough``). One body, so a publish started from the
# re-anchor, the site list or the version picker cannot leave a different half undone.
_regrade_job = publish_followthrough.regrade_then_follow_through


def _fmt_num(v: float) -> str:
    """Compact number for a version id: integers without a trailing '.0'."""
    return str(int(v)) if float(v).is_integer() else str(v)


@router.get("/methodologies")
def list_methodologies(session: Session = Depends(get_session)) -> dict:
    """All published methodologies (newest current first), compact view.

    Lazily records the current methodology so a fresh instance still shows the
    interpretation in play before any re-grade has happened.
    """
    config = get_config(session)
    ensure_current_methodology(session, config)
    rows = session.scalars(
        select(Methodology).order_by(Methodology.is_current.desc(), Methodology.created_at.desc())
    ).all()
    pinned = (config or {}).get("methodology_version") or None
    return {
        "methodologies": [summarize(r) for r in rows],
        "count": len(rows),
        # Which version scores runs "at present", where it comes from, and whether it's the newest
        # the shipped code offers — so the GUI can show/repair a stale pin without an API poke.
        "current_version": current_version(config),
        "code_default": CURRENT_METHODOLOGY,   # the version this build ships as latest
        "pinned": pinned,                       # config override, if any (else None → follows code)
        # Code-shipped versions written after the default and never recorded here: the
        # candidates (v18, v19) the "Score under" picker can switch to. Picking one is a
        # publish (`/methodologies/set-current`): it becomes current and history re-grades.
        "candidates": [
            {
                "version": v,
                "notes": (METHODOLOGY_REGISTRY[v].get("notes") or "")[:400],
                "pooled_read": ((METHODOLOGY_REGISTRY[v].get("ranking") or {}).get("pooled_read") or "all"),
                "same_scale_as": METHODOLOGY_REGISTRY[v].get("same_scale_as"),
                "crown_within_speed_budget": bool(
                    (METHODOLOGY_REGISTRY[v].get("ranking") or {}).get("crown_within_speed_budget")
                ),
            }
            for v in _candidates(rows)
        ],
    }


def _candidates(rows) -> list[str]:
    """Registry versions after ``CURRENT_METHODOLOGY`` with no stored row yet."""
    names = list(METHODOLOGY_REGISTRY)
    if CURRENT_METHODOLOGY not in names:
        return []
    stored = {r.version for r in rows}
    return [v for v in names[names.index(CURRENT_METHODOLOGY) + 1:] if v not in stored]


@router.get("/methodologies/instrument-drift")
def instrument_drift_audit(
    days: int = instrument_drift.DEFAULT_DAYS,
    limit: int = instrument_drift.DEFAULT_LIMIT,
    session: Session = Depends(get_session),
) -> dict:
    """Is a run getting longer because the *measurement* got slower — and does it move a
    graded number? Read-only, bounded to ``days`` sampled evenly to ``limit`` runs. Trends
    three clocks per run (suite iteration, browser iteration, the page's own clock) and the
    ledger's shaping-immune client-role metrics against the network phases, so "the run got
    bigger" (methodology-only scope, duel rounds, more pages, a longer idle wait) is told
    apart from "the machine got slower" (render/INP/CLS rising — the one that corrupts
    grading, since FCP and LCP contain render). Adds the live browser-process snapshot and
    a count of stale-derivation runs in the window. Nothing here changes a score."""
    return instrument_drift.instrument_drift(session, days=days, limit=limit)


@router.get("/methodologies/instrument-health")
def instrument_health_audit(
    limit: int = instrument_health.DEFAULT_BASELINE_RUNS,
    session: Session = Depends(get_session),
) -> dict:
    """What the machine has been doing to the measurements — and what each threshold costs.

    The instrument gate quarantines a run whose host-side work ran far slower than this
    machine does when it is well, because that slowness lands inside FCP and LCP through
    the render phase. Choosing where to put that line should be an evidence question
    rather than a guess, so this reports the baseline it grades against, the spread of
    ratios over recent runs, and — the part that decides it — **how many runs each
    candidate threshold would quarantine**. Read-only: nothing here changes a score, and
    the live thresholds are the config's.
    """
    from statistics import median as _median

    cfg = instrument_health.config_block(get_config(session))
    samples = instrument_health._sample_history(session, int(limit))
    base = instrument_health.build_baseline(samples)
    ratios: list[float] = []
    for reading in samples:
        assessed = instrument_health.assess(
            reading, base,
            strained_ratio=cfg["strained_ratio"], degraded_ratio=cfg["degraded_ratio"],
            min_quantities=cfg["min_quantities"],
        )
        if assessed is not None:
            ratios.append(assessed["ratio"])
    ranked = sorted(ratios)
    n = len(ranked)
    # What each candidate line would cost, over the same runs — the number that settles
    # the threshold. A gate nobody can price is a gate nobody should arm.
    candidates = [1.5, 1.8, 2.0, 2.5, 3.0, 4.0, 5.0]
    return {
        "enabled": cfg["enabled"],
        "thresholds": {"strained": cfg["strained_ratio"], "degraded": cfg["degraded_ratio"]},
        "baseline": {
            "percentile": instrument_health.BASELINE_PERCENTILE,
            "values": {k: round(v, 1) for k, v in base.values.items()},
            "dropped": [k for k in instrument_health.HOST_QUANTITIES if k not in base.values],
            "samples": base.samples,
        },
        "runs_assessed": n,
        "ratio": {
            "median": round(_median(ranked), 3) if ranked else None,
            "p90": round(ranked[int(0.9 * (n - 1))], 3) if n else None,
            "max": round(ranked[-1], 3) if n else None,
        },
        "would_quarantine": [
            {
                "ratio": c,
                "runs": sum(1 for r in ranked if r >= c),
                "share": round(sum(1 for r in ranked if r >= c) / n, 3) if n else None,
                "live": abs(c - cfg["degraded_ratio"]) < 1e-9,
            }
            for c in candidates
        ],
        "note": (
            "Ratios are each run's host-side readings against the 25th percentile of recent "
            "history — what this machine does when it is well. A p25 rather than a median "
            "because the history being measured against may itself be the bad stretch, and a "
            "p25 holds until more than three quarters of it is contaminated."
        ),
    }


@router.get("/methodologies/warm-agreement")
def warm_crown_agreement(min_runs: int = warm_agreement.MIN_RUNS, session: Session = Depends(get_session)) -> dict:
    """Do the first-visit (cold, what the crown grades) and the repeat-visit (warm, what most
    clicks feel like) instruments rank the profiles alike? Ranks every profile with
    ``min_runs``+ runs carrying both readings by a cold and a warm Overall built from the
    methodology's own crown metrics, thresholds and weights, and reports the rank
    correlation, the #1 on each, and the crown's rank on each. Read-only; the decision it
    informs (adopting warm legs in a version) is a publish, made elsewhere."""
    return warm_agreement.warm_agreement(session, get_config(session), min_runs=min_runs)


@router.get("/methodologies/crown-agreement")
def crown_version_agreement(
    a: str | None = None,
    b: str | None = None,
    min_runs: int = crown_agreement.MIN_RUNS,
    session: Session = Depends(get_session),
) -> dict:
    """Do two methodology versions rank the profiles alike? Every profile with ``min_runs``+
    runs carrying every leg of both crowns is priced under version ``a`` and version ``b``
    (each with its own thresholds and weights) from the same cold medians, and the audit
    reports the rank correlation, the #1 under each, the pooled crown's rank under each and
    the biggest movers. ``b`` defaults to the current version and ``a`` to the registry
    version before it — "what did the last publish change?"; either may name any registry
    or stored version, so a version written but not yet current can be audited before the
    flip. Read-only; the decision it informs is a publish or a pin, made elsewhere."""
    try:
        return crown_agreement.crown_agreement(session, get_config(session), a=a, b=b, min_runs=min_runs)
    except crown_agreement.UnknownVersion as exc:
        raise HTTPException(status_code=404, detail=f"No methodology '{exc.args[0]}'") from exc


@router.get("/methodologies/idle-audit")
def idle_wait_audit(limit: int = 200, session: Session = Depends(get_session)) -> dict:
    """What the browser's post-load idle wait buys, read off stored raw (read-only): per site,
    how often LCP landed after the load event and by how much, how long the wait actually
    lasted, and the smallest ``browser.networkidle_timeout_s`` that would have caught every
    observed late LCP with margin. Nothing here changes a score or a setting."""
    cfg = get_config(session)
    cap = (cfg.get("browser") or {}).get("networkidle_timeout_s")
    try:
        cap = float(cap) if cap is not None else None
    except (TypeError, ValueError):
        cap = None
    return idle_audit.idle_wait_audit(session, limit=limit, current_cap_s=cap)


@router.get("/methodologies/reachability")
def reachability_audit(limit: int = reachability.PROFILE_LIMIT,
                       session: Session = Depends(get_session)) -> dict:
    """Which measured profiles the firewall **cannot be driven to**, and what would fix it.

    A profile differing from the live firewall in a field PathBrain never writes (``flows``,
    ``scheduler``, ``queues``, ``upload_bandwidth``), or living on a pipe the planner cannot
    address, can't be applied — so the duel, the challenger race and the heirs card skip it,
    silently. This is that silence, counted: the split, which field explains it, and the
    unreachable profiles grouped by the exact change that would bring each group back,
    priced in profiles and in iterations of measurement.

    Read-only, and deliberately without a "fix it" button: the change it names is a write to
    a field the registry forbids precisely because writing it took the link down for about
    half a minute every time. It is a supervised change at the firewall, not a page action.
    """
    from ..providers import get_provider

    try:
        live = get_provider().discover()
    except Exception as exc:  # noqa: BLE001 — an audit explains, never 500s
        raise HTTPException(
            status_code=502, detail=f"Could not read the live firewall: {exc}"
        ) from exc
    return reachability.audit(session, live, limit=limit)


@router.get("/methodologies/current")
def current_methodology(session: Session = Depends(get_session)) -> dict:
    """The published-now methodology, with its full frozen definition."""
    row = ensure_current_methodology(session, get_config(session))
    return serialize(row)


@router.get("/methodologies/{version}")
def get_methodology(version: str, session: Session = Depends(get_session)) -> dict:
    """One methodology's full definition (axes + every metric's weight/thresholds)."""
    ensure_current_methodology(session, get_config(session))
    row = session.get(Methodology, version)
    if row is None:
        raise HTTPException(status_code=404, detail=f"No methodology '{version}'")
    return serialize(row)


@router.post("/methodologies/reanchor", status_code=202)
def reanchor_threshold(
    body: dict = Body(...), session: Session = Depends(get_session)
) -> dict:
    """Publish a new methodology version that re-anchors one scored metric's ``best``
    threshold, then re-grade history onto it — the "apply" behind the saturation alert.

    This keeps the append-only invariant: nothing is edited in place. We fork the *current*
    methodology's frozen definition (so axes, the Overall corner spec, and every other
    metric carry over unchanged), override just this metric's ``best``, write it as a **new**
    version, point the runtime config at it, and kick the standard re-grade so the crown
    reflects the tightened threshold. Re-issuing the same change is idempotent (same version
    id). Body: ``{"metric_key": str, "best": number}``. Returns ``{version, job_id}`` (202)."""
    metric_key = (body or {}).get("metric_key")
    raw_best = (body or {}).get("best")
    # Whether to kick the (heavy) re-grade now. Defaults on for back-compat / single edits;
    # the UI sends ``false`` when several metrics are saturated so the user can re-anchor them
    # all first (each forks the then-current version, so the overrides accumulate) and re-grade
    # ONCE at the end via the Methodology "Re-grade history under current" button.
    regrade = bool((body or {}).get("regrade", True))
    if not metric_key or raw_best is None:
        raise HTTPException(status_code=400, detail="metric_key and best are required")
    try:
        new_best = float(raw_best)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="best must be a number")

    config = get_config(session)
    base = ensure_current_methodology(session, config)
    base_def = base.definition or {}
    target = next(
        (m for m in base_def.get("metrics", []) if m.get("key") == metric_key), None
    )
    if target is None or target.get("axis") is None:
        raise HTTPException(
            status_code=400,
            detail=f"'{metric_key}' is not a scored metric in {base.version}",
        )
    old_best, worst = target.get("best"), target.get("worst")
    if old_best is None:
        raise HTTPException(status_code=400, detail=f"'{metric_key}' has no 'best' threshold")
    # Keep 'best' on the good side of 'worst' so the curve doesn't invert.
    higher = bool(target.get("higher_is_better"))
    if worst is not None and ((higher and new_best <= worst) or (not higher and new_best >= worst)):
        raise HTTPException(
            status_code=400,
            detail=f"best ({new_best}) must be on the better side of worst ({worst})",
        )

    new_def = copy.deepcopy(base_def)
    for m in new_def.get("metrics", []):
        if m.get("key") == metric_key:
            m["best"] = new_best
    new_version = f"{base.version}+{metric_key}-best{_fmt_num(new_best)}"

    row = session.get(Methodology, new_version)
    notes = (
        f"Re-anchored {metric_key} best {_fmt_num(float(old_best))} → {_fmt_num(new_best)} "
        f"(forked from {base.version}) to de-saturate the metric so it can rank profiles."
    )
    if row is None:
        row = Methodology(
            version=new_version,
            rubric_version=new_version,
            derivation_version=base.derivation_version,
            notes=notes,
            definition=new_def,
            is_current=True,
        )
        session.add(row)
    else:  # re-issue: refresh the definition in case the suggested value changed
        row.definition = new_def
        row.notes = notes
        row.is_current = True
    for other in session.scalars(select(Methodology).where(Methodology.version != new_version)):
        other.is_current = False
    # Point the runtime config at the forked version so it becomes "current" everywhere
    # (partial save — merged over stored config, not the full effective dict).
    save_config(session, {"methodology_version": new_version})
    session.commit()
    log.info("Published re-anchored methodology %s (%s)", new_version, notes)

    # Publish-only when the caller defers the re-grade (batching several re-anchors): the new
    # version is current, but history isn't re-scored until they run the re-grade explicitly.
    if not regrade:
        return {"version": new_version, "job_id": None, "regrade_deferred": True}

    # Re-grade history under the new version (background job; surfaces in the jobs feed).
    job_id = jobs.start(
        "regrade", f"Re-grade under {new_version}", _regrade_job, href="/methodology"
    )
    return {"version": new_version, "job_id": job_id}


@router.post("/methodologies/sites", status_code=202)
def publish_site_list(body: dict = Body(...), session: Session = Depends(get_session)) -> dict:
    """Change the sites the benchmark measures — as a **new methodology version**.

    The site list is part of a methodology's identity (every browser metric is a mean over
    the pages loaded), so this forks the current version with the new lists, points the
    runtime at it, writes the lists to config, and re-grades history: runs measured against
    another set are quarantined as incomparable — kept, shown as legacy, out of the
    standings. Body: ``{"browser_urls": [...], "http_urls": [...]?, "client": {...}?,
    "regrade": true?}`` — ``client`` is the browser client block (headless mode, user
    agent, viewport, locale, timezone: the other half of what a page load measures);
    omitted, the config's current client is declared. Returns ``{version, changed, added,
    removed, client_changes, job_id}`` (202). Sites and client both identical to the
    current version's publish nothing."""
    browser_urls = [str(u) for u in ((body or {}).get("browser_urls") or [])]
    http_urls = (body or {}).get("http_urls")
    http_urls = [str(u) for u in http_urls] if http_urls is not None else None
    client = (body or {}).get("client")
    client = dict(client) if isinstance(client, dict) else None
    regrade = bool((body or {}).get("regrade", True))
    try:
        row, info = publish_sites(session, browser_urls, http_urls, client)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    session.commit()
    if not info["changed"]:
        return {**info, "job_id": None}
    if not regrade:
        return {**info, "job_id": None, "regrade_deferred": True}

    job_id = jobs.start("regrade", f"Re-grade under {row.version}", _regrade_job, href="/methodology")
    return {**info, "job_id": job_id}


@router.post("/methodologies/unshaped-crown", status_code=202)
def publish_unshaped_crown_route(body: dict = Body(...), session: Session = Depends(get_session)) -> Mapping[str, object]:
    """Whether SQM off may hold the crown: the crown card's switch. Publishes the current
    methodology with ``allow_unshaped_crown`` set, as a version of its own on the same scale
    (`methodology.publish_unshaped_crown`), then the usual re-grade, which copies scores
    because grading is unchanged. Body: ``{"allow": bool}``. 400 when the current version
    states no judgement block."""
    if not isinstance(body, dict) or not isinstance(body["allow"] if "allow" in body else None, bool):
        raise HTTPException(status_code=400, detail='body must be {"allow": true|false}')
    try:
        row, info = publish_unshaped_crown(session, body["allow"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    session.commit()
    if not info["changed"]:
        return {**info, "job_id": None}
    job_id = jobs.start("regrade", f"Re-grade under {row.version}", _regrade_job, href="/methodology")
    return {**info, "job_id": job_id}


@router.post("/methodologies/crown-measure", status_code=202)
def publish_crown_measure_route(body: dict = Body(...), session: Session = Depends(get_session)) -> Mapping[str, object]:
    """What the overnight ring scores head to head: the crown card's crown-measure pick.
    Publishes the current methodology with its Overall set to the measure, as a version of its
    own (`methodology.publish_crown_measure`), then the usual re-grade, which recomputes
    because a new Overall is a new scale. Body: ``{"measure": "speed_smoothness" |
    "fastest_on_paper"}``. 400 for another measure or when the current version states no
    judgement block."""
    measure = body["measure"] if isinstance(body, dict) and "measure" in body else None
    if measure not in CROWN_MEASURES:
        raise HTTPException(status_code=400, detail=f"body must be {{\"measure\": one of {list(CROWN_MEASURES)}}}")
    try:
        row, info = publish_crown_measure(session, measure)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    session.commit()
    if not info["changed"]:
        return {**info, "job_id": None}
    job_id = jobs.start("regrade", f"Re-grade under {row.version}", _regrade_job, href="/methodology")
    return {**info, "job_id": job_id}


@router.post("/methodologies/set-current", status_code=202)
def set_current_methodology(
    body: dict = Body(...), session: Session = Depends(get_session)
) -> dict:
    """Choose which published methodology scores runs **at present** — the GUI control for the
    ``config.methodology_version`` pin, so nobody has to poke the API to change it.

    ``{"version": "<id>"}`` pins that version; ``{"version": null}`` (or picking the shipped
    ``code_default``) **clears** the pin so scoring follows whatever methodology this build ships as
    latest. The chosen version is marked current and history is re-graded under it (background job),
    exactly like the re-anchor path. NB: a version that changed the *derivation* (a formula/window,
    not just a threshold) also needs a **re-derive** first — use the re-derive button — since a
    re-grade alone reads the cached derived values. Body: ``{"version": str | null}``. Returns
    ``{version, job_id}`` (202)."""
    version = (body or {}).get("version")
    # Clearing: null/empty, or explicitly choosing the code default → unpin (follow shipped latest).
    if not version or version == CURRENT_METHODOLOGY:
        save_config(session, {"methodology_version": None})
    else:
        # Only a *published* version (a code-registry snapshot or an already-recorded row, e.g. a
        # re-anchor fork) may be selected — never an arbitrary string.
        if version not in METHODOLOGY_REGISTRY and session.get(Methodology, version) is None:
            raise HTTPException(status_code=404, detail=f"No methodology '{version}'")
        save_config(session, {"methodology_version": version})
    row = ensure_current_methodology(session, get_config(session))
    session.commit()
    log.info("Set current methodology → %s (pin=%r)", row.version, version or None)

    job_id = jobs.start("regrade", f"Re-grade under {row.version}", _regrade_job, href="/methodology")
    return {"version": row.version, "job_id": job_id}


@router.post("/methodologies/reseed", status_code=202)
def reseed_prior_winners(body: dict = Body(default=None), session: Session = Depends(get_session)) -> dict:
    """Queue the prior methodology's winners for their first chunk under the current one —
    the step the re-grade job runs by itself after a publish, here on demand
    (``publish_followthrough.queue_prior_winners``). Body: ``{"top"?: N, "iterations"?: N,
    "dry_run"?: bool}`` — defaults from ``config.publish``; ``dry_run`` returns the plan
    (who would be queued and why each winner is or is not) without submitting anything."""
    body = body or {}

    def _opt_int(key: str) -> int | None:
        raw = body.get(key)
        if raw in (None, ""):
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"{key} must be an integer") from None

    return publish_followthrough.queue_prior_winners(
        session, top=_opt_int("top"), iterations=_opt_int("iterations"),
        dry_run=bool(body.get("dry_run", False)),
    )
