"""Does the compose file this container was started from still match the repository's?

An update replaces the image, never the compose file, which lives on the host. So a variable or
a limit added to ``docker-compose.ghcr.yml`` never reaches an existing install, and the feature
behind it is quietly off. The container can see what it was given: this compares that with what
the repository's file would have set, and says what each missing line is for. Read-only; values
are never returned, only whether there is one.
"""
from __future__ import annotations

import os

from .config import get_settings
from .domain.update import ComposeItem, DeploymentReport, MissingLine
from .resource_guard import _cgroup_memory

_PIDS_MAX = ("/sys/fs/cgroup/pids.max", "/sys/fs/cgroup/pids/pids.max")
_PING_RANGE = "/proc/sys/net/ipv4/ping_group_range"


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _pids_limited() -> bool:
    values = [v for v in map(_read, _PIDS_MAX) if v is not None]
    return not values or any(v != "max" for v in values)  # unreadable is not "missing"


def _memory_limited() -> bool:
    used, limit = _cgroup_memory()
    return used is None or limit is not None


def _ping_allowed() -> bool:
    value = _read(_PING_RANGE)
    if value is None:
        return True
    low, high = (int(x) for x in value.split())
    return low <= 0 <= high


ITEMS: tuple[ComposeItem, ...] = (
    ComposeItem("PATHBRAIN_FIELD_INGEST_TOKEN", "environment",
         'PATHBRAIN_FIELD_INGEST_TOKEN: "${PATHBRAIN_FIELD_INGEST_TOKEN:-}"',
         "Lets the browser extension on your PC send its measurements. Put the value in .env.",
         lambda: bool(get_settings().field_ingest_token.get_secret_value())),
    ComposeItem("WATCHTOWER_URL", "environment", 'WATCHTOWER_URL: "${WATCHTOWER_URL:-}"',
         "Turns on the Update now button.", lambda: bool(get_settings().watchtower_url.strip())),
    ComposeItem("WATCHTOWER_TOKEN", "environment", 'WATCHTOWER_TOKEN: "${WATCHTOWER_TOKEN:-}"',
         "Watchtower refuses the Update now button without it. Put the value in .env.",
         lambda: bool(get_settings().watchtower_token.strip())),
    ComposeItem("TZ", "environment", 'TZ: "${TZ:-UTC}"',
         "Your time zone, such as America/Chicago, for log times and any schedule saved without a zone.",
         lambda: bool(os.getenv("TZ"))),
    ComposeItem("mem_limit", "pathbrain", "mem_limit: 4g",
         "Stops a runaway test browser from using up the whole server's memory.",
         _memory_limited),
    ComposeItem("pids_limit", "pathbrain", "pids_limit: 2048",
         "Stops a runaway test browser from filling the server with processes.", _pids_limited),
    ComposeItem("ping_group_range", "sysctls", "- net.ipv4.ping_group_range=0 2147483647",
         "Without it every ping test reports 100% loss.", _ping_allowed),
)


def _in_container() -> bool:
    return os.path.exists("/.dockerenv")


def report() -> DeploymentReport:
    if not _in_container():
        return DeploymentReport(checked=False)
    missing = [MissingLine(key=i.key, where=i.where, line=i.line, why=i.why) for i in ITEMS if not i.present()]
    return DeploymentReport(checked=True, missing=missing)
