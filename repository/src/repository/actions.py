"""Install, upgrade and removal plans, and running them.

A plan is always shown to the user first; it only runs after confirmation.
"""
from __future__ import annotations

import asyncio
import os
import shlex
import subprocess
from collections.abc import Callable

from .detect import deb_protected
from .model import Plan, Row, Snapshot, Tool

ENV = {"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "a"}


def _sudo(argv: list[str]) -> list[str]:
    return argv if os.geteuid() == 0 else ["sudo", "-n", *argv]


def command_text(argv: list[str]) -> str:
    return shlex.join(argv)


def install_plan(t: Tool) -> Plan:
    p = Plan(title=f"Install: {t.id}")
    if t.method == "manual":
        p.blocker = "This tool is installed manually" + (f": {t.url}" if t.url else ".")
        if t.note:
            p.warnings.append(t.note)
        return p
    if t.method == "apt":
        p.commands.append(_sudo(["env", *(f"{k}={v}" for k, v in ENV.items()), "apt-get",
                                 "install", "-y", "--no-install-recommends", *t.package.split()]))
    elif t.method == "pipx":
        p.commands.append(["pipx", "install", t.package])
        if t.inject:
            # pipx records injected packages, so they also survive `pipx upgrade` and `pipx reinstall`
            p.commands.append(["pipx", "inject", t.package, *t.inject.split()])
    elif t.method == "uv":
        p.commands.append(["uv", "tool", "install", t.package])
    elif t.method == "go":
        module = t.package if "@" in t.package else t.package + "@latest"
        p.commands.append(["go", "install", module])
    elif t.method == "gem":
        p.commands.append(_sudo(["gem", "install", t.package, "--no-document"]))
    elif t.method == "snap":
        p.commands.append(_sudo(["snap", "install", t.package, *(["--classic"] if t.classic else [])]))
    if t.service:
        p.warnings.append("Starts a service or opens a port; check `ss -tulnp` after installing.")
    if t.note:
        p.warnings.append(t.note)
    return p


def parse_simulation(output: str) -> list[str]:
    """Packages that `apt-get -s remove` would remove ('Remv name [version]' lines)."""
    return [line.split()[1] for line in output.splitlines()
            if line.startswith("Remv ") and len(line.split()) > 1]


def simulate_apt(package: str) -> list[str]:
    try:
        r = subprocess.run(["apt-get", "-s", "remove", package], capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return [package]
    return parse_simulation(r.stdout) or [package]


def remove_plan(r: Row, s: Snapshot,
                simulate: Callable[[str], list[str]] = simulate_apt) -> Plan:
    p = Plan(title=f"Remove: {r.name}")
    if not r.installed:
        p.blocker = "Not installed."
        return p
    if r.protected:
        p.blocker = "Protected: the system or access to this machine depends on it, so it is not removed here."
        return p
    if r.source == "apt":
        removed = simulate(r.package)
        protected = [x for x in removed if deb_protected(x, s)]
        if protected:
            p.blocker = "Removal would take protected packages with it: " + ", ".join(protected)
            return p
        others = [x for x in removed if x != r.package]
        if others:
            p.warnings.append(f"Also removes {len(others)} dependent packages: " + ", ".join(others[:12])
                              + (" …" if len(others) > 12 else ""))
        if r.package != r.name:
            p.warnings.append(f"The command belongs to package '{r.package}'; the whole package is removed.")
        p.commands.append(_sudo(["env", *(f"{k}={v}" for k, v in ENV.items()), "apt-get",
                                 "remove", "-y", r.package]))
    elif r.source == "pipx":
        p.commands.append(["pipx", "uninstall", r.package])
    elif r.source == "uv":
        p.commands.append(["uv", "tool", "uninstall", r.package])
    elif r.source == "snap":
        p.commands.append(_sudo(["snap", "remove", r.package]))
    elif r.source == "gem":
        p.commands.append(_sudo(["gem", "uninstall", "-x", r.package]))
    elif r.source in ("go", "binary"):
        if not r.package or not os.path.isabs(r.package):
            p.blocker = "Unknown file path."
            return p
        home = s.home.rstrip("/")
        argv = ["rm", "--", r.package]
        p.commands.append(argv if home and r.package.startswith(home + "/") else _sudo(argv))
        p.warnings.append("Only this file is deleted; reinstall it manually or from the catalog.")
    elif r.source == "opt":
        p.blocker = f"Installed manually in {r.package}; delete the directory and symlink yourself if you no longer need it."
    else:
        p.blocker = "Unknown install source; cannot remove it safely."
    return p


def _go_binary_name(module: str) -> str:
    """Name of the file `go install` produces: the last path element, without a /vN suffix."""
    parts = module.split("@")[0].rstrip("/").split("/")
    if len(parts) > 1 and parts[-1][:1] == "v" and parts[-1][1:].isdigit():
        parts.pop()
    return parts[-1]


def upgrade_plan(r: Row, s: Snapshot) -> Plan:
    """Upgrade to the latest version from the same source the tool was installed from."""
    p = Plan(title=f"Upgrade: {r.name}")
    if not r.installed:
        p.blocker = "Not installed; install it with the i key."
        return p
    t = r.tool
    if r.source == "apt":
        if r.package != r.name:
            p.warnings.append(f"The command belongs to package '{r.package}'; the whole package is upgraded.")
        p.warnings.append("The version comes from the package lists; run `sudo apt update` first to refresh them.")
        p.commands.append(_sudo(["env", *(f"{k}={v}" for k, v in ENV.items()), "apt-get",
                                 "install", "-y", "--only-upgrade", r.package]))
    elif r.source == "pipx":
        p.commands.append(["pipx", "upgrade", r.package])
    elif r.source == "uv":
        p.commands.append(["uv", "tool", "upgrade", r.package])
    elif r.source == "snap":
        p.commands.append(_sudo(["snap", "refresh", r.package]))
    elif r.source == "gem":
        p.commands.append(_sudo(["gem", "update", r.package, "--no-document"]))
    elif r.source in ("go", "binary") and t is not None and t.method == "go" and t.package:
        module = t.package if "@" in t.package else t.package + "@latest"
        if r.source == "go":
            p.commands.append(["go", "install", module])
        elif not r.package or not os.path.isabs(r.package):
            p.blocker = "Unknown file path."
        else:
            # file outside ~/go/bin: build it off to the side, then replace the existing one in place
            home = s.home.rstrip("/")
            scratch = f"{home}/.cache/repository/gobin"
            p.commands.append(["env", f"GOBIN={scratch}", "go", "install", module])
            argv = ["install", "-m", "755", f"{scratch}/{_go_binary_name(module)}", r.package]
            p.commands.append(argv if home and r.package.startswith(home + "/") else _sudo(argv))
            p.warnings.append("Built from source (may take a while), then replaces "
                              f"the file {r.package}.")
    else:
        p.blocker = "This tool is upgraded manually" + (
            f": {t.url}" if t is not None and t.url else "; there is no source to pull a new version from.")
    return p


def upgrade_all_plan(rows: list[Row], s: Snapshot) -> Plan:
    """One plan for everything that can be upgraded without building: apt tools from the catalog, pipx, uv."""
    p = Plan(title="Upgrade all tools")
    packages = sorted({r.package for r in rows if r.installed and r.source == "apt" and r.newer})
    if packages:
        p.commands.append(_sudo(["env", *(f"{k}={v}" for k, v in ENV.items()), "apt-get",
                                 "install", "-y", "--only-upgrade", *packages]))
    if s.pipx:
        p.commands.append(["pipx", "upgrade-all"])
    if s.uv:
        p.commands.append(["uv", "tool", "upgrade", "--all"])
    if not p.commands:
        p.blocker = "Nothing to upgrade."
        return p
    p.warnings.append(f"apt: {len(packages)} catalog tools have a newer version"
                      + (" (" + ", ".join(packages[:8]) + (" …" if len(packages) > 8 else "") + ")" if packages else "")
                      + "; the rest of the system is upgraded with `sudo apt upgrade`.")
    p.warnings.append("Go tools, gems, snaps and manual installs are not included; upgrade those one by one (u).")
    return p


def _env() -> dict[str, str]:
    return {**os.environ, **ENV}


def run(plan: Plan, emit: Callable[[str], None] = print) -> int:
    """Run the plan in order; stops at the first failing command. Returns the exit code."""
    for argv in plan.commands:
        emit(f"$ {command_text(argv)}")
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, env=_env())
        except OSError as e:
            emit(f"cannot start: {e}")
            return 127
        assert proc.stdout is not None
        for line in proc.stdout:
            emit(line.rstrip("\n"))
        code = proc.wait()
        if code != 0:
            return code
    return 0


async def run_async(plan: Plan, emit: Callable[[str], None]) -> int:
    """Same as run(), but does not block the interface."""
    for argv in plan.commands:
        emit(f"$ {command_text(argv)}")
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, env=_env())
        except OSError as e:
            emit(f"cannot start: {e}")
            return 127
        assert proc.stdout is not None
        async for line in proc.stdout:
            emit(line.decode("utf-8", "replace").rstrip("\n"))
        code = await proc.wait()
        if code != 0:
            return code
    return 0
