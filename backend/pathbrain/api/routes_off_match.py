"""The SQM off match (`pathbrain.off_match`)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import off_match
from ..database import get_session
from ..domain.off_match import OffMatchView

router = APIRouter()


@router.api_route("/sqm-off-match", methods=["GET"], response_model=OffMatchView)
def read(session: Session = Depends(get_session)) -> OffMatchView:
    """How far it is, and how SQM off compares with the profiles it met."""
    return off_match.view(session)


@router.post("/sqm-off-match", response_model=OffMatchView)
def start(session: Session = Depends(get_session)) -> OffMatchView:
    """Start it. PathBrain turns SQM off on the live firewall for a few minutes at a time while it
    runs, and puts the settings back after."""
    try:
        off_match.start(session)
    except off_match.CannotStart as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return off_match.view(session)


@router.post("/sqm-off-match/stop", response_model=OffMatchView)
def stop(session: Session = Depends(get_session)) -> OffMatchView:
    off_match.stop(session)
    return off_match.view(session)
