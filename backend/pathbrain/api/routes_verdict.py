"""``GET /api/verdict`` — the crown, who named it and why, and when it last changed.

The one read every view can make instead of resolving the crown for itself (`verdict`).
"""
from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import matchmaking, verdict
from ..database import get_session

router = APIRouter()


@router.get("/verdict")
def get_verdict(
    session: Session = Depends(get_session),
    history: int = Query(20, ge=1, le=200, description="How many past answers to include."),
) -> dict:
    """The Verdict now (resolved live, as Auto-apply resolves it) and its history, newest
    first. Read-only: the history is written by the crown check, never by this read.
    ``looks_best``: the early favorites, only while the PC decides and nobody has won."""
    now = verdict.now(session)
    early = [] if now.fingerprint or now.policy != verdict.LAB_POLICY else matchmaking.looks_best(session)
    return {"verdict": {**now.as_dict(), "looks_best": [asdict(p) for p in early]}, "history": verdict.history(session, history)}
