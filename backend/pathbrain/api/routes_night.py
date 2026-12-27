"""The night (`pathbrain.night`): how far it is, and Stop."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import night
from ..database import get_session
from ..domain.night import NightSet, NightView

router = APIRouter()


@router.api_route("/night", methods=["GET"], response_model=NightView)
def read(session: Session = Depends(get_session)) -> NightView:
    return night.view(session)


@router.put("/night", response_model=NightView)
def switch(ask: NightSet, session: Session = Depends(get_session)) -> NightView:
    """Light tests first at night, or the old race. Tests under way end when it is switched to the race."""
    night.switch(session, ask.light_first)
    return night.view(session)


@router.post("/night/stop", response_model=NightView)
def stop(session: Session = Depends(get_session)) -> NightView:
    """No more tests tonight. The live settings go back at once; tomorrow it starts as usual."""
    night.stop(session)
    return night.view(session)
