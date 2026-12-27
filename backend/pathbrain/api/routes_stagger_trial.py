"""The staggered-loading experiment (`pathbrain.stagger_trial`)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import stagger_trial
from ..database import get_session
from ..domain.stagger_trial import StaggerTrialView

router = APIRouter()


@router.api_route("/stagger-trial", methods=["GET"], response_model=StaggerTrialView)
def read(session: Session = Depends(get_session)) -> StaggerTrialView:
    """How far it is, and which runs measured which profile which way."""
    return stagger_trial.view(session)


@router.post("/stagger-trial", response_model=StaggerTrialView)
def start(device: str, session: Session = Depends(get_session)) -> StaggerTrialView:
    """Start it. PathBrain switches the live firewall profile while it runs, and puts the settings
    back after."""
    try:
        stagger_trial.start(session, device)
    except stagger_trial.CannotStart as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return stagger_trial.view(session)


@router.post("/stagger-trial/stop", response_model=StaggerTrialView)
def stop(session: Session = Depends(get_session)) -> StaggerTrialView:
    stagger_trial.stop(session)
    return stagger_trial.view(session)
