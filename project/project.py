#!/usr/bin/env python3
"""project: a workspace per engagement (folders, active project)."""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
from workdesk import active_name, colour, plural, project_dir, projects_dir  # noqa: E402

SUBDIRS = ("recon", "scans", "evidence", "report")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _toml(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def read_meta(folder: Path) -> dict:
    import tomllib
    try:
        return tomllib.loads((folder / "project.toml").read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def create(name: str, target: str = "", description: str = "", today: str = "") -> Path:
    if not _NAME.match(name):
        raise SystemExit("Project name: letters, digits, dot, hyphen and underscore (no spaces).")
    folder = projects_dir() / name
    if folder.exists():
        raise SystemExit(f"{folder} already exists.")
    for sub in SUBDIRS:
        (folder / sub).mkdir(parents=True)
    today = today or dt.date.today().isoformat()
    (folder / "project.toml").write_text(
        f"name = {_toml(name)}\ntarget = {_toml(target)}\ndescription = {_toml(description)}\n"
        f"opened = {_toml(today)}\n")
    (folder / "scope.txt").write_text(
        "# Allowed targets, one per line: domain, *.domain, IP or range (CIDR).\n"
        "# A line starting with ! is an exclusion. Edit here or use `scope add`.\n"
        + (target + "\n" if target else ""))
    (folder / "notes.md").write_text(
        f"# {name}\n\nOpened {today}." + (f" Target: {target}" if target else "") + "\n")
    return folder


def activate(name: str) -> Path:
    folder = project_dir(name)
    (projects_dir() / ".active").write_text(name + "\n")
    return folder


def projects() -> list[tuple[str, dict]]:
    base = projects_dir()
    if not base.is_dir():
        return []
    return [(d.name, read_meta(d)) for d in sorted(base.iterdir())
            if d.is_dir() and not d.name.startswith(".")]



def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="project", description="A workspace per engagement.")
    sp = p.add_subparsers(dest="command")
    n = sp.add_parser("new", help="create a project and make it active")
    n.add_argument("name")
    n.add_argument("-t", "--target", default="", help="main target (domain or IP); also written to the scope")
    n.add_argument("-d", "--description", default="")
    sp.add_parser("list", help="all projects")
    for name, text in (("use", "pick the active project"), ("path", "print the project folder"),
                       ("info", "project details")):
        x = sp.add_parser(name, help=text)
        x.add_argument("name", nargs="?", default="")
    a = p.parse_args(argv)

    if a.command == "new":
        folder = create(a.name, a.target, a.description)
        activate(a.name)
        print(f"Created project {colour(a.name, '1;32')} in {folder}")
        print("  subfolders: " + ", ".join(SUBDIRS))
        print("  next: `scope add …`; go to the folder with `cd \"$(project path)\"`")
    elif a.command in (None, "list"):
        active = active_name()
        everything = projects()
        if not everything:
            print("No projects. Create the first one with `project new NAME -t target`.")
        for name, meta in everything:
            mark = colour("▶", "32") if name == active else " "
            print(f"{mark} {name:<24} {meta.get('target', ''):<28} {meta.get('opened', '')}")
    elif a.command == "use":
        if not a.name:
            raise SystemExit("Give a project name; see `project list`.")
        print(f"Active project: {activate(a.name).name}")
    elif a.command == "path":
        print(project_dir(a.name))
    elif a.command == "info":
        folder = project_dir(a.name)
        meta = read_meta(folder)
        print(colour(folder.name, "1") + (f"  ·  {meta['description']}" if meta.get("description") else ""))
        print(f"  folder:  {folder}\n  target:  {meta.get('target') or '-'}\n  opened:  {meta.get('opened') or '-'}")
        for sub in SUBDIRS:
            d = folder / sub
            count = sum(1 for f in d.rglob('*') if f.is_file()) if d.is_dir() else 0
            print(f"  {sub + '/':<11} {plural(count, 'file')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
