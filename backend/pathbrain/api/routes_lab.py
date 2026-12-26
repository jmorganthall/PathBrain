"""The desktop lab (`pathbrain.lab`): the extension's window and upload endpoints, plus the
summary read.

The window and upload need the same LAN token as field ingest (``Authorization: Bearer``);
with no token set they answer 404. The summary is an ordinary read, like the rest of the API.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import desktop, lab
from ..config import get_settings
from ..config_store import get_config
from ..database import get_session
from ..domain.lab import HeadToHead, LabBatch, LabStatus, LabStored, LabSummary, LabWindow, Standings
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
               session: Session = Depends(get_session)) -> LabWindow:
    """Is it the desktop's turn to measure? Asked by the extension every 30 seconds, and once
    more with ``measuring`` as it starts a round. Each ask is also its check-in."""
    desktop.check_in(device=device, idle=idle, measuring=measuring, version=version, clock=clock)
    return lab.current_window(session, get_config(session))


@router.post("/lab/samples", dependencies=[Depends(_token_ok)], response_model=LabStored)
def lab_samples(batch: LabBatch, session: Session = Depends(get_session)) -> LabStored:
    """Append one round of page loads for the window it measured."""
    try:
        stored = lab.store_batch(session, batch)
    except lab.BatchRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    cfg = lab.lab_config(get_config(session))
    desktop.round_stored(batch.window_id, stored.stored, len(cfg.sites) * cfg.loads_per_site,
                         batch.device)
    return stored


@router.api_route("/lab/status", methods=["GET"], response_model=LabStatus)
def lab_status(session: Session = Depends(get_session)) -> LabStatus:
    """Is the test desktop connected, in use, ready or measuring?"""
    return desktop.status(lab.lab_config(get_config(session)),
                          token_set=bool(get_settings().field_ingest_token.get_secret_value()))


@router.api_route("/lab/summary", methods=["GET"], response_model=LabSummary)
def lab_summary(days: int = 7, session: Session = Depends(get_session)) -> LabSummary:
    """Median FCP and LCP per profile and load condition, from completed runs."""
    return lab.summary(session, days=max(1, min(days, 90)))


@router.api_route("/lab/head-to-head", methods=["GET"], response_model=HeadToHead)
def lab_head_to_head(a: str, b: str, days: int = 7,
                     rule: str = "paint_intersection,latency_under_load",
                     session: Session = Depends(get_session)) -> HeadToHead:
    """Profile a against profile b: who won every lab metric in each back-to-back pair of
    windows, and who won the pair under ``rule`` (comma-separated metrics, first decides).
    Judged from raw each time, so a new rule re-judges all past testing."""
    try:
        return lab.head_to_head(session, a, b, days=max(1, min(days, 90)),
                                rule=tuple(m.strip() for m in rule.split(",") if m.strip()))
    except lab.RuleRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.api_route("/lab/standings", methods=["GET"], response_model=Standings)
def lab_standings(days: int = 7, session: Session = Depends(get_session)) -> Standings:
    """Every profile, nearest first to the fastest largest paint and fastest first paint."""
    return lab.standings(session, days=max(1, min(days, 90)))
