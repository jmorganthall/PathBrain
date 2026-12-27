"""How each test PC is connected, wired or Wi-Fi, as a person said on the Devices page.

A browser won't tell an extension which one it is, so nothing here decides: :func:`guess` only
suggests an answer from what the PC measured about its connection, for the person to accept or
correct. What was set is saved with every page load the PC sends (`lab.store_batch`), so a
laptop that is wired today and on Wi-Fi tomorrow is two machines to every comparison
(`lab.comparable`), and a PC on Wi-Fi measures only when no other is free (`desktop._pick`).
"""
from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import desktop
from .domain.lab import PcLink
from .logging_config import get_logger
from .models import PcLinkSetting

log = get_logger("pc_links")

#: A PC's usual delay above its median, in ms, that suggests each. In between, no guess.
#: Chosen by judgment, not measured: a cable adds almost none, Wi-Fi shares the air.
WIRED_UNDER_MS = 1.5
WIFI_OVER_MS = 4.0


def current(session: Session) -> Mapping[str | None, PcLink]:
    """What each PC is set to now. A PC nobody set, or set back to "not set", is absent."""
    latest = select(func.max(PcLinkSetting.id)).group_by(PcLinkSetting.device)
    return {r.device: r.link for r in session.scalars(select(PcLinkSetting).where(PcLinkSetting.id.in_(latest)))
            if r.link is not None}


def load(session: Session) -> None:
    """Hand the settings to `desktop`, which picks the PC for each turn."""
    desktop.set_links(current(session))


def choose(session: Session, device: str | None, link: PcLink | None) -> None:
    """Set how a PC is connected, from now on. Page loads it already sent keep what they had."""
    session.add(PcLinkSetting(device=device, link=link))
    session.commit()
    load(session)
    log.info("%s is set to %s", device or "The unnamed PC", link or "not set")


def guess(jitter_ms: float | None) -> PcLink | None:
    """Wired or Wi-Fi, going by how much the PC's small requests to PathBrain vary. None: it
    hasn't said, or it could be either."""
    if jitter_ms is None or WIRED_UNDER_MS <= jitter_ms <= WIFI_OVER_MS:
        return None
    return "wired" if jitter_ms < WIRED_UNDER_MS else "wifi"
