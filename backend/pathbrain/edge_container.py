"""A clean Microsoft Edge with PathBrain's own extension, in a container of its own.

``python -m pathbrain.edge_container`` is all that container runs. It uses the PathBrain image, which
already carries the libraries a browser needs, a virtual display and the extension's files, so the
extension always matches the PathBrain it was built with. Nothing in it needs a person:

* Edge is downloaded from Microsoft each time the container is created, and checked for a newer
  version each time it starts. It isn't in the image, because it is Microsoft's to hand out.
* The extension is loaded from a copy of ``extension/`` that may reach every site, so the browser has
  nothing to ask. The browser is signed in to nothing and starts with an empty profile.
* It connects as :data:`DEVICE`, **on trial** (`domain.lab.ConnectAsk`): it measures only in a forced
  test, and its loads never count for a profile. A PathBrain too old to know trials refuses it.

It holds none of PathBrain's data and talks to it only as any test PC does.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

DEVICE = "NAS Edge"
#: PathBrain, when both containers are in one compose file. Another address goes on the command line.
SERVER = "http://pathbrain:8000"
PACKAGES = "https://packages.microsoft.com/repos/edge"
#: The repository's ``extension/``; ``/app/extension`` in the image.
EXTENSION = Path(__file__).resolve().parents[2] / "extension"
HOME = Path(tempfile.gettempdir()) / "pathbrain-edge"
DISPLAY = ":99"
RETRY_S = 15
WORKER = "container.js"


class CannotRun(RuntimeError):
    """Trying again won't help; the message says why."""


def say(text: str) -> None:
    print(text, flush=True)


# ── Edge itself ─────────────────────────────────────────────────────────────────────────


def newest(index: str) -> tuple[str, str, str]:
    """``(version, path, sha256)`` of the newest stable Edge in Microsoft's package index."""
    found = []
    for block in index.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(" "))
        if "Package" in fields and fields["Package"] == "microsoft-edge-stable":
            found.append((fields["Version"], fields["Filename"], fields["SHA256"]))
    if not found:
        raise ValueError("Microsoft's package index lists no Edge")
    return max(found, key=lambda f: [int(n) for n in f[0].replace("-", ".").split(".")])


def install_edge() -> Path:
    """The newest Edge's program, downloaded unless this container already has it."""
    with urllib.request.urlopen(f"{PACKAGES}/dists/stable/main/binary-amd64/Packages.gz", timeout=60) as res:
        version, path, sha256 = newest(gzip.decompress(res.read()).decode())
    folder = HOME / f"edge-{version}"
    program = folder / "opt/microsoft/msedge/msedge"
    if program.exists():
        return program
    say(f"Downloading Microsoft Edge {version}.")
    deb, unpacked = HOME / "edge.deb", HOME / "unpacking"
    digest = hashlib.sha256()
    with urllib.request.urlopen(f"{PACKAGES}/{path}", timeout=60) as res, deb.open("wb") as out:
        while chunk := res.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256:
        raise ValueError("the Edge download didn't match Microsoft's checksum")
    shutil.rmtree(unpacked, ignore_errors=True)
    subprocess.run(["dpkg-deb", "-x", str(deb), str(unpacked)], check=True)
    deb.unlink()
    for old in HOME.glob("edge-*"):
        shutil.rmtree(old)
    unpacked.rename(folder)  # last, so a half-unpacked Edge is never taken for a whole one
    return program


# ── Connecting, and the extension ───────────────────────────────────────────────────────


def extension_id(manifest: dict) -> str:
    """The ID the browser gives an extension with this manifest's key."""
    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def connect(server: str, manifest: dict) -> str:
    """A key for this browser; the one from its last start stops working."""
    req = urllib.request.Request(
        f"{server}/api/lab/connect", method="POST",
        data=json.dumps({"device": DEVICE, "same_pc": True, "trial": True}).encode(),
        headers={"Content-Type": "application/json", "Origin": f"chrome-extension://{extension_id(manifest)}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.load(res)["token"]
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 422):
            raise CannotRun("This PathBrain is too old for the Edge container. Update PathBrain first.") from exc
        raise


def prepare_extension(server: str, token: str, manifest: dict, folder: Path) -> None:
    """A copy of the extension that is already connected and may reach every site."""
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(EXTENSION, folder, ignore=shutil.ignore_patterns("test", "package.json", "*.cmd"))
    (folder / "manifest.json").write_text(json.dumps({
        **manifest, "host_permissions": ["*://*/*"], "optional_host_permissions": [],
        "background": {"service_worker": WORKER}}))
    settings = json.dumps({"upload": {"server": server, "token": token}, "lab": {"enabled": True, "device": DEVICE}, "sites": []})
    # PathBrain's list of test sites is this browser's list too: nobody is here to press Allow.
    (folder / WORKER).write_text(
        f"chrome.storage.local.set({settings});\n"
        "chrome.storage.onChanged.addListener((changes, area) => {\n"
        '  if (area === "local" && changes.lab_sites) chrome.storage.local.set({ sites: changes.lab_sites.newValue || [] });\n'
        "});\n"
        'importScripts("background.js");\n')


# ── Running ─────────────────────────────────────────────────────────────────────────────


def command(program: Path, extension: Path, profile: Path) -> list[str]:
    return [
        str(program), f"--user-data-dir={profile}", f"--load-extension={extension}",
        # Docker doesn't let a browser build its own sandbox; the container, which has no rights and
        # none of PathBrain's files, is the wall instead.
        "--no-sandbox",
        "--no-first-run", "--no-default-browser-check",
        # Nothing of Edge's own on the line while a page is timed.
        "--disable-background-networking", "--disable-component-update", "--disable-sync",
        "--window-size=1400,1000", "about:blank"]


def run(server: str) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((EXTENSION / "manifest.json").read_text())
    program = patiently("Edge couldn't be downloaded", install_edge)
    token = patiently(f"PathBrain didn't answer at {server}", lambda: connect(server, manifest))
    extension = HOME / "extension"
    prepare_extension(server, token, manifest, extension)
    # A container that was stopped and started again still has the last display's lock.
    Path(f"/tmp/.X{DISPLAY[1:]}-lock").unlink(missing_ok=True)
    display = subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0", "1400x1000x24", "-nolisten", "tcp"], stderr=subprocess.DEVNULL)
    say(f"Connected to {server} as {DEVICE}, with extension {manifest['version']}.")
    while display.poll() is None:
        profile = HOME / "profile"
        shutil.rmtree(profile, ignore_errors=True)
        browser = subprocess.Popen(command(program, extension, profile), env={**os.environ, "DISPLAY": DISPLAY},
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        say(f"Edge ended ({browser.wait()}). Starting it again.")
        time.sleep(RETRY_S)
    raise CannotRun("The virtual display ended.")


def patiently(what: str, step):
    """``step()``, tried until it works: PathBrain or the internet may be a moment behind."""
    while True:
        try:
            return step()
        except (OSError, ValueError) as exc:
            say(f"{what} ({exc}). Trying again in {RETRY_S} s.")
            time.sleep(RETRY_S)


def main() -> None:
    try:
        run(sys.argv[1].rstrip("/") if len(sys.argv) > 1 else SERVER)
    except CannotRun as exc:
        say(str(exc))
        time.sleep(60)  # Docker starts the container again at once
        sys.exit(1)


if __name__ == "__main__":
    main()
