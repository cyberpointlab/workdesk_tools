"""Command line. With no subcommand it opens the TUI."""
from __future__ import annotations

import argparse
import sys

from . import __version__
from .actions import command_text, install_plan, remove_plan, run, upgrade_all_plan, upgrade_plan
from .catalog import CatalogError, categories, load
from .detect import SYSTEM_GROUPS, SYSTEM_LABELS, catalog_rows, filter_rows, inventory
from .model import Row, Snapshot
from .system import take_snapshot

_COLOUR = sys.stdout.isatty()


def _c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOUR else text


def _state() -> tuple[list[Row], Snapshot]:
    tools = load()
    s = take_snapshot(tools)
    return catalog_rows(tools, s), s


def _print_rows(rows: list[Row], width: int = 0) -> None:
    if not rows:
        print("(no items)")
        return
    width = width or min(max(len(r.name) for r in rows), 28)
    for r in rows:
        mark = _c("●", "32") if r.installed else _c("○", "90")
        source = (r.source or (r.tool.method if r.tool else "")).ljust(9)
        version = _c(f"↑ {r.newer}"[:18].ljust(18), "33") if r.newer else _c((r.version or "-")[:18].ljust(18), "90")
        print(f"{mark} {r.name.ljust(width)}  {_c(source, '36')} {version} {r.description}")


def _find(rows: list[Row], name: str) -> Row | None:
    exact = [r for r in rows if r.name == name]
    if exact:
        return exact[0]
    similar = [r for r in rows if r.name.lower() == name.lower()
               or (r.tool and name in r.tool.commands) or r.package == name]
    if len(similar) == 1:
        return similar[0]
    print(f"repository: '{name}' is not in the catalog" + (
        " (several matches: " + ", ".join(r.name for r in similar) + ")" if similar else
        "; try `repository ls " + name + "`"), file=sys.stderr)
    return None


def _confirm(question: str, yes: bool) -> bool | None:
    """True = run it, False = the user declined, None = there is nobody to ask."""
    if yes:
        return True
    if not sys.stdin.isatty():
        print("repository: no terminal to confirm on; pass -y", file=sys.stderr)
        return None
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def _show_plan(plan) -> None:
    print(_c(plan.title, "1"))
    for w in plan.warnings:
        print(_c(f"  ! {w}", "33"))
    for argv in plan.commands:
        print(f"  $ {command_text(argv)}")


def cmd_ls(a) -> int:
    rows, _ = _state()
    if a.category:
        c = a.category.lower()
        rows = [r for r in rows if c in r.category.lower()]
    state = "installed" if a.installed else "missing" if a.missing else \
        "recommended" if a.recommended else "upgradable" if a.upgradable else "all"
    rows = filter_rows(rows, a.text or "", state)
    width = min(max((len(r.name) for r in rows), default=0), 28)
    current = None
    for r in rows:
        if r.category != current:
            current = r.category
            print(_c(f"\n{current}", "1;32"))
        _print_rows([r], width)
    have = sum(r.installed for r in rows)
    print(f"\n{len(rows)} tools · installed {have} · missing {len(rows) - have}")
    return 0


def cmd_categories(_a) -> int:
    rows, _ = _state()
    for c in categories([r.tool for r in rows if r.tool]):
        group = [r for r in rows if r.category == c]
        print(f"{sum(r.installed for r in group):>3}/{len(group):<3} {c}")
    return 0


def cmd_info(a) -> int:
    rows, s = _state()
    r = _find(rows, a.name)
    if not r:
        return 1
    t = r.tool
    print(_c(r.name, "1") + f"  ·  {r.category}")
    print(f"  {r.description}")
    print(f"  status:   {'installed' if r.installed else 'not installed'}")
    if r.installed:
        print(f"  source:   {r.source}" + (f" ({r.package})" if r.package else ""))
        if r.version:
            print(f"  version:  {r.version}" + (_c(f"   ↑ available {r.newer}", "33") if r.newer else ""))
        if r.path:
            print(f"  path:     {r.path}")
    if t:
        print(f"  method:   {t.method}" + (f" ({t.package})" if t.package else ""))
        if t.url:
            print(f"  docs:     {t.url}")
        if t.note:
            print(_c(f"  note:     {t.note}", "33"))
    plan = remove_plan(r, s) if r.installed else install_plan(t)
    if plan.blocker:
        print(f"  {plan.blocker}")
    for argv in plan.commands:
        print(f"  $ {command_text(argv)}")
    return 0


def _act(names: list[str], yes: bool, action: str) -> int:
    rows, s = _state()
    code = 0
    for name in names:
        r = _find(rows, name)
        if not r:
            code = 1
            continue
        if action == "install" and r.installed:
            print(f"{r.name}: already installed ({r.source})")
            continue
        plan = install_plan(r.tool) if action == "install" else \
            upgrade_plan(r, s) if action == "upgrade" else remove_plan(r, s)
        _show_plan(plan)
        if plan.blocker:
            print(_c(f"  {plan.blocker}", "31"))
            code = 1
            continue
        answer = _confirm("Run it?", yes)
        if not answer:
            print("  skipped")
            code = code or (1 if answer is None else 0)
            continue
        result = run(plan)
        print(_c("  done", "32") if result == 0 else _c(f"  failed (exit code {result})", "31"))
        code = code or result
    return code


def _run_plan(plan, yes: bool) -> int:
    _show_plan(plan)
    if plan.blocker:
        print(f"  {plan.blocker}")
        return 0
    answer = _confirm("Run it?", yes)
    if not answer:
        print("  skipped")
        return 1 if answer is None else 0
    result = run(plan)
    print(_c("  done", "32") if result == 0 else _c(f"  failed (exit code {result})", "31"))
    return result


def cmd_upgrade(a) -> int:
    if a.all:
        rows, s = _state()
        return _run_plan(upgrade_all_plan(rows, s), a.yes)
    if not a.names:
        print("repository: name a tool or pass --all", file=sys.stderr)
        return 2
    return _act(a.names, a.yes, "upgrade")


def cmd_export(a) -> int:
    rows, _ = _state()
    text = "# repository: installed catalog tools. On another machine: repository import FILE\n" + \
        "".join(f"{r.name}\n" for r in rows if r.installed)
    if a.output:
        with open(a.output, "w") as f:
            f.write(text)
        print(f"{sum(r.installed for r in rows)} tools written to {a.output}")
    else:
        sys.stdout.write(text)
    return 0


def cmd_import(a) -> int:
    try:
        with open(a.file) as f:
            names = [line.split("#")[0].strip() for line in f]
    except OSError as e:
        print(f"repository: {e}", file=sys.stderr)
        return 1
    names = [n for n in names if n]
    rows, _ = _state()
    known = {r.name: r for r in rows}
    unknown = [n for n in names if n not in known]
    missing = [n for n in names if n in known and not known[n].installed]
    print(f"{len(names)} tools in the list: installed {len(names) - len(missing) - len(unknown)}, "
          f"missing {len(missing)}" + (f", unknown {len(unknown)} ({', '.join(unknown)})" if unknown else ""))
    code = _act(missing, a.yes, "install") if missing else 0
    return code or (1 if unknown else 0)


def cmd_system(a) -> int:
    _, s = _state()
    groups = [a.group] if a.group else list(SYSTEM_GROUPS)
    for g in groups:
        rows = filter_rows(inventory(s, g), a.text or "")
        print(_c(f"\n{SYSTEM_LABELS[g]} · {len(rows)}", "1;32"))
        _print_rows(rows)
    return 0


def cmd_ui(_a) -> int:
    from .tui import Repository
    Repository().run()
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="repository",
        description="Browser for the tools on this machine: what is installed, what is missing, "
                    "installing and removing. With no subcommand it opens the interface.")
    p.add_argument("--version", action="version", version=f"repository {__version__}")
    sp = p.add_subparsers(dest="command")

    sp.add_parser("ui", help="terminal interface (default)").set_defaults(f=cmd_ui)

    ls = sp.add_parser("ls", help="list the catalog tools")
    ls.add_argument("text", nargs="?", help="search in name, description and category")
    ls.add_argument("-c", "--category", help="a single category (part of its name)")
    g = ls.add_mutually_exclusive_group()
    g.add_argument("-i", "--installed", action="store_true")
    g.add_argument("-m", "--missing", action="store_true")
    g.add_argument("-r", "--recommended", action="store_true", help="the recommended additions")
    g.add_argument("-u", "--upgradable", action="store_true", help="tools with a newer version available")
    ls.set_defaults(f=cmd_ls)

    sp.add_parser("categories", help="categories with installed counts").set_defaults(f=cmd_categories)

    info = sp.add_parser("info", help="details of a tool and the command that would be run")
    info.add_argument("name")
    info.set_defaults(f=cmd_info)

    up = sp.add_parser("upgrade", help="upgrade a tool, or everything at once (--all)")
    up.add_argument("names", nargs="*", metavar="name")
    up.add_argument("--all", action="store_true", help="apt tools from the catalog, pipx and uv at once")
    up.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    up.set_defaults(f=cmd_upgrade)

    ex = sp.add_parser("export", help="list the installed catalog tools (for another machine)")
    ex.add_argument("-o", "--output", help="file (default: stdout)")
    ex.set_defaults(f=cmd_export)
    im = sp.add_parser("import", help="install the tools from a list that are missing here")
    im.add_argument("file")
    im.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    im.set_defaults(f=cmd_import)

    for action, text in (("install", "install a tool from the catalog"),
                         ("remove", "remove a tool")):
        r = sp.add_parser(action, help=text)
        r.add_argument("names", nargs="+", metavar="name")
        r.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
        r.set_defaults(f=lambda a, action=action: _act(a.names, a.yes, action))

    sy = sp.add_parser("system", help="everything installed on the machine, by source")
    sy.add_argument("group", nargs="?", choices=SYSTEM_GROUPS)
    sy.add_argument("-t", "--text", help="filter")
    sy.set_defaults(f=cmd_system)
    return p


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        return (a.f if a.command else cmd_ui)(a)
    except CatalogError as e:
        print(f"repository: catalog error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
