"""The Dashboard's results table (`results_table`): what each profile does well and badly."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import results_table
from ..database import get_session
from ..domain.results import ResultsTable, RunningNow, Source

router = APIRouter()


@router.api_route("/results-table", methods=["GET"], response_model=ResultsTable)
def get_results_table(source: Source | None = None, days: int = Query(7, ge=1, le=90),
                      session: Session = Depends(get_session)) -> ResultsTable:
    return results_table.build(session, source=source, days=days)


@router.api_route("/results-table/running", methods=["GET"], response_model=RunningNow | None)
def get_running(session: Session = Depends(get_session)) -> RunningNow | None:
    """The test in progress, for the page to ask every few seconds."""
    return results_table.running(session)
