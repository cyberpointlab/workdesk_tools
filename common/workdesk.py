"""Shared helpers for the workdesk tools: colour and active project lookup."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def colour(text: str, code: str, stream=None) -> str:
    stream = stream or sys.stdout
    return f"\033[{code}m{text}\033[0m" if stream.isatty() and not os.environ.get("NO_COLOR") else text


def plural(n: int, word: str) -> str:
    """'1 file', '3 files'."""
    return f"{n} {word}" + ("" if n == 1 else "s")


def projects_dir() -> Path:
    return Path(os.environ.get("PROJECTS_DIR") or Path.home() / "projects")


def active_name() -> str:
    """Name of the active project: the PROJECT variable, otherwise the entry in ~/projects/.active."""
    name = os.environ.get("PROJECT", "").strip()
    if name:
        return name
    try:
        return (projects_dir() / ".active").read_text().strip()
    except OSError:
        return ""


def project_dir(name: str = "") -> Path:
    """Folder of the given or the active project; SystemExit with a message if there is none."""
    name = name or active_name()
    if not name:
        raise SystemExit("No active project. Create one with `project new NAME` "
                         "or pick one with `project use NAME`.")
    folder = projects_dir() / name
    if not folder.is_dir():
        raise SystemExit(f"Project '{name}' does not exist in {projects_dir()}. See `project list`.")
    return folder
