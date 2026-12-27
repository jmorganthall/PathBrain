"""Which browsers may send PathBrain measurements.

A person presses Connect in the extension, and PathBrain makes that browser a key of its own
(:func:`connect`), so nothing has to be copied or set on the server. Keys are kept as hashes and
can be taken back one PC at a time (:func:`disconnect`). The one shared token from the server's
settings (``PATHBRAIN_FIELD_INGEST_TOKEN``) still works, for PCs set up with it."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import desktop
from .config import get_settings
from .domain.lab import ConnectAsk, Connected
from .logging_config import get_logger
from .models import LabSample, PcKey

log = get_logger("pc_keys")


class NameTaken(ValueError):
    """Another PC already uses that name; its results would be mixed with this one's."""


def _hash(key: str) -> str:
    # A key is 32 random bytes, so a plain hash can't be guessed back.
    return hashlib.sha256(key.encode()).hexdigest()


def _shared() -> str:
    return get_settings().field_ingest_token.get_secret_value()


def devices(session: Session) -> set[str]:
    """The PCs that have a working key."""
    return set(session.scalars(select(PcKey.device).where(PcKey.revoked_at.is_(None))))


def trials(session: Session) -> set[str]:
    """The devices being tried out (`domain.lab.ConnectAsk.trial`)."""
    return set(session.scalars(select(PcKey.device).where(PcKey.revoked_at.is_(None), PcKey.trial)))


def any_accepted(session: Session) -> bool:
    return bool(_shared()) or session.scalars(select(PcKey.id).where(PcKey.revoked_at.is_(None)).limit(1)).first() is not None


def accepted(session: Session, given: str) -> bool:
    shared = _shared()
    if shared and hmac.compare_digest(given.encode(), shared.encode()):
        return True
    return session.scalars(select(PcKey.id).where(PcKey.key_hash == _hash(given), PcKey.revoked_at.is_(None))).first() is not None


def _known(session: Session) -> set[str | None]:
    """Every name a PC has used: with a key, checked in since the last restart, or in the results."""
    return {*session.scalars(select(PcKey.device).distinct()), *session.scalars(select(LabSample.device).distinct()),
            *(seen.device for seen, *_ in desktop.connected())}


def connect(session: Session, ask: ConnectAsk) -> Connected:
    """A new key for this browser. The PC's earlier key stops working."""
    name = ask.device.strip()
    if not name:
        raise ValueError("Give this PC a name.")
    if name != ask.was and not ask.same_pc and name in _known(session):
        raise NameTaken(f"A PC named {name} is already in PathBrain.")
    _revoke(session, name)
    if ask.was and ask.was != name:
        _revoke(session, ask.was)
        desktop.forget(ask.was)
    key = secrets.token_urlsafe(32)
    session.add(PcKey(device=name, key_hash=_hash(key), trial=ask.trial))
    session.commit()
    log.info("%s is connected%s", name, ", on trial" if ask.trial else "")
    return Connected(device=name, token=key)


def _revoke(session: Session, device: str) -> None:
    session.execute(update(PcKey).where(PcKey.device == device, PcKey.revoked_at.is_(None))
                    .values(revoked_at=datetime.now(timezone.utc)))


def disconnect(session: Session, device: str) -> None:
    _revoke(session, device)
    session.commit()
    desktop.forget(device)
    log.info("%s is disconnected", device)
