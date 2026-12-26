"""How different does one profile look from itself (`pathbrain.lab_selftest`)? Read-only."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import lab_selftest
from ..database import get_session
from ..domain.lab_selftest import SelfTest

router = APIRouter()


@router.api_route("/lab/self-test", methods=["GET"], response_model=SelfTest)
def lab_self_test(days: int = 30, a: str | None = None, b: str | None = None,
                  session: Session = Depends(get_session)) -> SelfTest:
    """Same-profile noise beside the spread between profiles, per metric and instrument, the
    smallest gap a match can show, one match (``a`` against ``b``), and the dropped loads."""
    if bool(a) != bool(b):
        raise HTTPException(status_code=422, detail="Name both profiles, or neither.")
    return lab_selftest.report(session, days=max(1, min(days, 90)), a=a, b=b)
