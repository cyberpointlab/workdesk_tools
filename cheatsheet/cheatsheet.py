#!/usr/bin/env python3
"""cheatsheet: your commands in one place, with search and insertion into the command line."""
from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
from workdesk import active_name, colour, plural, projects_dir  # noqa: E402

SEPARATOR = "  ## "
DEFAULT_CATEGORY = "Misc"
ZSH = r'''# cheatsheet: Ctrl-x then s opens the picker; the chosen command lands on the line (it is not run)
_cheatsheet_pick() {
  local choice
  choice=$(cheatsheet pick ${=BUFFER} </dev/tty)
  [[ -n $choice ]] && { BUFFER=$choice; CURSOR=${#BUFFER}; }
  zle reset-prompt
}
zle -N _cheatsheet_pick
bindkey '^Xs' _cheatsheet_pick

# workdesk: a command sent "to prompt" from the dashboard lands on the next command line (it is not run)
workdesk() {
  local f
  f=$(mktemp) || return
  WORKDESK_PROMPT_FILE=$f command workdesk "$@"
  [[ -s $f ]] && print -z -- "$(<$f)"
  rm -f -- "$f"
}
'''


@dataclass
class Entry:
    number: int        # ordinal in the file, from 1
    category: str
    command: str
    description: str
    line: int          # index of the line in the file; TOOL or RECIPE for generated entries


TOOL = -1              # an installed tool from the repository catalog
RECIPE = -2            # a ready command for an installed tool, from recipes.toml


TOOLS_PREFIX = "Tools · "
# folders searched for tools besides PATH, the same ones `repository` looks in
TOOL_DIRS = ("~/.local/bin", "~/go/bin", "/usr/local/bin", "/usr/local/sbin", "/usr/sbin", "/sbin", "/snap/bin")


def file_path() -> Path:
    return Path(os.environ.get("CHEATSHEET") or Path(__file__).resolve().parent / "commands.txt")


def parse(text: str) -> list[Entry]:
    """Format: [Category] on its own line; 'command  ## description'; a line starting with # is a comment."""
    entries, category = [], DEFAULT_CATEGORY
    for i, raw in enumerate(text.splitlines()):
        r = raw.strip()
        if not r or r.startswith("#"):
            continue
        if r.startswith("[") and r.endswith("]"):
            category = r[1:-1].strip() or DEFAULT_CATEGORY
            continue
        # the description follows the last " ## ", so hashes inside the command itself are fine
        command, description = r.rsplit(" ## ", 1) if " ## " in r else (r, "")
        entries.append(Entry(len(entries) + 1, category, command.strip(), description.strip(), i))
    return entries


def catalog_path() -> Path | None:
    """The `repository` tool catalog. CHEATSHEET_CATALOG overrides it; an empty value turns it off."""
    override = os.environ.get("CHEATSHEET_CATALOG")
    if override is not None:
        return Path(override) if override else None
    return Path(__file__).resolve().parent.parent / "repository" / "src" / "repository" / "catalog.toml"


def find_tool(name: str) -> str | None:
    path = os.pathsep.join([os.environ.get("PATH", ""), *(os.path.expanduser(d) for d in TOOL_DIRS)])
    return shutil.which(name, path=path)


def recipes_path() -> Path | None:
    """The ready commands per tool. CHEATSHEET_RECIPES overrides it; an empty value turns it off."""
    override = os.environ.get("CHEATSHEET_RECIPES")
    if override is not None:
        return Path(override) if override else None
    return Path(__file__).resolve().parent / "recipes.toml"


def recipes() -> dict[str, list[tuple[str, str]]]:
    """tool name -> [(command, description)], with {target} still in place."""
    import tomllib
    path = recipes_path()
    try:
        data = tomllib.loads(path.read_text()) if path else {}
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    return {tool: [(str(c), str(d)) for c, d in commands.items()]
            for tool, commands in data.items() if isinstance(commands, dict)}


def target_value() -> str:
    """The active project's target, or a placeholder when there is none."""
    import tomllib
    name = active_name()
    try:
        target = tomllib.loads((projects_dir() / name / "project.toml").read_text()).get("target", "") if name else ""
    except (OSError, tomllib.TOMLDecodeError):
        target = ""
    return target or "<target>"


def catalog_tools() -> list[tuple[str, str, str | None, str]]:
    """(category, name, installed command or None, description) for every tool in the repository catalog."""
    import tomllib
    path = catalog_path()
    try:
        catalog = tomllib.loads(path.read_text()) if path else {}
    except (OSError, tomllib.TOMLDecodeError):
        return []
    found = []
    for category, tools in catalog.items():
        if not isinstance(tools, dict):
            continue
        for name, tool in tools.items():
            if not isinstance(tool, dict):
                continue
            # bin lists the commands of the tool; full paths (folders, data sets) are not commands
            names = [b for b in (tool.get("bin") or [name]) if not b.startswith("/")]
            found.append((category, name, next((n for n in names if find_tool(n)), None),
                          str(tool.get("description", ""))))
    return found


def tool_entries(start: int = 1) -> list[Entry]:
    """For every installed tool of the repository catalog: the tool itself, then its ready commands.

    Nothing is stored: the list follows the catalog, recipes.toml and what is installed right now.
    """
    ready, target = recipes(), None
    entries = []
    for category, name, command, description in catalog_tools():
        if not command:
            continue
        entries.append(Entry(start + len(entries), TOOLS_PREFIX + category, command, description, TOOL))
        for recipe, what in ready.get(name, []):
            target = target_value() if target is None else target
            entries.append(Entry(start + len(entries), TOOLS_PREFIX + category,
                                 recipe.replace("{target}", target), what, RECIPE))
    return entries


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\r")
HELP_TIMEOUT = 6
HELP_LINES = 400


def _run_help(argv: list[str], timeout: float) -> str:
    """Output of one help invocation; empty on failure. Never waits for input and never opens a window."""
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    env.update(NO_COLOR="1", TERM="dumb", COLUMNS="100")
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", env=env, start_new_session=True)
    except OSError:
        return ""
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        out, _ = proc.communicate()
    return _ANSI.sub("", out or "").strip()


def tool_help(command: str, timeout: float = HELP_TIMEOUT) -> str:
    """The tool's own help text, asked from the tool itself (`--help`, then `-h`)."""
    path = find_tool(command)
    if not path:
        return ""
    best = ""
    for flag in ("--help", "-h"):
        out = _run_help([path, flag], timeout)
        if len(out.splitlines()) >= 5:
            best = out
            break
        best = max(best, out, key=len)
    lines = best.splitlines()
    if len(lines) > HELP_LINES:
        lines = lines[:HELP_LINES] + [f"… ({len(lines) - HELP_LINES} more lines; run `{command} --help`)"]
    return "\n".join(lines)


OPTION_LIMIT = 30


def options(help_text: str) -> list[tuple[str, str]]:
    """The option lines of a help text as (flags, short description), trimmed for display."""
    return [(flags if len(flags) <= 28 else flags[:27] + "…", text if len(text) <= 64 else text[:63] + "…")
            for flags, text in _option_lines(help_text)]


@dataclass
class Option:
    """One option of a tool, ready to be put on a command line."""
    flag: str              # the form to write, the long one when there is a choice: "--port"
    takes_value: bool
    placeholder: str       # what the help calls the value: "N", "FILE", "{info,warn,fail}"
    joiner: str            # between flag and value: " " or "="
    flags: str             # as the help shows it: "-p, --port N"
    description: str


def option_specs(help_text: str) -> list[Option]:
    """The tool's options in a form the command builder can use."""
    specs = []
    for flags, text in _option_lines(help_text):
        forms = []                                        # (flag, joiner, placeholder) per spelling
        for part in re.split(r"(?:,\s*|\s*\|\s*)(?=-)", flags):   # only before the next spelling of the flag
            m = re.match(r"(-{1,2}[A-Za-z0-9?][\w?.-]*)(?:(=|\s+|\[=)(.+))?$", part.strip())
            if m:
                forms.append((m.group(1), "=" if (m.group(2) or "").strip() in ("=", "[=") else " ",
                              (m.group(3) or "").strip()))
        if not forms:
            continue
        flag, joiner, _ = next((f for f in forms if f[0].startswith("--")), forms[0])
        placeholder = next((p for _, _, p in forms if p), "")
        if any(j == "=" and p for _, j, p in forms):
            joiner = "=" if flag.startswith("--") else " "
        specs.append(Option(flag, bool(placeholder), placeholder, joiner, flags, text))
    return specs


def build_command(tool: str, chosen: list[tuple[Option, str]], arguments: str = "") -> str:
    """The command line for a tool: the chosen options with their values, then free arguments.

    Values are quoted when they need it; arguments are taken as typed, so quote those yourself.
    """
    parts = [tool]
    for option, value in chosen:
        if option.takes_value and value != "":
            quoted = shlex.quote(value)
            parts.append(f"{option.flag}={quoted}" if option.joiner == "=" else f"{option.flag} {quoted}")
        else:
            parts.append(option.flag)
    if arguments.strip():
        parts.append(arguments.strip())
    return " ".join(parts)


def build_interactively(name: str, stdin=None, out=None) -> int:
    """`cheatsheet build TOOL`: pick options by number, fill in values, optionally save the result."""
    out = out or sys.stdout
    stdin = stdin or sys.stdin
    if not find_tool(name):
        print(f"cheatsheet: '{name}' is not an installed tool", file=sys.stderr)
        return 1
    specs = option_specs(tool_help(name))

    def ask(question: str) -> str:
        print(question, end="", file=out, flush=True)
        return stdin.readline().strip()

    width = min(max((len(o.flags) for o in specs), default=0), 34)
    for i, o in enumerate(specs, 1):
        print(f"{colour(f'{i:>3}', '90', out)}  {o.flags[:34].ljust(width)}  {colour(o.description[:70], '90', out)}", file=out)
    if not specs:
        print(colour("  no options found in the tool's help; you can still type arguments", "90", out), file=out)
    picked = []
    for token in ask("\noptions (numbers, separated by spaces): ").replace(",", " ").split():
        if token.isdigit() and 1 <= int(token) <= len(specs):
            option = specs[int(token) - 1]
            picked.append((option, ask(f"  {option.flag} {option.placeholder}: ") if option.takes_value else ""))
        else:
            print(f"  skipped '{token}': not a number from the list", file=out)
    command = build_command(name, picked, ask("arguments (target, files…): "))
    print(f"\n{colour(command, '1;32', out)}", file=out)
    description = ask("save it? description (empty = do not save): ")
    if description:
        tool = next((e for e in load() if e.line == TOOL and e.command == name), None)
        add(command, description, tool.category.removeprefix(TOOLS_PREFIX) if tool else DEFAULT_CATEGORY)
        print("Saved to your commands.", file=out)
    return 0


def _option_lines(help_text: str) -> list[tuple[str, str]]:
    """(flags, description) for every option line of a help text, untrimmed, without banners and prose."""
    lines = help_text.splitlines()
    found, seen = [], set()
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not re.match(r"-{1,2}[A-Za-z0-9?]", line):
            continue
        parts = re.split(r"\s{2,}|\t+|: ", line, maxsplit=1)
        flags, text = parts[0], parts[1] if len(parts) > 1 else ""
        indent = len(raw) - len(raw.lstrip())
        for following in lines[i + 1:i + 3]:              # the description may start or continue on the next lines
            rest = following.strip()
            if not rest or rest.startswith("-") or len(following) - len(following.lstrip()) <= indent:
                break
            text = f"{text} {rest}".strip()
        if flags in seen or (not text and len(flags.split()) > 3):   # the latter: a wrapped sentence, not an option
            continue
        seen.add(flags)
        text = re.split(r"(?<=[A-Za-z0-9)])\. ", text, maxsplit=1)[0].rstrip(".")
        found.append((flags, text))
    return found


def usage_line(help_text: str, command: str) -> str:
    """The one-line usage summary, if the help text has one."""
    lines = help_text.splitlines()
    for i, raw in enumerate(lines):
        if raw.strip().lower().startswith("usage:"):
            text = raw.strip()[6:].strip() or (lines[i + 1].strip() if i + 1 < len(lines) else "")
            text = " ".join(text.split())
            return text if len(text) <= 96 else text[:95] + "…"
    return ""


def ready_for(command: str, entries: list[Entry]) -> list[Entry]:
    """The ready commands (from recipes.toml) of one tool."""
    return [e for e in entries if e.line == RECIPE and calls(e.command) == command]


def own_for(command: str, entries: list[Entry]) -> list[Entry]:
    """Your own saved commands that call this tool."""
    return [e for e in entries if e.line >= 0 and command in re.split(r"[\s|;&()`$]+", e.command)]


def print_tool(name: str, full: bool = False) -> int:
    """One tool on one screen: what it is, your commands for it, its options."""
    entries = load()
    tool = next((e for e in entries if e.line == TOOL and e.command == name), None)
    if tool is None and not find_tool(name):
        print(f"cheatsheet: '{name}' is not an installed tool", file=sys.stderr)
        return 1
    print(colour(name, "1;32") + (colour(f"  {tool.category.removeprefix(TOOLS_PREFIX)}", "90") if tool else ""))
    if tool and tool.description:
        print(tool.description)
    text = tool_help(name)
    usage = usage_line(text, name)
    if usage:
        print(colour(f"usage: {usage}", "90"))
    ready = ready_for(name, entries)
    if ready:
        print(colour("\nREADY COMMANDS", "1"))
        for e in ready:
            print(f"  {e.command}" + (colour(f"   # {e.description}", "90") if e.description else ""))
    own = own_for(name, entries)
    print(colour("\nYOUR COMMANDS", "1"))
    for e in own:
        print(f"  {e.command}" + (colour(f"   # {e.description}", "90") if e.description else ""))
    if not own:
        print(colour(f'  none; add with: cheatsheet add "{name} …" -d "what it does"', "90"))
    if full:
        print(colour("\nHELP", "1"))
        print(text or colour("  the tool printed no help", "90"))
        return 0
    opts = options(text)
    print(colour("\nOPTIONS", "1"))
    width = min(max((len(f) for f, _ in opts[:OPTION_LIMIT]), default=0), 28)
    for flags, description in opts[:OPTION_LIMIT]:
        print(f"  {flags.ljust(width)}  {colour(description, '90')}".rstrip())
    if not opts:
        print(colour("  none found in the tool's help" if text else "  the tool printed no help", "90"))
    if len(opts) > OPTION_LIMIT or (text and not opts):
        more = f"{len(opts) - OPTION_LIMIT} more; " if len(opts) > OPTION_LIMIT else ""
        print(colour(f"  {more}full help: cheatsheet tool {name} --full", "90"))
    return 0


def calls(command: str) -> str:
    """The program a command line starts with, looking past sudo and `scope run --`."""
    words = command.split()
    while words and (words[0] in ("sudo", "--") or "=" in words[0]):
        words.pop(0)
    if words[:2] == ["scope", "run"]:
        return calls(" ".join(words[2:]))
    return words[0] if words else ""


def hidden_own() -> list[Entry]:
    """Your own commands for catalog tools that are not installed at the moment."""
    missing = {name for _, name, command, _ in catalog_tools() if not command}
    f = file_path()
    return [e for e in (parse(f.read_text()) if f.exists() else []) if calls(e.command) in missing]


def load(with_tools: bool = True) -> list[Entry]:
    """Your own commands, then the installed tools from the catalog with their ready commands.

    The list follows the repository: commands for a catalog tool that is not installed are left out
    until the tool is back. `with_tools=False` returns your own file exactly as it is.
    """
    f = file_path()
    own = parse(f.read_text()) if f.exists() else []
    if not with_tools:
        return own
    skip = {e.number for e in hidden_own()}
    return [e for e in own if e.number not in skip] + tool_entries(len(own) + 1)


def search(entries: list[Entry], words: list[str], category: str = "") -> list[Entry]:
    """Every word must appear in the command, the description or the category."""
    out = []
    for e in entries:
        haystack = f"{e.command} {e.description} {e.category}".lower()
        if all(w.lower() in haystack for w in words) and category.lower() in e.category.lower():
            out.append(e)
    return out


def add(command: str, description: str = "", category: str = DEFAULT_CATEGORY) -> None:
    command = " ".join(command.split("\n")).strip()
    if not command:
        raise SystemExit("Empty command.")
    f = file_path()
    lines = f.read_text().splitlines() if f.exists() else []
    new = command + (SEPARATOR + description.strip() if description.strip() else "")
    headers = [i for i, r in enumerate(lines)
               if r.strip().startswith("[") and r.strip().endswith("]")]
    at = next((i for i in headers if lines[i].strip()[1:-1].strip().lower() == category.lower()), None)
    if at is None:
        lines += ([""] if lines and lines[-1].strip() else []) + [f"[{category}]", new]
    else:
        end = next((i for i in headers if i > at), len(lines))
        while end > at + 1 and not lines[end - 1].strip():
            end -= 1
        lines.insert(end, new)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(lines) + "\n")


def remove(number: int) -> Entry:
    f = file_path()
    entries = load()
    e = next((x for x in entries if x.number == number), None)
    if e is None:
        raise SystemExit(f"No entry {number}.")
    if e.line < 0:
        raise SystemExit(f"'{e.command}' is generated: tools come from the repository catalog and ready "
                         "commands from recipes.toml. It cannot be removed here.")
    lines = f.read_text().splitlines()
    del lines[e.line]
    f.write_text("\n".join(lines) + "\n")
    return e


def print_entries(entries: list[Entry], stream=None) -> None:
    stream = stream or sys.stdout
    current = None
    for e in entries:
        if e.category != current:
            current = e.category
            print(colour(f"\n{current}", "1;32", stream), file=stream)
        print(f"{colour(f'{e.number:>4}', '90', stream)}  {e.command}"
              + (colour(f"   # {e.description}", "90", stream) if e.description else ""), file=stream)


def pick(entries: list[Entry], stdin=None) -> str:
    """Pick one command: fzf if present, otherwise type a number. UI goes to stderr, the choice to stdout."""
    if not entries:
        print("No matching commands.", file=sys.stderr)
        return ""
    if len(entries) == 1:
        return entries[0].command
    if shutil.which("fzf") and stdin is None:
        lines = "\n".join(f"{e.command}\t{e.category}: {e.description}" for e in entries)
        r = subprocess.run(["fzf", "--delimiter=\t", "--height=40%", "--reverse", "--prompt=cheatsheet> "],
                           input=lines, capture_output=True, text=True, stderr=None)
        return r.stdout.split("\t")[0].strip()
    print_entries(entries, sys.stderr)
    print("\nnumber (Enter = cancel): ", end="", file=sys.stderr, flush=True)
    answer = (stdin or sys.stdin).readline().strip()
    return next((e.command for e in entries if str(e.number) == answer), "")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    subcommands = ("list", "add", "remove", "edit", "pick", "tool", "build", "zsh", "path")
    if not argv or (argv[0] not in subcommands and argv[0] not in ("-h", "--help")):
        argv = ["list", *argv]              # `cheatsheet disk` = search
    p = argparse.ArgumentParser(prog="cheatsheet", description="Your commands in one place. "
                                "`cheatsheet word…` searches; Ctrl-x s in zsh inserts the chosen command.")
    sp = p.add_subparsers(dest="action")
    for name, text in (("list", "print or search"), ("pick", "pick one and print only that")):
        x = sp.add_parser(name, help=text)
        x.add_argument("words", nargs="*")
        x.add_argument("-c", "--category", default="")
        x.add_argument("--own", action="store_true", help="only your own commands, without the installed tools")
    x = sp.add_parser("add", help="add a command")
    x.add_argument("text", help="the command, in quotes")
    x.add_argument("-d", "--description", default="")
    x.add_argument("-c", "--category", default=DEFAULT_CATEGORY)
    x = sp.add_parser("remove", help="remove by its number in the list")
    x.add_argument("number", type=int)
    x = sp.add_parser("tool", help="one tool: what it is, your saved commands for it, and its options")
    x.add_argument("name")
    x.add_argument("--full", action="store_true", help="the tool's complete help text instead of the option list")
    x = sp.add_parser("build", help="put a command together from a tool's options, step by step")
    x.add_argument("name")
    sp.add_parser("edit", help="open the file in the editor")
    sp.add_parser("zsh", help="print the zsh snippet (Ctrl-x s key)")
    sp.add_parser("path", help="where the commands file is")
    a = p.parse_args(argv)

    if a.action == "list":
        entries = search(load(not a.own), a.words, a.category)
        if not entries:
            print("No matching commands." if load() else
                  "The cheatsheet is empty. Add the first one: "
                  "cheatsheet add \"command\" -d description -c category")
            return 1
        print_entries(entries)
        tools = sum(e.line == TOOL for e in entries)
        ready = sum(e.line == RECIPE for e in entries)
        print(f"\n{plural(len(entries) - tools - ready, 'command')} from {file_path()}"
              + (f" · {plural(tools, 'installed tool')} from the repository catalog" if tools else "")
              + (f" · {plural(ready, 'ready command')} for them" if ready else ""))
        hidden = [] if a.own else hidden_own()
        if hidden and not a.words:
            print(colour(f"{plural(len(hidden), 'command')} of yours left out because the tool is not installed: "
                         + ", ".join(sorted({calls(e.command) for e in hidden})) + " (--own shows them)", "90"))
    elif a.action == "pick":
        choice = pick(search(load(not a.own), a.words, a.category))
        if not choice:
            return 1
        print(choice)
    elif a.action == "add":
        add(a.text, a.description, a.category)
        print(f"Added to [{a.category}].")
    elif a.action == "remove":
        print(f"Removed: {remove(a.number).command}")
    elif a.action == "edit":
        return subprocess.run([os.environ.get("EDITOR") or "vim", str(file_path())]).returncode
    elif a.action == "zsh":
        sys.stdout.write(ZSH)
    elif a.action == "path":
        print(file_path())
    elif a.action == "tool":
        return print_tool(a.name, a.full)
    elif a.action == "build":
        return build_interactively(a.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
