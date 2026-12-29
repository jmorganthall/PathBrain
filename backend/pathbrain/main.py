"""PathBrain FastAPI application.

Serves the REST API under ``/api`` and, in production, the built React frontend
as static files. In development the frontend runs on Vite (:5173) and proxies to
this server, so CORS is permitted for localhost.
"""
from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, field_ingest
from .api import api_router
from .config import get_settings
from .database import init_db
from .domain.update import BuildChanges, CancelResult, DeploymentReport, PressResult, UpdateMode
from .logging_config import configure_logging, get_logger

settings = get_settings()
configure_logging(settings.log_level)
log = get_logger("main")

# Directory containing the built frontend (set in Docker). Optional in dev.
FRONTEND_DIST = os.environ.get(
    "PATHBRAIN_FRONTEND_DIST",
    os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist"),
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("PathBrain %s starting up", __version__)
    init_db()
    log.info("Database initialized (%s)", settings.database_url)
    # Carry measured default changes onto stored config, once, before any engine reads it
    # (`config_store.upgrade_config`; a deliberate custom value is never touched).
    from .config_store import upgrade_config
    from .database import session_scope

    with session_scope() as session:
        applied = upgrade_config(session)
    if applied:
        log.info("Config upgrades applied on startup: %s", ", ".join(applied))
    from .job_queue import register_engines
    from .runner import reconcile_interrupted_runs

    register_engines()  # one queue in front of every user-triggered session

    # Every reconcile below restores a baseline to the firewall, and they do so
    # unconditionally. A new build used to come up refusing writes until a person armed
    # them — a deploy gate on a theory the write ledger disproved, whose real effect was
    # that an unattended update left the household unable to restore anything.
    reconcile_interrupted_runs()  # fail any runs orphaned by a previous restart
    from . import lab_pairs

    try:
        with session_scope() as session:
            lab_pairs.fill_from_past(session)
    except Exception:  # noqa: BLE001 — tried again at the next start; the raw loads are all still there
        log.exception("Head-to-head pairs could not be filled in from past tests")
    from .methodology import seed_current_methodology

    seed_current_methodology()  # record the interpretation methodology in play
    from .sweep import reconcile_interrupted_sweeps

    reconcile_interrupted_sweeps()  # restore the firewall if a sweep was interrupted
    from .profile_test import reconcile_interrupted_profile_tests

    reconcile_interrupted_profile_tests()  # restore the firewall if a profile test was interrupted
    from .challenger import reconcile_interrupted_challenges

    reconcile_interrupted_challenges()  # restore the firewall if a challenger race was interrupted
    from .refresh import reconcile_interrupted_refreshes

    reconcile_interrupted_refreshes()  # restore the firewall if a profile refresh was interrupted
    from .current_test import reconcile_interrupted_current_tests

    reconcile_interrupted_current_tests()  # close out any interrupted test-current session
    from .baseline_test import reconcile_interrupted_baseline_tests
    from .blind_restore import reconcile_interrupted_blind_sessions
    from .duel import reconcile_interrupted_duels

    reconcile_interrupted_blind_sessions()  # restore the firewall if the update cut off a Blind test
    reconcile_interrupted_baseline_tests()  # re-enable SQM if a baseline test was interrupted
    reconcile_interrupted_duels()  # restore the pre-duel baseline if a duel was interrupted

    # Only now — with every engine's baseline back on the firewall — is it safe to let the
    # work the previous process had queued start again. Three layers, one window: the
    # ticket queue, the pending profile tests, the pending manual runs.
    from .api.routes_run import resume_pending_runs
    from .test_queue import keep_promises

    keep_promises()  # put the settings back if tests on a PC were interrupted
    from .job_queue import note_restored, restore as restore_queue
    from .profile_test import resume_queued

    restore_queue()
    note_restored(profile_tests=resume_queued(), runs=resume_pending_runs())
    from .updates import verify_pending_updates

    # The first look at the results after a start needs every stored page load. Take what was read before the
    # restart, and read the rest now, not when somebody waits.
    from . import kept_reads, results_table

    kept_reads.restore()
    threading.Thread(target=results_table.read_ahead, name="results-read-ahead", daemon=True).start()

    # A self-update recreates this container, so startup is the moment of truth: compare the
    # build that was running when "Update now" was pressed against the one running now.
    verify_pending_updates()
    # The link watch starts before the scheduler, so the first write any engine makes
    # already has a ping series around it. Read-only; it never writes the firewall.
    from . import link_watch

    if link_watch.config()["enabled"]:
        link_watch.start()
    from .scheduler import start_scheduler, stop_scheduler

    start_scheduler()
    yield
    stop_scheduler()
    link_watch.stop()
    log.info("PathBrain shutting down")


app = FastAPI(
    title="PathBrain",
    version=__version__,
    description="Empirical tuner for OPNsense SQM / FQ-CoDel traffic shaping, "
    "scored by human-perceived responsiveness (Seat of Pants Score).",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)



#: The routes the field recorder extension calls: field ingest, and the desktop lab's window
#: and upload (`lab`). Every other route keeps the app-wide CORS policy.
_EXTENSION_PATHS = frozenset({field_ingest.INGEST_PATH, "/api/lab/window", "/api/lab/samples"})


@app.middleware("http")
async def _field_ingest_cors(request: Request, call_next):
    """CORS for the field recorder extension on its one endpoint only (S34).

    Added after CORSMiddleware, so it runs first: it answers the extension's preflight for
    POST /api/field/records and adds Access-Control-Allow-Origin to that route's
    answers, for the origins in field_ingest_origins and nothing else. Every other route
    keeps the app-wide policy, which does not list the extension. No credentials are allowed:
    the extension authenticates with its bearer token, never a cookie.
    """
    if request.url.path not in _EXTENSION_PATHS:
        return await call_next(request)
    origin = request.headers.get("origin")
    allowed = bool(origin) and origin in field_ingest.allowed_origins()
    if request.method == "OPTIONS" and origin and request.headers.get("access-control-request-method"):
        if not allowed:
            return Response(status_code=403, headers={"Vary": "Origin"})
        return Response(status_code=204, headers={
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST",
            "Access-Control-Allow-Headers": "authorization, content-type",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
        })
    response = await call_next(request)
    if allowed:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    return response


app.include_router(api_router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.get("/api/health/pipeline")
def pipeline_health() -> dict:
    """What the benchmark pipeline is doing, and — if it is doing nothing — where it stopped.

    "It seems stuck" is unfalsifiable from the outside: the jobs feed shows a running job
    because a row says RUNNING, and a wedged thread looks exactly like a busy one. This is
    the read that settles it, in one request and without touching the database: who holds
    the coordination lock, how long since they last showed progress, how many sessions are
    queued behind them, the probe worker's health (including any thread abandoned mid-call)
    — and the **stack of every thread**, which is the only thing that says *what call* is
    not returning.

    Read-only and cheap: ``sys._current_frames()`` is a snapshot, not an interruption.

    ``database`` is here because a starved connection pool is invisible from every other
    angle: each request simply takes ``pool_timeout`` seconds and then fails, which reads
    as "the server is broken" rather than "the sixteenth caller is queuing for a file
    handle". ``checked_out`` against ``capacity`` is the one number that tells a slow query
    from a starved one.

    ``processes`` is here for the same reason one level down. A dropped Playwright handle
    raises nothing, logs nothing and moves no number PathBrain reports — the leak's only
    symptom is the *host's* memory, hours later, as an OOM kill, by which point the app
    that caused it is one of the casualties. ``drivers`` is the number to read: it is 1
    while a browser measurement is in flight and 0 between them, so anything else is
    leaked trees, and ``cleanup_failures`` counts the closes that did not free what they
    claimed to.
    """
    import sys
    import threading
    import traceback

    from . import browser_procs, coordinator, jobs, probes, resource_guard, scheduler
    from .database import pool_status
    from .plugins import get_plugin

    by_id = {t.ident: t for t in threading.enumerate()}
    stacks = []
    for ident, frame in sys._current_frames().items():
        thread = by_id.get(ident)
        name = thread.name if thread is not None else f"thread-{ident}"
        # Only the frames that matter: a full stack is mostly framework, and the tail is
        # where the blocked call is.
        stacks.append({
            "thread": name,
            "daemon": bool(thread.daemon) if thread is not None else None,
            "stack": [line.rstrip() for line in traceback.format_stack(frame)[-12:]],
        })
    processes = browser_procs.snapshot()
    browser = get_plugin("browser")
    if browser is not None and hasattr(browser, "cleanup_stats"):
        try:
            processes.update(browser.cleanup_stats())
        except Exception:  # noqa: BLE001 — a diagnostic must never be the failure
            pass
    coord = coordinator.status()
    from . import firewall_guard

    try:
        firewall = firewall_guard.summary()
    except Exception as exc:  # noqa: BLE001 — a diagnostic must never be the failure
        firewall = {"error": str(exc)}
    return {
        "coordinator": coord,
        # The write path: the reconfigure rate over the last hour and the last 24 — the
        # number that was invisible during the reload storm. A reading, not a limit.
        "firewall": firewall,
        "jobs": {
            "running": jobs.running_count(),
            # Sessions parked on the coordination lock. Queue depth and active work are
            # separate numbers: a job can be RUNNING and still be waiting for the lock.
            "queue_depth": coord.get("waiting"),
            "scheduler_leader": scheduler.is_leader(),
        },
        "processes": processes,
        # Memory and load against the tightest limit that applies, and the level the
        # scheduler's guard is acting on (``resource_guard``).
        "pressure": resource_guard.pressure(),
        "probes": probes.stats(),
        "database": pool_status(),
        "threads": sorted(stacks, key=lambda s: s["thread"]),
    }


@app.get("/api/version")
def version() -> dict:
    """Build identity + a cached, best-effort check for a newer build to pull."""
    from . import update_gate
    from .updates import version_info

    return {**version_info(), **update_gate.status().model_dump()}


@app.post("/api/version/refresh")
def version_refresh() -> dict:
    """Re-check upstream *now*, bypassing the 1-hour cache — the "Check now" button. Returns the
    same shape as /api/version so the UI can swap the result in directly."""
    from . import update_gate
    from .updates import version_info

    return {**version_info(force=True), **update_gate.status().model_dump()}


@app.get("/api/update/changes")
def update_changes(since: str | None = None) -> BuildChanges:
    """The merged changes in the build waiting to be pulled, or what this build added over
    ``since``. Best-effort: an ``error`` note rather than a failure."""
    from .updates import changes

    return changes(since)


@app.get("/api/update/deployment")
def update_deployment() -> DeploymentReport:
    """What this container's compose file is missing against the repository's copy."""
    from .deploy_check import report

    return report()


@app.get("/api/update/config")
def update_config() -> dict:
    """Watchtower integration config state (no network call) — for the Plugins integration card."""
    from .updates import self_update_config

    return self_update_config()


@app.post("/api/update/test")
def test_update_connection() -> dict:
    """Test the Watchtower integration without triggering an update: probe reachability + report
    config. Always 200 with a ``status`` field (ok | unreachable | not_configured)."""
    from .updates import test_update_connection as _test

    return _test()


@app.get("/api/update/log")
def update_log(limit: int = 10) -> dict:
    """Recent self-update attempts and what became of each.

    The container log can't answer "did the update work?" — a *successful* update replaces the
    container along with its log. This reads the persisted attempt ledger instead, resolving any
    still-pending verdict by comparing the build that was running when the button was pressed
    against the one running now."""
    from .updates import update_log as _log

    return _log(limit)


@app.post("/api/update/trigger")
def trigger_update(mode: UpdateMode = "now") -> PressResult:
    """One-click self-update: ask Watchtower to pull the newer image and recreate this container.

    ``now`` updates if nothing is being measured and answers ``409`` naming what is otherwise;
    ``when_idle`` waits for it to finish, then updates (``{"waiting": true}``); ``force``
    interrupts it. ``409`` also when Watchtower isn't configured, ``502`` when it's unreachable
    or rejects the token. A successful update may sever this very response as the container is
    recreated — the frontend treats a dropped connection on this call as "update in progress"."""
    from fastapi import HTTPException

    from . import update_gate

    result = update_gate.request(mode)
    if result.triggered or result.waiting:
        return result
    error = result.error or "Update could not be triggered."
    # Nothing to call, or busy → 409; reachable-but-failed → 502 (upstream problem).
    status = 409 if result.busy or "not configured" in error else 502
    raise HTTPException(status_code=status, detail=error)


@app.delete("/api/update/waiting")
def cancel_waiting_update() -> CancelResult:
    """Call off an update that is waiting for the current session to finish."""
    from . import update_gate

    return CancelResult(cancelled=update_gate.cancel())


# -- Browser-engine artifacts (screenshots, HAR) --------------------------
_artifact_dir = os.path.abspath(settings.artifact_dir)
os.makedirs(_artifact_dir, exist_ok=True)
app.mount("/artifacts", StaticFiles(directory=_artifact_dir), name="artifacts")


# -- Static frontend (production) -----------------------------------------
def _mount_frontend() -> None:
    dist = os.path.abspath(FRONTEND_DIST)
    if not os.path.isdir(dist):
        log.info("Frontend dist not found at %s; serving API only", dist)
        return

    assets = os.path.join(dist, "assets")
    if os.path.isdir(assets):
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    index_file = os.path.join(dist, "index.html")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):  # pragma: no cover - thin static handler
        candidate = os.path.join(dist, full_path)
        if full_path and os.path.isfile(candidate):
            return FileResponse(candidate)
        # Always revalidated: a cached index names script files the next build no longer has.
        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})

    log.info("Serving frontend from %s", dist)


_mount_frontend()
