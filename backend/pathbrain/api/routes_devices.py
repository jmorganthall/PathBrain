"""The Devices page (`pathbrain.devices`): every machine that can run tests."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from .. import devices, forced_test, lab, lock_test, pc_keys, pc_links, pc_rank, testing_hours
from ..config_store import get_config
from ..database import get_session
from ..domain.devices import DevicesView, ForceAnswer, ForceAsk, ForcedTest, LinkChoice, LockTest, PcName
from ..domain.testing_hours import HoursChoice
from .routes_lab import _quiet

router = APIRouter()


@router.api_route("/devices", methods=["GET"], response_model=DevicesView)
def list_devices(session: Session = Depends(get_session)) -> DevicesView:
    """The server and every PC that has connected or measured, with what each is doing now."""
    return devices.view(session, lab.lab_config(get_config(session)),
                        token_set=pc_keys.any_accepted(session))


@router.put("/devices/link", response_class=Response, status_code=204)
def set_link(choice: LinkChoice, session: Session = Depends(get_session)) -> Response:
    """Say whether a PC is wired or on Wi-Fi. It counts from the next page loads on."""
    pc_links.choose(session, choice.device, choice.link)
    pc_rank.refresh(session)
    return Response(status_code=204)


@router.put("/devices/hours", response_class=Response, status_code=204)
def set_hours(choice: HoursChoice, session: Session = Depends(get_session)) -> Response:
    """Set when a PC may measure, and whether it must be idle then. No windows: any time it is idle."""
    try:
        testing_hours.choose(session, choice.device, choice.hours)
    except testing_hours.HoursRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(status_code=204)


@router.post("/devices/disconnect", response_class=Response, status_code=204)
def disconnect(pc: PcName, session: Session = Depends(get_session)) -> Response:
    """Take back a PC's key: it can't check in or send anything until it is connected again."""
    pc_keys.disconnect(session, pc.device)
    return Response(status_code=204)


@router.post("/devices/force", status_code=202, response_model=ForceAnswer)
def force_test(ask: ForceAsk, session: Session = Depends(get_session)) -> ForceAnswer:
    """Force test now: one round on this PC, or a 1 or 5 minute test, even while someone is
    using it. The page asks the person to confirm first. Never writes the firewall."""
    try:
        return forced_test.ask(ask.device, lab.lab_config(get_config(session)), ask.minutes)
    except forced_test.CannotForce as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/devices/lock-test", status_code=202, response_model=LockTest)
def test_while_locked(ask: ForceAsk, session: Session = Depends(get_session)) -> LockTest:
    """Check whether this PC's browser can time pages with Windows locked. Measures nothing."""
    try:
        return lock_test.ask(ask.device, quiet=_quiet(get_config(session)))
    except lock_test.CannotTest as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/devices/force/stop", response_model=ForcedTest | None)
def stop_forced_test() -> ForcedTest | None:
    """Stop the forced test, or take it out of the queue."""
    return forced_test.stop("Stopped.")
