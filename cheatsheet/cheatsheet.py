#!/usr/bin/env python3
"""cheatsheet: your commands in one place, with search and insertion into the command line."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
from workdesk import colour, plural  # noqa: E402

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
'''


@dataclass
class Entry:
    number: int        # ordinal in the file, from 1
    category: str
    command: str
    description: str
    line: int          # index of the line in the file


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


def load() -> list[Entry]:
    f = file_path()
    return parse(f.read_text()) if f.exists() else []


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
    subcommands = ("list", "add", "remove", "edit", "pick", "zsh", "path")
    if not argv or (argv[0] not in subcommands and not argv[0].startswith("-")):
        argv = ["list", *argv]              # `cheatsheet disk` = search
    p = argparse.ArgumentParser(prog="cheatsheet", description="Your commands in one place. "
                                "`cheatsheet word…` searches; Ctrl-x s in zsh inserts the chosen command.")
    sp = p.add_subparsers(dest="action")
    for name, text in (("list", "print or search"), ("pick", "pick one and print only that")):
        x = sp.add_parser(name, help=text)
        x.add_argument("words", nargs="*")
        x.add_argument("-c", "--category", default="")
    x = sp.add_parser("add", help="add a command")
    x.add_argument("text", help="the command, in quotes")
    x.add_argument("-d", "--description", default="")
    x.add_argument("-c", "--category", default=DEFAULT_CATEGORY)
    x = sp.add_parser("remove", help="remove by its number in the list")
    x.add_argument("number", type=int)
    sp.add_parser("edit", help="open the file in the editor")
    sp.add_parser("zsh", help="print the zsh snippet (Ctrl-x s key)")
    sp.add_parser("path", help="where the commands file is")
    a = p.parse_args(argv)

    if a.action == "list":
        entries = search(load(), a.words, a.category)
        if not entries:
            print("No matching commands." if load() else
                  "The cheatsheet is empty. Add the first one: "
                  "cheatsheet add \"command\" -d description -c category")
            return 1
        print_entries(entries)
        print(f"\n{plural(len(entries), 'command')} · {file_path()}")
    elif a.action == "pick":
        choice = pick(search(load(), a.words, a.category))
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
