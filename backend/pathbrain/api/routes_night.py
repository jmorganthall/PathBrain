"""The night (`pathbrain.night`): how far it is, and Stop."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import night
from ..database import get_session
from ..domain.night import NightView

router = APIRouter()


@router.api_route("/night", methods=["GET"], response_model=NightView)
def read(session: Session = Depends(get_session)) -> NightView:
    return night.view(session)


@router.post("/night/stop", response_model=NightView)
def stop(session: Session = Depends(get_session)) -> NightView:
    """No more tests tonight. The live settings go back at once; tomorrow it starts as usual."""
    night.stop(session)
    return night.view(session)
