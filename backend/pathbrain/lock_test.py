"""Test while locked: can a PC's browser still time pages with Windows locked?

A check of the browser, not a measurement. The extension loads the test sites two ways while the
computer is locked (`extension/background.js`, ``lockTest``) and sends back what it saw in words.
Nothing here is stored with page loads or used in any result, so it lives in memory: a restart
forgets it, and the extension's Settings page still shows its own copy."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from . import desktop
from .domain.devices import LockTest
from .logging_config import get_logger

log = get_logger(__name__)

#: An ask the PC hasn't picked up by now is dropped, so it can't start long after the button.
ASK_LASTS = timedelta(seconds=60)

_lock = threading.Lock()
_asked: dict[str | None, datetime] = {}
_latest: dict[str | None, LockTest] = {}


class CannotTest(ValueError):
    """Why this PC can't be asked now, in words for the person who pressed the button."""


def reset() -> None:
    """Forget everything (tests)."""
    with _lock:
        _asked.clear()
        _latest.clear()


def ask(device: str | None, *, quiet: bool) -> LockTest:
    """Ask this PC to run the test at its next check-in, a few seconds away."""
    seen = desktop.seen(device)
    if seen is None:
        raise CannotTest("That PC isn't connected.")
    if not seen.can_lock_test:
        raise CannotTest("That PC's extension is too old for this. Update it first.")
    if not quiet:
        raise CannotTest("A test is running, queued or due within 30 minutes. Try again after it.")
    now = datetime.now(timezone.utc)
    with _lock:
        _asked[device] = now
        _latest[device] = LockTest(device=device, at=now, lines=["Asking the PC. Lock it now (Windows key + L)."])
    log.info("Lock test asked of %s", device or "the unnamed PC")
    return _latest[device]


def take(device: str | None) -> bool:
    """Should this PC start the test now? True once for each ask."""
    with _lock:
        at = _asked.pop(device) if device in _asked else None
    starts = at is not None and datetime.now(timezone.utc) - at < ASK_LASTS
    if starts:
        desktop.lock_testing(device, True)
    return starts


def report(test: LockTest) -> None:
    """What the PC has found so far, or at the end (``done``)."""
    with _lock:
        _latest[test.device] = test
    desktop.lock_testing(test.device, not test.done)
    if test.done:
        log.info("Lock test on %s: %s", test.device or "the unnamed PC", " | ".join(test.lines))


def latest(device: str | None) -> LockTest | None:
    with _lock:
        return _latest[device] if device in _latest else None
