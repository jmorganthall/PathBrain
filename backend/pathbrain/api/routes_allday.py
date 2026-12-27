"""All-day testing (`pathbrain.allday`): its switch, its pause, and what it found."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import allday
from ..database import get_session
from ..domain.allday import AlldayDetail, AlldayPause, AlldaySet, AlldayView

router = APIRouter()


@router.api_route("/allday", methods=["GET"], response_model=AlldayView)
def read(session: Session = Depends(get_session)) -> AlldayView:
    """Is it on, what is it doing, and which profiles does it switch between?"""
    return allday.view(session)


@router.api_route("/allday/detail", methods=["GET"], response_model=AlldayDetail)
def detail(session: Session = Depends(get_session)) -> AlldayDetail:
    """The live settings against each profile so far, and the profiles that can be chosen."""
    return allday.detail(session)


@router.put("/allday", response_model=AlldayView)
def change(ask: AlldaySet, session: Session = Depends(get_session)) -> AlldayView:
    """Turn it on or off, or choose its profiles. While it is on, PathBrain switches the live
    firewall profile during the testing hours set on a PC, and puts it back after one or two pairs."""
    try:
        allday.change(session, ask)
    except allday.CannotSet as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return allday.view(session)


@router.post("/allday/pause", response_model=AlldayView)
def pause(ask: AlldayPause, session: Session = Depends(get_session)) -> AlldayView:
    """No more today. A pair under way ends now and the settings go back."""
    allday.pause(session, ask.timezone)
    return allday.view(session)


@router.post("/allday/resume", response_model=AlldayView)
def resume(session: Session = Depends(get_session)) -> AlldayView:
    allday.resume(session)
    return allday.view(session)
