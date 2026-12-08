"""Pure functions over a Snapshot: is a tool installed, from where, and the system inventory."""
from __future__ import annotations

import os
import re

from .model import Row, Snapshot, Tool

# apt packages that must not be removed through this tool (besides Essential and the priorities below)
_PROTECTED_DEB = re.compile(
    r"^(openssh-|linux-|systemd|sudo$|sudo-rs|apt$|apt-utils|dpkg$|libc6|libc-bin|python3$|"
    r"python3\.\d+|python3-minimal|walinuxagent|cloud-init|cloud-guest-utils|snapd$|netplan|"
    r"grub|shim-signed|initramfs|zsh$|git$|curl$|ca-certificates|docker-ce|containerd|pipx$|"
    r"init$|ubuntu-|bash$|coreutils|passwd$|login$|util-linux|mount$|e2fsprogs|iproute2|chrony|"
    r"dbus|udev$|kmod$|cryptsetup|lvm2|nftables|iptables|hyperv-daemons|unattended-upgrades)")
_PROTECTED_PRIORITIES = {"required", "important"}
PROTECTED_OTHER = {"uv", "claude", "tmux", "repository", "attackmon"}

SYSTEM_GROUPS = ("apt", "pipx", "uv", "snap", "local")
SYSTEM_LABELS = {"apt": "apt (manually installed)", "pipx": "pipx", "uv": "uv tool",
                 "snap": "snap", "local": "/usr/local/bin, ~/go/bin"}


def deb_protected(name: str, s: Snapshot) -> bool:
    d = s.deb.get(name)
    if d and (d.essential or d.priority in _PROTECTED_PRIORITIES):
        return True
    return bool(_PROTECTED_DEB.match(name))


def path_source(path: str, real: str, s: Snapshot) -> tuple[str, str]:
    """(source, name used for removal) for one command on disk."""
    m = re.search(r"/pipx/venvs/([^/]+)/", real)
    if m:
        return "pipx", m.group(1)
    m = re.search(r"/uv/tools/([^/]+)/", real)
    if m:
        return "uv", m.group(1)
    if path.startswith("/snap/bin/") or real.startswith("/snap/"):
        return "snap", os.path.basename(path)
    package = s.owners.get(real) or s.owners.get(path)
    if package:
        return "apt", package
    if path in s.gem:
        return "gem", os.path.basename(path)
    if real.startswith("/opt/"):
        return "opt", "/".join(real.split("/")[:3])
    home = s.home.rstrip("/")
    if home and real.startswith(home + "/go/bin/"):
        return "go", real
    if real.startswith("/usr/local/bin/") or (home and real.startswith(home + "/.local/bin/")):
        return "binary", real
    return "unknown", ""


def _version(source: str, package: str, s: Snapshot) -> str:
    if source == "apt":
        d = s.deb.get(package)
        return d.version if d else ""
    if source == "pipx":
        return s.pipx.get(package, ("", ()))[0]
    if source == "uv":
        return s.uv.get(package, ("", ()))[0]
    if source == "snap":
        return s.snap.get(package, "")
    return ""


def tool_row(t: Tool, s: Snapshot) -> Row:
    """State of a single catalog tool."""
    r = Row(key=f"c:{t.id}", name=t.id, category=t.category, description=t.description,
            installed=False, tool=t, protected=t.protected)
    for c in t.commands:
        if c in s.paths:
            r.path, real = s.paths[c]
            r.source, r.package = path_source(r.path, real, s)
            r.installed = True
            break
    else:
        if t.method == "apt" and not t.commands and t.package in s.deb:
            # package with no command of its own (library, wordlist): check by package
            r.installed, r.source, r.package = True, "apt", t.package
        elif t.method == "snap" and t.package in s.snap:
            r.installed, r.source, r.package = True, "snap", t.package
    if r.installed:
        r.version = _version(r.source, r.package, s)
        if r.source == "apt" and deb_protected(r.package, s):
            r.protected = True
        if r.name in PROTECTED_OTHER or os.path.basename(r.path) in PROTECTED_OTHER:
            r.protected = True
    return r


def _mark_newer(rows: list[Row], s: Snapshot) -> list[Row]:
    for r in rows:
        if r.installed and r.source == "apt":
            r.newer = s.upgradable.get(r.package, "")
    return rows


def catalog_rows(tools: list[Tool], s: Snapshot) -> list[Row]:
    return _mark_newer([tool_row(t, s) for t in tools], s)


def inventory(s: Snapshot, group: str) -> list[Row]:
    """Everything installed on the machine from one source, regardless of the catalog."""
    rows: list[Row] = []
    if group == "apt":
        for name in sorted(s.manual & set(s.deb)):
            d = s.deb[name]
            rows.append(Row(key=f"s:apt:{name}", name=name, category="apt", description=d.description,
                            installed=True, source="apt", package=name, version=d.version,
                            protected=deb_protected(name, s)))
    elif group in ("pipx", "uv"):
        for name, (version, commands) in sorted(getattr(s, group).items()):
            description = "commands: " + ", ".join(commands[:6]) + (" …" if len(commands) > 6 else "") \
                if commands else ""
            rows.append(Row(key=f"s:{group}:{name}", name=name, category=group, description=description,
                            installed=True, source=group, package=name, version=version,
                            protected=name in PROTECTED_OTHER))
    elif group == "snap":
        for name, version in sorted(s.snap.items()):
            rows.append(Row(key=f"s:snap:{name}", name=name, category="snap", description="",
                            installed=True, source="snap", package=name, version=version,
                            protected=name in ("snapd", "bare") or name.startswith("core")))
    elif group == "local":
        for path, real in sorted(s.local.items()):
            source, package = path_source(path, real, s)
            name = os.path.basename(path)
            description = f"→ {real}" if real != path else ""
            rows.append(Row(key=f"s:local:{path}", name=name, category="local",
                            description=description, installed=True, source=source, package=package,
                            version=_version(source, package, s), path=path,
                            protected=name in PROTECTED_OTHER
                            or (source == "apt" and deb_protected(package, s))))
    return _mark_newer(rows, s)


def filter_rows(rows: list[Row], text: str = "", state: str = "all") -> list[Row]:
    """state: all | installed | missing | recommended | upgradable."""
    t = text.strip().lower()
    result = []
    for r in rows:
        if state == "installed" and not r.installed:
            continue
        if state == "missing" and r.installed:
            continue
        if state == "recommended" and not (r.tool and r.tool.recommended):
            continue
        if state == "upgradable" and not r.newer:
            continue
        if t and t not in r.name.lower() and t not in r.description.lower() \
                and t not in r.category.lower() and t not in r.package.lower():
            continue
        result.append(r)
    return result
