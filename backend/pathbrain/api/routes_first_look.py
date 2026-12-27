"""The first look (`pathbrain.first_look`): one PC test each for the top profiles, with no crown."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import first_look
from ..database import get_session
from ..domain.first_look import MOST, FirstLookAsk, FirstLookPlan, FirstLookView

router = APIRouter()


@router.api_route("/first-look", methods=["GET"], response_model=FirstLookView)
def read(session: Session = Depends(get_session)) -> FirstLookView:
    """How far it is, and how each profile did against the ones tested right before and after it."""
    return first_look.view(session)


@router.api_route("/first-look/plan", methods=["GET"], response_model=FirstLookPlan)
def plan(top: int = Query(default=20, ge=2, le=MOST), session: Session = Depends(get_session)) -> FirstLookPlan:
    """Which profiles a press would test, and which of them can be switched to in the daytime."""
    return first_look.plan(session, top)


@router.post("/first-look", response_model=FirstLookView)
def start(ask: FirstLookAsk, session: Session = Depends(get_session)) -> FirstLookView:
    """Test each once as soon as a PC is free, or tonight instead of the race. PathBrain switches
    the live firewall profile while it runs, and puts the settings back after."""
    try:
        first_look.start(session, ask)
    except first_look.CannotLook as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return first_look.view(session)


@router.post("/first-look/stop", response_model=FirstLookView)
def stop(session: Session = Depends(get_session)) -> FirstLookView:
    first_look.stop(session)
    return first_look.view(session)
