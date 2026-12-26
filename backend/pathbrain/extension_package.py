"""The browser extension as a download, from the copy this build ships.

So the extension on the test desktop always matches the PathBrain it talks to. The zip carries
the address it was downloaded from (``pathbrain.json``), which the extension offers on its
options page. It never carries the upload token.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from .config import get_settings
from .domain.lab import ExtensionFile, ExtensionFiles

#: The repository's ``extension/``; ``/app/extension`` in the image.
SOURCE = Path(__file__).resolve().parents[2] / "extension"
#: The folder inside the zip, which is what the browser is pointed at.
FOLDER = "pathbrain-extension"
_LEFT_OUT = {"test", "package.json"}


def version() -> str | None:
    """The shipped extension's version, or None when this install doesn't carry it."""
    try:
        return str(json.loads((SOURCE / "manifest.json").read_text())["version"])
    except (OSError, ValueError, KeyError):
        return None


def _numbers(v: str) -> tuple[int, ...] | None:
    try:
        return tuple(int(p) for p in v.split("."))
    except ValueError:
        return None


def newer_than(running: str | None) -> str | None:
    """The shipped version if it is later than the one a PC runs, else None. Never an older one:
    a PathBrain rolled back must not take away an extension's ability to update itself."""
    shipped = version()
    if shipped is None or running is None or not get_settings().git_sha:
        return None
    ours, theirs = _numbers(shipped), _numbers(running)
    return shipped if ours is not None and theirs is not None and ours > theirs else None


def files() -> ExtensionFiles | None:
    """Every file an installed copy replaces to become this version, or None when this install doesn't
    carry the extension or wasn't built from a published commit. The address file stays as it was; the start script isn't part of what runs."""
    shipped, commit = version(), get_settings().git_sha
    if shipped is None or not commit:
        return None
    out = []
    for path in sorted(SOURCE.rglob("*")):
        rel = path.relative_to(SOURCE)
        if path.is_file() and rel.parts[0] not in _LEFT_OUT and path.suffix != ".cmd":
            out.append(ExtensionFile(path=rel.as_posix(), text=path.read_bytes().decode("utf-8")))
    return ExtensionFiles(version=shipped, commit=commit, files=out)


def build(server: str) -> bytes:
    """The zip, for a browser that reached PathBrain at ``server`` (an origin)."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(SOURCE.rglob("*")):
            rel = path.relative_to(SOURCE)
            if path.is_file() and rel.parts[0] not in _LEFT_OUT:
                z.write(path, f"{FOLDER}/{rel.as_posix()}")
        z.writestr(f"{FOLDER}/pathbrain.json", json.dumps({"server": server}))
    return out.getvalue()
