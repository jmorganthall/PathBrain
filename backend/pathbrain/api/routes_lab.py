"""The desktop lab (`pathbrain.lab`): the extension's window and upload endpoints, plus the
summary read.

The window and upload need a key PathBrain accepts (``Authorization: Bearer``, `pc_keys`); while
there is none at all they answer 404. The summary is an ordinary read, like the rest of the API.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from .. import coordinator, desktop, duel, extension_package, field_ingest, forced_test, grade_rule, head_to_head_rank, job_queue, lab, lab_arrivals, lab_loads, pc_keys, pc_rank, profile_names, run_now
from ..config_store import get_config
from ..database import get_session
from ..domain.devices import ForcedTest, LockTest, MachineReport
from ..domain.head_to_head_rank import GradeChoice, GradePreview, Ranking, RankMeasure
from ..domain.lab import (ConnectAsk, Connected, ExtensionFiles, HeadToHead, LabArrivals, LabBatch, LabLoads, LabRule, LabRunNow, LabStatus, LabStored,
                          LabSummary, LabWindow, Matchups, RawLoads, SelfUpdate)
from .routes_field import _token_ok

router = APIRouter()

WINDOW_PATH = "/api/lab/window"
SAMPLES_PATH = "/api/lab/samples"


@router.api_route("/lab/window", methods=["GET"], dependencies=[Depends(_token_ok)],
                  response_model=LabWindow)
def lab_window(device: str | None = Query(default=None, max_length=64),
               idle: str | None = Query(default=None, max_length=16),
               version: str | None = Query(default=None, max_length=32),
               clock: datetime | None = None, measuring: int | None = None,
               can_force: bool = False, can_report: bool = False, can_wait: bool = False,
               locked_ok: bool | None = None, updates: SelfUpdate | None = None, page: int = Query(default=0, ge=0, le=1000),
               pages: int = Query(default=0, ge=0, le=1000),
               session: Session = Depends(get_session)) -> LabWindow:
    """Is it the desktop's turn to measure? Asked by the extension every 30 seconds, and once
    more with ``measuring`` as it starts a round. Each ask is also its check-in."""
    device = device or None  # an empty name is no name, as in the uploads
    trial = device in pc_keys.trials(session)
    desktop.check_in(device=device, idle=idle, measuring=measuring, version=version, clock=clock,
                     can_force=can_force, locked_ok=locked_ok, page=page, pages=pages,
                     can_wait=can_wait, updates=updates, trial=trial)
    config = get_config(session)
    pc_rank.ranks(session)  # the first ask after a restart loads the PCs' scores
    window = lab.current_window(session, config, device=device)
    window.report_due = not window.open and not trial and pc_rank.due(device, idle, can_report, lab.lab_config(config))
    if not window.open and _quiet(config):
        window.extension_update = extension_package.newer_than(version)
    if window.settings is not None and _testing() and desktop.is_next(device, lab.lab_config(config).device):
        # Open answers too: the extension's first ask after the round uses the latest number it got.
        soon = min(desktop.ASK_SOON_MS, window.settings.ask_every_ms)
        window.settings = window.settings.model_copy(update={"ask_every_ms": soon})
    if idle == "run_now":
        run_now.asked()
        window.run_now = run_now.phase()
    return window


#: No extension changes itself this close to the nightly session: a bad one should show before it.
UPDATE_MARGIN_MINUTES = 30


def _testing() -> bool:
    """Is a session running? A duel lets go of the pipeline for a moment between pairs, so ask it too."""
    return duel.active() or coordinator.busy()


def _quiet(config: dict) -> bool:
    """Is nothing being measured, waiting to be, or about to be? Half a race on one version of the
    extension and half on another could not be compared."""
    if _testing() or job_queue.pending():
        return False
    left = run_now.minutes_to_nightly(config, datetime.now(timezone.utc))
    return left is None or left > UPDATE_MARGIN_MINUTES


@router.post("/lab/lock-test", dependencies=[Depends(_token_ok)], response_class=Response, status_code=204)
def lab_lock_test(test: LockTest) -> Response:
    """How Test while locked is going, started in the extension's Settings on that PC. Its findings
    show there; here it only says the PC is busy."""
    desktop.lock_testing(test.device, not test.done)
    return Response(status_code=204)


@router.api_route("/lab/extension/files", methods=["GET"], dependencies=[Depends(_token_ok)], response_model=ExtensionFiles)
def lab_extension_files(response: Response, session: Session = Depends(get_session)) -> ExtensionFiles:
    """The extension this build ships, for an installed copy to update itself. Not during a test."""
    if not _quiet(get_config(session)):
        raise HTTPException(status_code=409, detail="A test is running or about to.")
    files = extension_package.files()
    if files is None:
        raise HTTPException(status_code=404, detail="This install has no published extension to offer.")
    response.headers["Cache-Control"] = "no-store"
    return files


@router.api_route("/lab/extension.zip", methods=["GET"])
def lab_extension(request: Request) -> Response:
    """The browser extension this build ships, with this PathBrain's address filled in."""
    if extension_package.version() is None:
        raise HTTPException(status_code=404, detail="This install doesn't include the extension.")
    server = f"{request.url.scheme}://{request.url.netloc}"
    return Response(extension_package.build(server), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="pathbrain-extension.zip"', "Cache-Control": "no-store"})


@router.post("/lab/connect", response_model=Connected)
def lab_connect(ask: ConnectAsk, origin: str | None = Header(default=None),
                session: Session = Depends(get_session)) -> Connected:
    """Make this browser a test PC and hand it a key of its own.

    Only for PathBrain's own extension: a browser always names the page a request comes from, so no
    website can ask, even one open on a PC at home. PathBrain has no login, so anyone who can open
    it on the network could already do all that a key allows."""
    if origin not in field_ingest.allowed_origins():
        raise HTTPException(status_code=403, detail="Only the PathBrain extension can connect.")
    try:
        return pc_keys.connect(session, ask)
    except pc_keys.NameTaken as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/lab/run-now", dependencies=[Depends(_token_ok)], response_model=LabRunNow)
def lab_run_now(session: Session = Depends(get_session)) -> LabRunNow:
    """Start (or join) a head-to-head session for the desktop to measure, right away."""
    return run_now.start(get_config(session))


@router.post("/lab/run-now/stop", dependencies=[Depends(_token_ok)], response_model=LabRunNow)
def lab_run_now_stop() -> LabRunNow:
    """End the session Run now started; one it only joined goes on."""
    return run_now.stop()


@router.post("/lab/force/stop", dependencies=[Depends(_token_ok)], response_model=ForcedTest | None)
def lab_force_stop() -> ForcedTest | None:
    """Stop the forced test, or a test made beside someone's work in the PC's testing hours,
    pressed on the PC itself (or its test tab was closed)."""
    desktop.stop_any_time()
    return forced_test.stop("Stopped on the PC.")


@router.api_route("/lab/ping", methods=["GET"], dependencies=[Depends(_token_ok)], response_class=Response, status_code=204)
async def lab_ping() -> Response:
    """Nothing, quickly: a PC times a burst of these to learn how steady its connection is."""
    return Response(status_code=204)


@router.api_route("/lab/download", methods=["GET"], dependencies=[Depends(_token_ok)])
def lab_download() -> Response:
    """A fixed number of bytes for a PC to time, over the home network only."""
    return Response(bytes(pc_rank.DOWNLOAD_BYTES), media_type="application/octet-stream",
                    headers={"Cache-Control": "no-store"})


@router.post("/lab/machine", dependencies=[Depends(_token_ok)], response_class=Response, status_code=204)
def lab_machine(report: MachineReport, session: Session = Depends(get_session)) -> Response:
    """A PC's specs, speed check and connection to PathBrain (`pc_rank`)."""
    pc_rank.store(session, report)
    return Response(status_code=204)


@router.post("/lab/load", dependencies=[Depends(_token_ok)], response_class=Response, status_code=204)
def lab_load(batch: LabBatch) -> Response:
    """Page loads of the round in progress, as each finishes. Shown, not stored: the finished
    round comes whole to ``/lab/samples``."""
    desktop.load_arrived(batch.window_id, batch.device, batch.records)
    return Response(status_code=204)


@router.post("/lab/samples", dependencies=[Depends(_token_ok)], response_model=LabStored)
def lab_samples(batch: LabBatch, user_agent: str | None = Header(default=None), session: Session = Depends(get_session)) -> LabStored:
    """Append one round of page loads for the window it measured."""
    try:
        stored = lab.store_batch(session, batch, browser=lab.browser_of(user_agent))
    except lab.BatchRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if batch.records and not stored.stored:
        return stored  # sent again: this round is stored and its turn is over
    cfg = lab.lab_config(get_config(session))
    turn = desktop.turn()
    each = turn.loads_per_site if turn is not None and turn.loads_per_site else cfg.loads_per_site
    desktop.round_stored(batch.window_id, sum(not r.flags for r in batch.records), len(cfg.sites) * each,
                         batch.device)
    return stored


@router.api_route("/lab/status", methods=["GET"], response_model=LabStatus)
def lab_status(session: Session = Depends(get_session)) -> LabStatus:
    """Is the test desktop connected, in use, ready or measuring?"""
    return desktop.status(lab.lab_config(get_config(session)),
                          token_set=pc_keys.any_accepted(session))


@router.api_route("/lab/arrivals", methods=["GET"], response_model=LabArrivals)
def lab_latest(limit: int = Query(45, ge=1, le=200), session: Session = Depends(get_session)) -> LabArrivals:
    """The newest page loads from the PC and what it is doing. The page asks every few seconds."""
    return lab_arrivals.latest(session, token_set=pc_keys.any_accepted(session),
                               limit=limit)


@router.api_route("/lab/summary", methods=["GET"], response_model=LabSummary)
def lab_summary(days: int = 7, session: Session = Depends(get_session)) -> LabSummary:
    """Median FCP and LCP per profile and load condition, from completed runs."""
    return lab.summary(session, days=max(1, min(days, 90)))


@router.api_route("/lab/loads", methods=["GET"], response_model=LabLoads)
def lab_every_load(metric: str = "largest_paint", days: int = 7, condition: str = "ordinary",
                   fingerprint: list[str] | None = Query(default=None),
                   session: Session = Depends(get_session)) -> LabLoads:
    """Every stored page load per site and profile, with the median, range, middle half and
    outliers, and what was left out and why. ``fingerprint`` (repeatable) limits the profiles."""
    try:
        return lab_loads.every_load(session, metric, days=max(1, min(days, 90)),
                                    condition=_condition(condition), fingerprints=fingerprint)
    except lab_loads.MetricRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.api_route("/lab/raw-loads", methods=["GET"], response_model=RawLoads)
def lab_raw_loads(after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500), run_id: int | None = None,
                  session: Session = Depends(get_session)) -> RawLoads:
    """Page loads exactly as the PC sent them, oldest first: every timing, resource and picture-fill
    step, bad loads included. ``after`` is the last id already read."""
    return lab_loads.raw(session, after=after, limit=limit, run_id=run_id)


@router.api_route("/lab/head-to-head", methods=["GET"], response_model=HeadToHead)
def lab_head_to_head(a: str, b: str, days: int | None = Query(default=None, ge=0), condition: str = "ordinary",
                     smoothness: str | None = None, rule: LabRule | None = None,
                     session: Session = Depends(get_session)) -> HeadToHead:
    """Profile a against profile b over their back-to-back windows: who is clearly better on
    each metric, by how much and on which sites. ``condition`` is "ordinary" or a load
    condition ("load:<id>"); ``smoothness`` tries another smoothness measure ("none" leaves it
    out); ``rule`` tries another way of winning (`domain.lab.LabRule`). Judged from raw each
    time, so any of them re-judges all past testing."""
    try:
        return lab.head_to_head(session, a, b, days=days,
                                condition=_condition(condition), smoothness=smoothness, rule=rule)
    except lab.SmoothnessRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.api_route("/lab/matchups", methods=["GET"], response_model=Matchups)
def lab_matchups(days: int | None = Query(default=None, ge=0), condition: str = "ordinary", rule: LabRule | None = None,
                 session: Session = Depends(get_session)) -> Matchups:
    """Every two profiles that met back to back, each judged as in head-to-head, over the pairs
    the crown is decided from unless ``days`` says otherwise (0: every pair)."""
    found = lab.matchups(session, days=days, condition=_condition(condition), rule=rule)
    found.names = profile_names.names_for(session, {fp for h in found.matchups for fp in (h.a, h.b)})
    return found


@router.api_route("/lab/ranking", methods=["GET"], response_model=Ranking)
def lab_ranking(measure: list[RankMeasure] = Query(default=list(head_to_head_rank.DEFAULT_RULE)), days: int | None = Query(default=None, ge=0),
                condition: str = "ordinary", session: Session = Depends(get_session)) -> Ranking:
    """Every profile ranked by ``measure`` (repeat it to multiply several) from the stored
    back-to-back pairs. For looking only: it never moves the crown."""
    try:
        return head_to_head_rank.ranking(session, measure, days=days, condition=_condition(condition))
    except head_to_head_rank.RuleRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.api_route("/lab/grade-rule", methods=["GET"], response_model=GradePreview)
def lab_grade_rule(measure: list[RankMeasure] = Query(default=[]), days: int = Query(default=0, ge=0), session: Session = Depends(get_session)) -> GradePreview:
    """What would win if ``measure`` (repeatable; none is the standard rule) decided the winner,
    from the last ``days`` of pairs (0: all)."""
    try:
        return grade_rule.preview(session, measure, days)
    except head_to_head_rank.RuleRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/lab/grade-rule", response_model=GradePreview)
def lab_use_grade_rule(choice: GradeChoice, session: Session = Depends(get_session)) -> GradePreview:
    """Let these measures decide the winner. Refused when the winner is no longer the one shown."""
    try:
        return grade_rule.use(session, choice)
    except head_to_head_rank.RuleRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except grade_rule.NotUsable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _condition(asked: str) -> str | None:
    """``condition_of``'s value for what the caller typed: "ordinary" is no background load."""
    return None if asked == "ordinary" else asked
