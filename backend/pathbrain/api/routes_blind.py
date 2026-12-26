"""Blind A/B ratings: run a session, press through it, and read how each smoothness measure
compares with the ratings (`pathbrain.blind_ab`, `pathbrain.calibration.blind_compare`)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import blind_ab, job_queue
from ..calibration import blind_compare
from ..database import get_session
from ..domain.blind import (
    BlindAck,
    BlindComparison,
    BlindRate,
    BlindSessionView,
    BlindStart,
    BlindStarted,
    BlindStep,
)

router = APIRouter()


@router.post("/blind/sessions", status_code=202, response_model=BlindStarted)
def start_blind_session(body: BlindStart) -> BlindStarted:
    """Start a session, or queue it. Nothing is written until "I'm ready" is pressed."""
    try:
        blind_ab.check(body.fingerprint_a, body.fingerprint_b)
        submission = job_queue.submit("blind_ab", f"Blind test · {body.pairs} pair(s)", spec=body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return BlindStarted(id=submission.result if submission.started else None, **submission.placement())


@router.api_route("/blind/session", methods=["GET"], response_model=BlindSessionView)
def blind_session() -> BlindSessionView:
    """The newest session. While it runs, this never says which profile is live."""
    return blind_ab.view()


@router.post("/blind/session/next", response_model=BlindSessionView)
def blind_next(body: BlindStep) -> BlindSessionView:
    """ "I'm ready", or "done browsing"."""
    try:
        blind_ab.advance(body.step)
    except blind_ab.StepStale as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return blind_ab.view()


@router.post("/blind/session/rate", response_model=BlindSessionView)
def blind_rate(body: BlindRate) -> BlindSessionView:
    """How the second stretch felt next to the first."""
    try:
        blind_ab.rate(body)
    except blind_ab.StepStale as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return blind_ab.view()


@router.post("/blind/session/stop", response_model=BlindAck)
def blind_stop() -> BlindAck:
    """End the session and put the settings back. Pairs already rated are kept."""
    return BlindAck(ok=blind_ab.stop())


@router.api_route("/blind/comparison", methods=["GET"], response_model=BlindComparison)
def blind_comparison(session: Session = Depends(get_session)) -> BlindComparison:
    """Every candidate measure against every rating so far, read from raw each time."""
    return blind_compare.comparison(session)
