"""The Devices page (`pathbrain.devices`): every machine that can run tests."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import devices, lab
from ..config import get_settings
from ..config_store import get_config
from ..database import get_session
from ..domain.devices import DevicesView

router = APIRouter()


@router.api_route("/devices", methods=["GET"], response_model=DevicesView)
def list_devices(session: Session = Depends(get_session)) -> DevicesView:
    """The server and every PC that has connected or measured, with what each is doing now."""
    return devices.view(session, lab.lab_config(get_config(session)),
                        token_set=bool(get_settings().field_ingest_token.get_secret_value()))
