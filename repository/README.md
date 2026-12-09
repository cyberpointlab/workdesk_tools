# repository: what is installed on this machine

A terminal browser for tools. It shows what is installed and where it came from, which
recommended tools are still missing, and installs, upgrades and removes tools after
confirmation.

```bash
repository                   # interface (TUI)
repository ls                # the whole catalog, by category
repository ls -m             # only what is missing   (-i installed, -r recommended)
repository ls -c web         # a single category
repository ls dns            # search by name, description and package
repository categories        # categories with installed counts
repository info nuclei       # details and the command that would be run
repository install lynis     # asks for confirmation; -y skips the question
repository upgrade nuclei    # to the latest version from the same source
repository upgrade --all     # apt tools from the catalog, pipx and uv at once
repository ls -u             # tools with a newer version available (apt)
repository remove lynis
repository export -o tools.txt   # list of what is installed; on another machine: repository import tools.txt
repository system            # everything installed on the machine, by source (apt, pipx, uv, snap, local)
```

The command is a symlink `~/.local/bin/repository` to the launcher in this directory. It runs
as a regular user; `sudo` is only asked for by an individual install, upgrade or removal.

## Interface

| Key | Action |
|---|---|
| `↑` `↓`, `Tab` | move; switch between the views (left) and the tools |
| `/`, `Esc` | search; clear the search |
| `f` | filter: all → installed → missing → recommended → upgradable |
| `i`, `u`, `d` | install, upgrade, remove the selected tool |
| `U` | upgrade everything at once (apt tools from the catalog, pipx, uv) |
| `r` | re-read the machine state |
| `?`, `q` | help, quit |

In the confirmation dialog, `y` runs the plan and `n` or `Esc` cancels.

The left pane has two sets of views. **CATALOG** is the curated list of tools by category:
the ones that are installed and the ones worth adding (★). **SYSTEM** shows everything
installed on the machine from each source, including tools outside the catalog.

## How the source is detected

A tool counts as installed if its command is found on disk. The source is determined from
the real path, and it decides how the tool is removed:

| Source | Detected by | Removed with |
|---|---|---|
| `apt` | the file is owned by a package (`dpkg -S`) | `apt-get remove` of the whole package |
| `pipx`, `uv` | the path is inside a pipx or uv environment | `pipx uninstall`, `uv tool uninstall` |
| `snap` | the command is in `/snap/bin` | `snap remove` |
| `gem` | a Ruby wrapper in `/usr/local/bin` | `gem uninstall` |
| `go`, `binary` | a file in `~/go/bin`, `/usr/local/bin` | deleting that file |
| `opt` | a symlink into `/opt/...` | by hand |

## Safeguards

- Every action first shows the exact command and waits for confirmation.
- Before an apt package is removed, a simulation is run (`apt-get -s remove`). If other
  packages would go too, they are listed; if one of them is protected, the action is refused.
- Protected packages are the ones the system or access to the machine depends on (SSH,
  kernel, systemd, sudo, Python, Docker, cloud-init…), plus `git`, `curl`, `tmux`, `zsh`,
  `uv`, `claude`.
- Tools marked as a service warn that installing them opens a port or starts a service.

## Catalog

The list is in `src/repository/catalog.toml`; the format is described at the top of the
file. A new tool:

```toml
["Web".mytool]
description = "What it does, in one line"
method = "apt"          # apt | pipx | uv | go | gem | snap | manual
package = "package-name"
bin = ["command"]       # only if the command is not named after the tool
recommended = true
```

The other keys are `note` (a warning shown before installing), `service`, `protected`,
`classic` (snap `--classic`), `url`, and `inject` (pipx only: extra packages a tool needs but does
not declare; they are added right after the install and kept across upgrades).

The `manual` method means the tool is not installed automatically; the interface shows a
link to the instructions.

## Development

```bash
uv sync
uv run pytest
```
