"""Trial nights of the NAS's Edge (`pathbrain.nas_trial`): the NAS beside the PC, on the same profiles."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import nas_trial
from ..database import get_session
from ..domain.nas_trial import NasTrialView

router = APIRouter()


@router.api_route("/nas-trial", methods=["GET"], response_model=NasTrialView)
def read(session: Session = Depends(get_session)) -> NasTrialView:
    """How the NAS did against the PC on the trial nights so far."""
    return nas_trial.view(session)


@router.post("/nas-trial", response_model=NasTrialView)
def book(session: Session = Depends(get_session)) -> NasTrialView:
    """Book tonight, instead of the race. PathBrain switches the live firewall profile while it
    runs, and puts the settings back after."""
    try:
        nas_trial.book(session)
    except nas_trial.CannotBook as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return nas_trial.view(session)


@router.post("/nas-trial/stop", response_model=NasTrialView)
def stop(session: Session = Depends(get_session)) -> NasTrialView:
    nas_trial.stop(session)
    return nas_trial.view(session)
