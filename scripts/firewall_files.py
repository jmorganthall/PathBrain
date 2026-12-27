#!/usr/bin/env python3
"""Which backend files can write to the firewall, worked out from the code.

    python3 scripts/firewall_files.py [repo root]     prints one path per line

The firewall gate (`.github/workflows/firewall-gate.yml`) asks a PR that changes one of these for its
"Firewall interaction" section. It used to hold a list of names, and three files that write were
never added to it. Two kinds of file count:

* the write path itself (``THE_PATH``);
* every file with a function that calls `firewall_write`, or that calls such a function directly.
  The second step is how `challenger` and `crown_follower` write, through `profile_test`.

It stops there on purpose. Files further away only start a session (a button's route, the
scheduler), and with them the gate would ask on most PRs. So a new engine that writes only through
another engine's higher-level function is not found; the engine it calls is.

No dependencies, and it only reads the code, never runs it.
"""
from __future__ import annotations

import ast
import sys
from collections import defaultdict
from pathlib import Path, PurePosixPath

PACKAGE = "backend/pathbrain"
WRITER = "firewall_write.py"
#: Under every write, or in front of it: these never call `firewall_write` themselves.
THE_PATH = (WRITER, "session_runtime.py", "firewall_guard.py", "api/routes_firewall.py")
#: Functions in `firewall_write` that only prepare values.
NOT_WRITES = {"normalize_changes"}

Function = tuple[str, str]  # file, top-level name


def _imports(rel: str, tree: ast.Module, files: set[str]) -> dict[str, tuple[str, str | None]]:
    """What each imported name in a file stands for: a file here, and the name in it (None: the file)."""
    out: dict[str, tuple[str, str | None]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                target = a.name.removeprefix("pathbrain.").replace(".", "/") + ".py"
                if a.name.startswith("pathbrain.") and target in files and a.asname:
                    out[a.asname] = (target, None)
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ""
        if node.level:
            base = PurePosixPath(rel).parents[node.level - 1] / module.replace(".", "/")
        elif module == "pathbrain" or module.startswith("pathbrain."):
            base = PurePosixPath(*module.split(".")[1:])
        else:
            continue
        for a in node.names:
            inside, name = (base / f"{a.name}.py").as_posix(), a.asname or a.name
            if inside in files:
                out[name] = (inside, None)
            elif f"{base}.py" in files:
                out[name] = (f"{base}.py", a.name)
    return out


def _calls(trees: dict[str, ast.Module]) -> dict[Function, set[Function]]:
    """For each top-level function or class, the functions of this package it names."""
    out: dict[Function, set[Function]] = defaultdict(set)
    for rel, tree in trees.items():
        known = _imports(rel, tree, set(trees))
        own = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        for top in tree.body:
            if isinstance(top, (ast.Import, ast.ImportFrom)):
                continue
            me = (rel, getattr(top, "name", "<module>"))
            for n in ast.walk(top):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                    file, name = known.get(n.value.id, ("", ""))
                    if file and name is None:
                        out[me].add((file, n.attr))
                elif isinstance(n, ast.Name):
                    file, name = known.get(n.id, ("", ""))
                    if file and name:
                        out[me].add((file, name))
                    elif n.id in own:
                        out[me].add((rel, n.id))
    return out


def firewall_files(root: Path) -> set[str]:
    """Every file under ``root`` that can write to the firewall, as paths from ``root``."""
    package = root / PACKAGE
    trees = {f.relative_to(package).as_posix(): ast.parse(f.read_text(encoding="utf-8"))
             for f in package.rglob("*.py")}
    calls = _calls(trees)
    writers = {(WRITER, n.name) for n in trees[WRITER].body
               if isinstance(n, ast.FunctionDef) and n.name not in NOT_WRITES}
    for _step in range(2):
        writers |= {me for me, named in calls.items() if named & writers}
    found = {file for file, _name in writers} | set(THE_PATH) | {f for f in trees if f.startswith("providers/")}
    return {f"{PACKAGE}/{f}" for f in found}


if __name__ == "__main__":
    print("\n".join(sorted(firewall_files(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))))
