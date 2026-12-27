"""Puts the firewall back if the removed Blind test was cut off by a restart.

Nothing starts a Blind test any more, but one could have been running when PathBrain was updated
to the version without it. Its starting settings are in ``blind_sessions``.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .database import session_scope
from .firewall_write import apply_changes
from .logging_config import get_logger
from .models import BlindSession, BlindSessionStatus
from .providers import get_provider
from .session_runtime import SessionAbort, describe_failure
from .settings_profile import plan_apply

log = get_logger("blind_restore")


def _restore(baseline: list[dict]) -> None:
    provider = get_provider()
    changes, _ = plan_apply(baseline, provider.discover())
    apply_changes(provider, changes)
    left, _ = plan_apply(baseline, provider.discover())
    if left:
        raise SessionAbort(f"{len(left)} setting(s) still differ from before the Blind test.")


def reconcile_interrupted_blind_sessions() -> int:
    """At startup: put back the settings of a session left running, and close it. Returns how
    many were closed."""
    with session_scope() as session:
        rows = session.scalars(select(BlindSession).where(
            BlindSession.status.in_([BlindSessionStatus.RUNNING, BlindSessionStatus.PENDING]))).all()
        for row in rows:
            row.error = "PathBrain restarted during the session. Your settings were put back."
            if not row.baseline:
                row.error = "PathBrain restarted before the session began. Nothing had been changed."
            else:
                try:
                    _restore(row.baseline)
                except Exception as exc:  # noqa: BLE001 — startup must go on
                    log.exception("Blind test %s: restore after a restart failed", row.id)
                    row.error = ("PathBrain restarted during the session and your settings were NOT put "
                                 f"back. {describe_failure(exc)}")
            row.status, row.finished_at = BlindSessionStatus.FAILED, datetime.now(timezone.utc)
        if rows:
            log.warning("Closed %s interrupted Blind test session(s)", len(rows))
        return len(rows)
