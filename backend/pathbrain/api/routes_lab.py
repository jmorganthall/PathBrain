"""The desktop lab (`pathbrain.lab`): the extension's window and upload endpoints, plus the
summary read.

The window and upload need the same LAN token as field ingest (``Authorization: Bearer``);
with no token set they answer 404. The summary is an ordinary read, like the rest of the API.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import lab
from ..config_store import get_config
from ..database import get_session
from ..domain.lab import HeadToHead, LabBatch, LabStored, LabSummary, LabWindow, Matchups
from .routes_field import _token_ok

router = APIRouter()

WINDOW_PATH = "/api/lab/window"
SAMPLES_PATH = "/api/lab/samples"


@router.api_route("/lab/window", methods=["GET"], dependencies=[Depends(_token_ok)],
                  response_model=LabWindow)
def lab_window(session: Session = Depends(get_session)) -> LabWindow:
    """Is a profile live for testing right now? Asked by the extension every minute."""
    return lab.current_window(session, get_config(session))


@router.post("/lab/samples", dependencies=[Depends(_token_ok)], response_model=LabStored)
def lab_samples(batch: LabBatch, session: Session = Depends(get_session)) -> LabStored:
    """Append one round of page loads for the window it measured."""
    try:
        return lab.store_batch(session, batch)
    except lab.BatchRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.api_route("/lab/summary", methods=["GET"], response_model=LabSummary)
def lab_summary(days: int = 7, session: Session = Depends(get_session)) -> LabSummary:
    """Median FCP and LCP per profile and load condition, from completed runs."""
    return lab.summary(session, days=max(1, min(days, 90)))


@router.api_route("/lab/head-to-head", methods=["GET"], response_model=HeadToHead)
def lab_head_to_head(a: str, b: str, days: int = 7, condition: str = "ordinary",
                     smoothness: str | None = None,
                     session: Session = Depends(get_session)) -> HeadToHead:
    """Profile a against profile b over their back-to-back windows: who is clearly better on
    each metric, by how much and on which sites. ``condition`` is "ordinary" or a load
    condition ("load:<id>"); ``smoothness`` tries another smoothness measure ("none" leaves it
    out). Judged from raw each time, so either one re-judges all past testing."""
    try:
        return lab.head_to_head(session, a, b, days=max(1, min(days, 90)),
                                condition=_condition(condition), smoothness=smoothness)
    except lab.SmoothnessRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.api_route("/lab/matchups", methods=["GET"], response_model=Matchups)
def lab_matchups(days: int = 7, condition: str = "ordinary",
                 session: Session = Depends(get_session)) -> Matchups:
    """Every two profiles that met back to back, each judged as in head-to-head."""
    return lab.matchups(session, days=max(1, min(days, 90)), condition=_condition(condition))


def _condition(asked: str) -> str | None:
    """``condition_of``'s value for what the caller typed: "ordinary" is no background load."""
    return None if asked == "ordinary" else asked
