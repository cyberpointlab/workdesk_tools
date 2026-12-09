"""Data types: catalog tool, system snapshot, display row, action plan."""
from __future__ import annotations

from dataclasses import dataclass, field

METHODS = ("apt", "pipx", "uv", "go", "gem", "snap", "manual")
SOURCES = ("apt", "pipx", "uv", "go", "gem", "snap", "binary", "opt", "unknown")


@dataclass(frozen=True)
class Tool:
    """A single catalog entry."""
    id: str
    category: str
    description: str
    method: str                      # how it is installed: one of METHODS
    package: str = ""                # apt package / pipx or uv spec / go module / gem / snap
    bin: tuple[str, ...] | None = None   # commands that prove it is installed; () = check by package
    note: str = ""
    service: bool = False            # installing starts a service or opens a port
    protected: bool = False          # removal is not offered
    recommended: bool = False        # from the "worth adding" list
    classic: bool = False            # snap --classic
    url: str = ""
    inject: str = ""                 # pipx: extra packages the tool needs but does not declare

    @property
    def commands(self) -> tuple[str, ...]:
        return (self.id,) if self.bin is None else self.bin


@dataclass(frozen=True)
class Deb:
    version: str
    description: str = ""
    priority: str = ""
    essential: bool = False          # Essential: yes


@dataclass
class Snapshot:
    """System state at one point in time; everything detection needs, with no further calls."""
    deb: dict[str, Deb] = field(default_factory=dict)            # installed apt packages
    manual: set[str] = field(default_factory=set)                # apt-mark showmanual
    pipx: dict[str, tuple[str, tuple[str, ...]]] = field(default_factory=dict)   # name -> (version, commands)
    uv: dict[str, tuple[str, tuple[str, ...]]] = field(default_factory=dict)
    snap: dict[str, str] = field(default_factory=dict)           # name -> version
    paths: dict[str, tuple[str, str]] = field(default_factory=dict)   # command -> (path, real path)
    owners: dict[str, str] = field(default_factory=dict)         # path -> apt package
    gem: set[str] = field(default_factory=set)                   # paths of Ruby wrappers in /usr/local/bin
    local: dict[str, str] = field(default_factory=dict)          # files in /usr/local/bin and ~/go/bin -> real path
    home: str = ""
    upgradable: dict[str, str] = field(default_factory=dict)     # apt package -> newer version available


@dataclass
class Row:
    """A table row: a catalog tool or a system inventory item."""
    key: str
    name: str
    category: str
    description: str
    installed: bool
    source: str = ""                 # one of SOURCES, or "" if not installed
    package: str = ""                # name used for removal (apt package, pipx venv, file path…)
    version: str = ""
    path: str = ""
    tool: Tool | None = None
    protected: bool = False
    newer: str = ""                  # newer version available (apt only for now)


@dataclass
class Plan:
    """What would be run. An empty command list + a blocker = the action is not allowed."""
    title: str
    commands: list[list[str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocker: str = ""

    @property
    def allowed(self) -> bool:
        return not self.blocker and bool(self.commands)
