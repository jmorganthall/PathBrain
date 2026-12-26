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
