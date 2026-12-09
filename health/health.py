#!/usr/bin/env python3
"""health: machine health overview on one screen. Read-only, changes nothing."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
from workdesk import colour, plural  # noqa: E402

OK, INFO, WARN, PROBLEM = "ok", "info", "warning", "problem"
_MARK = {OK: ("✓", "32"), INFO: ("·", "90"), WARN: ("!", "1;33"), PROBLEM: ("✗", "1;31")}
ATTACKMON = Path(__file__).resolve().parent.parent.parent / "attack_monitor" / "attackmon"


def run(argv: list[str], timeout: int = 15) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _read(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError:
        return ""


def _duration(s: float) -> str:
    d, s = divmod(int(s), 86400)
    h, s = divmod(s, 3600)
    return (f"{d} d " if d else "") + f"{h} h {s // 60} min"


def _version(v: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"[.\-]", v)]


# ---------- checks: each returns a list of (level, text) ----------

def system(os_release: str, kernel: str, installed: list[str], reboot_required: bool,
           uptime_s: float, load: tuple, cores: int) -> list:
    name = re.search(r'^PRETTY_NAME="?([^"\n]+)', os_release, re.M)
    r = [(INFO, f"{name.group(1) if name else 'Linux'} · kernel {kernel} · up {_duration(uptime_s)}")]
    newer = [k for k in installed if _version(k) > _version(kernel)]
    if newer:
        r.append((WARN, f"a newer kernel {max(newer, key=_version)} is installed; needs `sudo reboot`"))
    elif reboot_required:
        r.append((WARN, "the system requires a reboot (`sudo reboot`)"))
    else:
        r.append((OK, "no reboot needed"))
    l1 = load[0]
    r.append((WARN if l1 > cores else OK,
              f"load {l1:.2f} / {load[1]:.2f} / {load[2]:.2f} on {plural(cores, 'core')}"))
    return r


def memory(meminfo: str) -> list:
    v = {m.group(1): int(m.group(2)) for m in re.finditer(r"^(\w+):\s+(\d+)", meminfo, re.M)}
    if not v.get("MemTotal"):
        return []
    used = 100 - v.get("MemAvailable", 0) * 100 // v["MemTotal"]
    r = [(PROBLEM if used >= 95 else WARN if used >= 85 else OK,
          f"memory {used} % of {v['MemTotal'] / 1048576:.1f} GB")]
    if v.get("SwapTotal"):
        swap = 100 - v.get("SwapFree", 0) * 100 // v["SwapTotal"]
        r.append((WARN if swap >= 50 else OK, f"swap {swap} % of {v['SwapTotal'] / 1048576:.1f} GB"))
    return r


def disk(df: str) -> list:
    """`df -P -x tmpfs -x devtmpfs -x squashfs -x overlay -x efivarfs`"""
    r = []
    for line in df.splitlines()[1:]:
        d = line.split()
        if len(d) < 6 or not d[4].rstrip("%").isdigit():
            continue
        p = int(d[4].rstrip("%"))
        r.append((PROBLEM if p >= 95 else WARN if p >= 85 else OK,
                  f"{d[5]:<14} {p:>3} %  free {int(d[3]) / 1048576:.1f} GB"))
    return r


def ports(ss: str) -> list:
    """`ss -tulnH`: separate what listens externally from what is local."""
    external, local = set(), set()
    for line in ss.splitlines():
        d = line.split()
        if len(d) < 5:
            continue
        address, _, port = d[4].rpartition(":")
        is_local = address.startswith(("127.", "[::1]")) or "%lo" in address
        (local if is_local else external).add((int(port) if port.isdigit() else 0, d[0], address))
    r = [(INFO, f"listening externally: {p}/{proto}  ({addr})") for p, proto, addr in sorted(external)]
    if not external:
        r.append((OK, "nothing is listening externally"))
    if local:
        r.append((INFO, "local only: " + ", ".join(sorted({f"{p}/{proto}" for p, proto, _ in local},
                                                           key=lambda x: int(x.split("/")[0])))))
    return r


def services(failed: str) -> list:
    names = [line.split()[0] for line in failed.splitlines() if line.split()]
    return [(PROBLEM, f"failed service: {n}") for n in names] or [(OK, "no failed services")]


def upgrades(apt: str) -> list:
    """`apt list --upgradable`"""
    packages = [line.split("/")[0] for line in apt.splitlines() if "[upgradable" in line]
    if not packages:
        return [(OK, "packages are up to date (as of the last `apt update`)")]
    sec = sum("-security" in line for line in apt.splitlines() if "[upgradable" in line)
    return [(WARN, f"{plural(len(packages), 'package')} waiting for upgrade"
             + (f", {sec} of them security" if sec else "")
             + ": " + ", ".join(packages[:6]) + (" …" if len(packages) > 6 else ""))]


def ssh(log: str) -> list:
    """`journalctl -u ssh --since -24h`"""
    if not log:
        return [(INFO, "the SSH log is not available")]
    failed = len(re.findall(r"Failed password|Invalid user|authentication failure", log))
    logins = re.findall(r"^(\S+ \S+ \S+) .*Accepted (\S+) for (\S+) from (\S+)", log, re.M)
    r = [(INFO, f"login: {when}  {who} from {where} ({how})") for when, how, who, where in logins[-3:]]
    r.append((WARN if failed > 1000 else INFO, f"failed login attempts in 24 h: {failed}"))
    return r


def attackmon(output: str) -> list:
    if not output:
        return [(INFO, "attackmon is not available")]
    # attackmon prints Croatian: keep the first line (up to its table header) and look for
    # its "sensor is down" phrase
    first = " ".join(output.split("ZEM")[0].split("OZBI")[0].split())
    down = "ne radi" in first or "not running" in first
    return [(PROBLEM if down else OK, first[:150])]


def collect() -> dict[str, list]:
    kernels = [p.name.removeprefix("vmlinuz-") for p in Path("/boot").glob("vmlinuz-*")]
    try:
        uptime = float(_read("/proc/uptime").split()[0])
    except (IndexError, ValueError):
        uptime = 0.0
    res = {
        "System": system(_read("/etc/os-release"), platform.release(), kernels,
                         Path("/var/run/reboot-required").exists(), uptime, os.getloadavg(), os.cpu_count() or 1)
                  + memory(_read("/proc/meminfo")),
        "Disk": disk(run(["df", "-P", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs", "-x", "overlay",
                          "-x", "efivarfs"])),
        "Network": ports(run(["ss", "-tulnH"])),
        "Services": services(run(["systemctl", "--failed", "--no-legend", "--plain"])),
        "Packages": upgrades(run(["apt", "list", "--upgradable"], 30)),
        "SSH": ssh(run(["journalctl", "-u", "ssh", "--since", "-24h", "--no-pager", "-q"], 30)),
    }
    if ATTACKMON.exists():
        res["Detection"] = attackmon(run([str(ATTACKMON), "status"], 20))
    return res


# ---------- history: what changed since an earlier day ----------

KEEP_DAYS = 30


def state_dir() -> Path:
    return Path(os.environ.get("WORKDESK_STATE") or Path.home() / ".local" / "state" / "workdesk") / "health"


def facts(data: dict[str, list]) -> list[str]:
    """The lines worth comparing between days: what listens to the outside, and every warning and problem.

    Numbers in warnings are blanked, so "2 packages waiting" turning into "3 packages" is not a change,
    while a warning appearing or going away is.
    """
    out = []
    for title, items in data.items():
        for level, text in items:
            if title == "Network" and level == INFO and not text.startswith("local only"):
                out.append(f"{title}: {text}")
            elif title == "Services" and level == PROBLEM:
                out.append(f"{title}: {text}")
            elif level in (WARN, PROBLEM):
                out.append(f"{title}: " + re.sub(r"\d+(?:[.,]\d+)*", "#", text.split(":")[0]))
    return sorted(set(out))


def record(data: dict[str, list], today: str = "") -> Path:
    """Keep today's facts (one file per day, the last run of the day wins)."""
    today = today or dt.date.today().isoformat()
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"{today}.json"
    file.write_text(json.dumps({"date": today, "facts": facts(data)}, ensure_ascii=False, indent=1) + "\n")
    for old in sorted(folder.glob("*.json"))[:-KEEP_DAYS]:
        old.unlink()
    return file


def changes(data: dict[str, list], today: str = "") -> tuple[str, list[str], list[str]] | None:
    """(date compared with, new facts, facts that are gone) against the latest earlier day; None if there is none."""
    today = today or dt.date.today().isoformat()
    earlier = [f for f in sorted(state_dir().glob("*.json")) if f.stem < today]
    if not earlier:
        return None
    try:
        before = set(json.loads(earlier[-1].read_text())["facts"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    now = set(facts(data))
    return earlier[-1].stem, sorted(now - before), sorted(before - now)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="health", description="Machine health overview. Read-only.")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("-b", "--brief", action="store_true", help="warnings and problems only")
    p.add_argument("--strict", action="store_true", help="exit code 1 if there is a problem or a warning")
    a = p.parse_args(argv)
    res = collect()
    diff = changes(res)
    record(res)
    everything = [x for items in res.values() for x in items]
    problems = sum(level == PROBLEM for level, _ in everything)
    warnings = sum(level == WARN for level, _ in everything)
    if a.json:
        json.dump({k: [{"level": level, "text": t} for level, t in v] for k, v in res.items()}, sys.stdout,
                  ensure_ascii=False, indent=1)
        print()
    else:
        verdict = (colour(f"✗ {plural(problems, 'problem')}", "1;31") if problems else "") + \
                  (("  " if problems else "") + colour(f"! {plural(warnings, 'warning')}", "1;33") if warnings else "")
        print(colour(f"▣ HEALTH  {platform.node()}", "1;32") + "   " + (verdict or colour("✓ all good", "1;32")))
        for title, items in res.items():
            if a.brief:
                items = [s for s in items if s[0] in (WARN, PROBLEM)]
            if not items:
                continue
            print(colour(f"\n{title}", "1"))
            for level, text in items:
                mark, code = _MARK[level]
                print(f"  {colour(mark, code)} {text}")
        if diff is not None:
            since, new, gone = diff
            print(colour(f"\nSince {since}", "1"))
            for text in new:
                print(f"  {colour('+', '1;33')} new: {text}")
            for text in gone:
                print(f"  {colour('-', '32')} gone: {text}")
            if not new and not gone:
                print(f"  {colour('·', '90')} no changes")
    return 1 if a.strict and (problems or warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
