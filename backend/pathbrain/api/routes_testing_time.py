"""How testing time on a PC is shared out (`pathbrain.matchmaking`)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import matchmaking
from ..database import get_session
from ..domain.matchmaking import TestingTime

router = APIRouter()


@router.api_route("/testing-time", methods=["GET"], response_model=TestingTime)
def read(session: Session = Depends(get_session)) -> TestingTime:
    return matchmaking.settings(session)


@router.put("/testing-time", response_model=TestingTime)
def change(new: TestingTime, session: Session = Depends(get_session)) -> TestingTime:
    """It holds from the next test on."""
    matchmaking.change(session, new)
    return matchmaking.settings(session)
