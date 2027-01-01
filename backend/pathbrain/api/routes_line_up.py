"""The line-up (`pathbrain.line_up`)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import line_up
from ..database import get_session
from ..domain.line_up import LineUpView

router = APIRouter()


@router.api_route("/line-up", methods=["GET"], response_model=LineUpView)
def read(session: Session = Depends(get_session)) -> LineUpView:
    """How far it is, and how each profile did against the others."""
    return line_up.view(session)


@router.post("/line-up", response_model=LineUpView)
def start(session: Session = Depends(get_session)) -> LineUpView:
    """Start it, or carry on with a stopped one. While a round runs the live firewall is on other
    settings, some of them slower and one without shaping; the settings go back after."""
    try:
        line_up.start(session)
    except line_up.CannotStart as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return line_up.view(session)


@router.post("/line-up/stop", response_model=LineUpView)
def stop(session: Session = Depends(get_session)) -> LineUpView:
    line_up.stop(session)
    return line_up.view(session)
