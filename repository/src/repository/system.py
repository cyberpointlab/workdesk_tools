"""Reads the machine state into a Snapshot. The only place (besides actions) that runs external commands."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from .model import Deb, Snapshot, Tool

# Directories searched for commands, even when they are not on the PATH of the shell that started the program.
EXTRA_DIRS = ("~/.local/bin", "~/go/bin", "/usr/local/bin", "/usr/local/sbin", "/usr/sbin",
              "/sbin", "/snap/bin")
LOCAL_DIRS = ("/usr/local/bin", "~/go/bin")


def _run(argv: list[str], timeout: int = 30) -> str:
    """Output of a command; empty string if the command does not exist or fails."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout


def search_path() -> str:
    parts = os.environ.get("PATH", "").split(os.pathsep)
    for d in EXTRA_DIRS:
        d = os.path.expanduser(d)
        if d not in parts:
            parts.append(d)
    return os.pathsep.join(p for p in parts if p)


def read_deb() -> dict[str, Deb]:
    output = _run(["dpkg-query", "-W", "-f",
                   "${Package}\t${Version}\t${Priority}\t${Essential}\t${db:Status-Abbrev}\t"
                   "${binary:Summary}\n"])
    packages: dict[str, Deb] = {}
    for line in output.splitlines():
        d = line.split("\t")
        if len(d) < 6 or not d[4].startswith("ii"):
            continue
        packages[d[0]] = Deb(version=d[1], description=d[5], priority=d[2], essential=d[3] == "yes")
    return packages


def read_pipx() -> dict[str, tuple[str, tuple[str, ...]]]:
    output = _run(["pipx", "list", "--json"], timeout=60)
    try:
        venvs = json.loads(output).get("venvs", {}) if output else {}
    except json.JSONDecodeError:
        return {}
    result = {}
    for name, v in venvs.items():
        main = (v.get("metadata") or {}).get("main_package") or {}
        result[name] = (main.get("package_version") or "", tuple(main.get("apps") or ()))
    return result


def parse_uv(output: str) -> dict[str, tuple[str, tuple[str, ...]]]:
    """`uv tool list`: a 'name vX.Y' line, then '- command' for each command."""
    result: dict[str, tuple[str, tuple[str, ...]]] = {}
    name = ""
    for line in output.splitlines():
        if line.startswith("- "):
            if name:
                v, c = result[name]
                result[name] = (v, c + (line[2:].split()[0],))
        elif line.strip():
            d = line.split()
            name = d[0]
            result[name] = (d[1].lstrip("v") if len(d) > 1 else "", ())
    return result


def parse_snap(output: str) -> dict[str, str]:
    result = {}
    for line in output.splitlines()[1:]:
        d = line.split()
        if len(d) >= 2:
            result[d[0]] = d[1]
    return result


def read_owners(paths: list[str]) -> dict[str, str]:
    """Which apt package owns which file (a single dpkg-query call for all of them)."""
    if not paths:
        return {}
    result = {}
    for line in _run(["dpkg-query", "-S", *paths]).splitlines():
        package, _, path = line.partition(": ")
        if path and not package.startswith("diversion"):
            result[path.strip()] = package.split(",")[0].split(":")[0].strip()
    return result


def parse_upgradable(output: str) -> dict[str, str]:
    """`apt list --upgradable`: a 'package/suite version arch [upgradable from: old]' line."""
    result = {}
    for line in output.splitlines():
        d = line.split()
        if len(d) >= 2 and "/" in d[0] and "[upgradable" in line:
            result[d[0].split("/")[0]] = d[1]
    return result


def _ruby_wrapper(p: Path) -> bool:
    try:
        with p.open("rb") as f:
            first = f.readline(120)
    except OSError:
        return False
    return first.startswith(b"#!") and b"ruby" in first


def take_snapshot(tools: list[Tool]) -> Snapshot:
    s = Snapshot(home=os.path.expanduser("~"))
    s.deb = read_deb()
    s.manual = set(_run(["apt-mark", "showmanual"]).split())
    s.pipx = read_pipx()
    s.uv = parse_uv(_run(["uv", "tool", "list"]))
    s.snap = parse_snap(_run(["snap", "list"]))
    s.upgradable = parse_upgradable(_run(["apt", "list", "--upgradable"]))

    lookup = search_path()
    for t in tools:
        for c in t.commands:
            if c in s.paths:
                continue
            # a full path = the proof is a file or directory (a tool with no command on the PATH)
            p = (c if os.path.exists(c) else None) if c.startswith("/") else shutil.which(c, path=lookup)
            if p:
                s.paths[c] = (p, os.path.realpath(p))
    for d in LOCAL_DIRS:
        directory = Path(os.path.expanduser(d))
        if directory.is_dir():
            for f in sorted(directory.iterdir()):
                if f.is_file() or f.is_symlink():
                    s.local[str(f)] = os.path.realpath(f)
                    if not f.is_symlink() and _ruby_wrapper(f):
                        s.gem.add(str(f))

    wanted = {p for pair in s.paths.values() for p in pair} | set(s.local) | set(s.local.values())
    s.owners = read_owners(sorted(wanted))
    return s
