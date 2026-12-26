"""Real-browser field records (S32/S33): the extension's upload endpoint.

Accepted only with a key of a connected browser (`pc_keys`) or the LAN token from config
(``PATHBRAIN_FIELD_INGEST_TOKEN``), sent as ``Authorization: Bearer <token>``. With no token set
and nothing connected the route answers 404, as if it were not there. A missing token answers
401 and a wrong one 403. A token is never logged or echoed. Storing never touches the
firewall (see :mod:`pathbrain.field_ingest`).
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .. import field_ingest, pc_keys
from ..database import get_session

router = APIRouter()


def _token_ok(authorization: str | None = Header(default=None), session: Session = Depends(get_session)) -> None:
    if not pc_keys.any_accepted(session):
        raise HTTPException(status_code=404, detail="Not Found")
    scheme, _, given = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not given.strip():
        raise HTTPException(status_code=401, detail="A field ingest token is required.",
                            headers={"WWW-Authenticate": "Bearer"})
    if not pc_keys.accepted(session, given.strip()):
        raise HTTPException(status_code=403, detail="That field ingest token is not accepted.")


@router.post("/field/records", dependencies=[Depends(_token_ok)])
def ingest_field_records(payload: dict = Body(...), session: Session = Depends(get_session)) -> dict:
    """Append a batch ``{"records": [...]}`` of extension records, unchanged."""
    try:
        records = field_ingest.validate_batch(payload.get("records"))
    except field_ingest.BatchRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return field_ingest.store_batch(session, records)
