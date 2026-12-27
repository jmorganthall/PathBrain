"""How much the front profiles' tests vary (`spread_of_tests`), for the FCP x LCP charts."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import spread_of_tests
from ..database import get_session
from ..domain.spread_of_tests import Spreads

router = APIRouter()


@router.api_route("/lab/test-spread", methods=["GET"], response_model=Spreads)
def get_test_spread(session: Session = Depends(get_session)) -> Spreads:
    return spread_of_tests.build(session)
