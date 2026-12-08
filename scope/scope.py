#!/usr/bin/env python3
"""scope: testing scope guard. Checks the target before running a command and keeps a log."""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import json
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
from workdesk import colour, project_dir  # noqa: E402

_DOMAIN = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,23}$")
# extensions that mark an argument as a file rather than a domain
_FILE_EXTS = {"txt", "json", "jsonl", "xml", "html", "htm", "csv", "log", "md", "yaml", "yml", "out",
              "nmap", "gnmap", "pdf", "png", "jpg", "conf", "cfg", "ini", "py", "sh", "db", "pcap",
              "zip", "gz", "lst", "toml"}


@dataclass
class Scope:
    networks: list = field(default_factory=list)            # ip_network
    domains: list[str] = field(default_factory=list)        # "example.com" or "*.example.com"
    excluded_networks: list = field(default_factory=list)
    excluded_domains: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.networks or self.domains)


def _network(text: str):
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None


def normalize(entry: str) -> str:
    """Validate and tidy one scope entry; ValueError if it is not a domain, an IP or a range."""
    s = entry.strip().lower().rstrip(".")
    if _network(s) is not None:
        return str(_network(s)) if "/" in s else s
    if _DOMAIN.match(s):
        return s
    raise ValueError(f"'{entry}' is not a domain, *.domain, IP address or range (CIDR)")


def parse(text: str) -> Scope:
    sc = Scope()
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        excluded = line.startswith("!")
        s = normalize(line.lstrip("! "))
        net = _network(s)
        if net is not None:
            (sc.excluded_networks if excluded else sc.networks).append(net)
        else:
            (sc.excluded_domains if excluded else sc.domains).append(s)
    return sc


def host_of(target: str) -> str:
    """Extract the host (or range) from a URL, host:port or bare address."""
    t = target.strip()
    if "://" in t:
        return (urlsplit(t).hostname or "").lower()
    if _network(t) is not None:
        return t
    if t.startswith("["):                      # [IPv6]:port
        return t[1:].split("]")[0]
    return t.split("/")[0].rsplit(":", 1)[0].lower().rstrip(".") if t.count(":") <= 1 else t


def _matches_domain(host: str, rule: str) -> bool:
    if rule.startswith("*."):
        return host.endswith(rule[1:]) or host == rule[2:]
    return host == rule


def check(target: str, sc: Scope) -> tuple[bool, str]:
    """(is it in scope, reason)."""
    host = host_of(target)
    if not host:
        return False, "cannot read the target"
    net = _network(host)
    if net is not None:
        for x in sc.excluded_networks:
            if net.version == x.version and net.overlaps(x):
                return False, f"excluded ({x})"
        for x in sc.networks:
            if net.version == x.version and net.subnet_of(x):
                return True, f"within {x}"
        return False, "not in scope"
    for x in sc.excluded_domains:
        if _matches_domain(host, x):
            return False, f"excluded ({x})"
    for x in sc.domains:
        if _matches_domain(host, x):
            return True, f"rule {x}"
    return False, "not in scope"


def targets_from_command(argv: list[str]) -> list[str]:
    """Arguments that look like a target: URL, IP, range or domain. Files are skipped."""
    found = []
    for a in argv[1:]:
        if a.startswith("-") and "=" in a:
            a = a.split("=", 1)[1]
        if not a or a.startswith("-"):
            continue
        for part in a.split(","):
            if "://" in part:
                found.append(part)
                continue
            host = host_of(part)
            if _network(host) is not None and ("." in host or ":" in host):
                found.append(part)
            elif "/" not in part and _DOMAIN.match(host) and host.rsplit(".", 1)[1] not in _FILE_EXTS \
                    and not Path(part).exists():
                found.append(part)
    return found


def _files(project: str) -> tuple[Path, Path]:
    d = project_dir(project)
    return d / "scope.txt", d / "log.jsonl"


def load(path: Path) -> Scope:
    try:
        return parse(path.read_text() if path.exists() else "")
    except ValueError as e:
        raise SystemExit(f"{path}: {e}")


def record(log: Path, **entry) -> None:
    entry = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"), **entry}
    with log.open("a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def cmd_run(a) -> int:
    path, log = _files(a.project)
    sc = load(path)
    command = a.command_argv[1:] if a.command_argv[:1] == ["--"] else a.command_argv
    if not command:
        raise SystemExit("Usage: scope run [-t target] -- command arguments…")
    targets = a.target or targets_from_command(command)
    text = shlex.join(command)
    if not targets:
        print(colour("REFUSED", "1;31") + ": no target found in the command. Give one with `-t target` "
              "(e.g. when the targets are in a file).", file=sys.stderr)
        record(log, command=text, targets=[], outcome="refused", reason="target not recognised")
        return 2
    bad = [(t, r) for t in targets for ok, r in [check(t, sc)] if not ok]
    if bad:
        print(colour("REFUSED", "1;31") + ": target out of scope, the command was not run.", file=sys.stderr)
        for t, r in bad:
            print(f"  ✗ {t}  ({r})", file=sys.stderr)
        record(log, command=text, targets=targets, outcome="refused",
               reason="; ".join(f"{t}: {r}" for t, r in bad))
        return 2
    print(colour("IN SCOPE", "1;32") + ": " + ", ".join(targets), file=sys.stderr)
    start = time.monotonic()
    try:
        code = subprocess.run(command).returncode
    except FileNotFoundError:
        print(f"scope: command '{command[0]}' not found", file=sys.stderr)
        code = 127
    except KeyboardInterrupt:
        code = 130
    record(log, command=text, targets=targets, outcome="ran", exit_code=code,
           duration_s=round(time.monotonic() - start, 1))
    return code


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="scope", description="Testing scope guard for the active project.")
    p.add_argument("-p", "--project", default="", help="project (default: the active one)")
    sp = p.add_subparsers(dest="command")
    for name, text in (("add", "add allowed targets"), ("exclude", "add exclusions")):
        x = sp.add_parser(name, help=text)
        x.add_argument("entries", nargs="+")
    sp.add_parser("list", help="print the scope")
    x = sp.add_parser("check", help="is the target in scope (exit code 0 = yes)")
    x.add_argument("targets", nargs="+")
    x = sp.add_parser("run", help="run a command only if its targets are in scope")
    x.add_argument("-t", "--target", action="append", help="explicit target (can be repeated)")
    x.add_argument("command_argv", nargs=argparse.REMAINDER)
    x = sp.add_parser("log", help="what was run, when and against whom")
    x.add_argument("-n", type=int, default=20, help="how many of the latest records (0 = all)")
    a = p.parse_args(argv)

    if a.command == "run":
        return cmd_run(a)
    path, log = _files(a.project)
    if a.command in ("add", "exclude"):
        try:
            new = [normalize(s) for s in a.entries]
        except ValueError as e:
            raise SystemExit(f"scope: {e}")
        load(path)
        existing = {r.split("#")[0].strip().lower() for r in (path.read_text().splitlines() if path.exists() else [])}
        with path.open("a") as f:
            for s in new:
                line = ("!" if a.command == "exclude" else "") + s
                if line in existing:
                    print(f"  already exists: {line}")
                    continue
                f.write(line + "\n")
                print(f"  {'excluded' if a.command == 'exclude' else 'added'}: {s}")
    elif a.command in (None, "list"):
        sc = load(path)
        print(colour(f"Scope of project {path.parent.name}", "1") + f"  ({path})")
        if sc.empty:
            print("  (empty: nothing is allowed; add with `scope add target`)")
        for x in [*sc.domains, *map(str, sc.networks)]:
            print(colour("  ✓ ", "32") + x)
        for x in [*sc.excluded_domains, *map(str, sc.excluded_networks)]:
            print(colour("  ✗ ", "31") + x + "  (excluded)")
    elif a.command == "check":
        sc = load(path)
        all_ok = True
        for t in a.targets:
            ok, reason = check(t, sc)
            all_ok &= ok
            print((colour("✓ in scope ", "32") if ok else colour("✗ OUT      ", "1;31")) + f" {t}  ({reason})")
        return 0 if all_ok else 1
    elif a.command == "log":
        lines = log.read_text().splitlines() if log.exists() else []
        if not lines:
            print("The log is empty.")
        for line in lines[-a.n:] if a.n else lines:
            z = json.loads(line)
            outcome = colour("refused  ", "31") if z["outcome"] == "refused" \
                else colour(f"exit {z.get('exit_code', '?'):<4}", "32")
            print(f"{z['time'][:19].replace('T', ' ')}  {outcome} {z['command']}"
                  + (f"   [{z['reason']}]" if z.get("reason") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
