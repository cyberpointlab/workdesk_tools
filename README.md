# workdesk_tools

Small tools for day-to-day work on a security testing machine. The interface and messages are
in English. Everything except `repository` is plain Python (3.11+) with no extra packages.

| Command | What it is for |
|---|---|
| `project` | a workspace per engagement: folders, active project, tmux session |
| `scope` | scope guard: checks the target before running a command and keeps a log |
| `findings` | findings notebook: tool output import, statuses, report |
| `health` | machine health overview on one screen |
| `cheatsheet` | your commands in one place, with insertion into the command line |
| `repository` | tool browser: what is installed, install, upgrade, remove ([instructions](repository/README.md)) |

## Setup

```bash
git clone git@github.com:cyberpointlab/workdesk_tools.git ~/tooling_custom
~/tooling_custom/install.sh        # links the commands into ~/.local/bin
```

Tests: `pytest project scope findings health cheatsheet`, and for `repository`
`cd repository && uv run --frozen pytest`.

## How the tools work together

Projects are folders in `~/projects` (or `$PROJECTS_DIR`). One of them is **active**; `scope` and
`findings` work on it unless you pass `-p name`. Inside a project's tmux session the active
project is the one the session belongs to.

```bash
project new client-a -t example.com       # folders + scope.txt + notes.md, becomes active
scope add '*.example.com' 10.0.0.0/24     # what may be touched
project open                              # tmux session: work, scans, notes; sets $TARGET
scope run -- command https://example.com -o scans/output.json
findings import scans/output.json         # into the project database, without duplicates
findings mark confirmed 3 -n "checked by hand"
findings report -f html                   # into the report/ folder
```

## project

`project new NAME [-t target] [-d description]`, `project list`, `project use NAME`,
`project open [NAME]`, `project path [NAME]`, `project info [NAME]`.

Project folder: `recon/`, `scans/`, `evidence/`, `report/`, `scope.txt`, `notes.md`,
`project.toml`, and later `findings.db` and `log.jsonl`.

## scope

The scope is the file `scope.txt` in the project: a domain, `*.domain`, IP or range (CIDR) per
line; a line starting with `!` is an exclusion. An empty scope allows nothing.

- `scope add …`, `scope exclude …`, `scope list`
- `scope check TARGET…` returns exit code 0 only if all targets are in scope
- `scope run -- command …` runs the command only if its targets are in scope
- `scope log` shows what was run or refused, when and against whom

Rules worth knowing:

- `example.com` covers only that domain; subdomains need `*.example.com`.
- Domains are not resolved to IP addresses: a name is in scope only if a domain rule covers it.
- `run` recognises targets among the arguments (URL, IP, range, domain). It does not read
  targets from a file (`-l targets.txt`); in that case give the target explicitly:
  `scope run -t target -- command …`. If it recognises no target, it refuses the command.
- The guard protects against a mistyped address, not against redirects: a tool that follows
  links can end up out of scope.

## findings

The database is `findings.db` in the project. Import detects the format itself: nuclei and httpx
(JSON or JSON Lines), nikto (JSON) and nmap (XML). The same finding (tool + target + reference)
is stored once; importing again only refreshes the date, and the status and note stay.

- `findings import FILE… [-t tool]`, `findings add "title" -t target [-s severity] [-d description] [-e evidence]`
- `findings` (open findings), `findings list [text] [--status status] [-s severity] [-t target] [--all]`
- `findings show ID`, `findings mark STATUS ID… [-n note]`, `findings note ID TEXT`,
  `findings severity SEVERITY ID…`
- `findings summary`, `findings report [-f md|html] [-o file]`

Severities: `critical`, `high`, `medium`, `low`, `info`. Statuses: `new`, `confirmed`,
`false-positive`, `fixed`, `accepted`. The report leaves out false positives and fixed findings
unless you add `--all`. To get a PDF, print the HTML report from a browser.

## health

`health` prints: system and kernel (whether a reboot is needed), load, memory, disk, ports
listening externally, failed services, packages waiting for an upgrade, SSH logins and the
state of the `attackmon` sensor. `health -b` shows only warnings and problems, `--json` is for
scripts, `--strict` returns exit code 1 if something is wrong. The tool only reads and does not
need `sudo`.

## cheatsheet

The commands are in `cheatsheet/commands.txt`: `[Category]` on its own line, then
`command  ## description`.

- `cheatsheet` prints everything, `cheatsheet word…` searches (all words must match)
- `cheatsheet add "command" -d description -c category`, `cheatsheet remove NUMBER`, `cheatsheet edit`
- in zsh `Ctrl-x` then `s` opens the picker and inserts the command into the line without
  running it; whatever is already typed on the line is used as the search. Enable it with the
  line `eval "$(cheatsheet zsh)"` in `~/.zshrc`. If `fzf` is installed the picker uses it;
  otherwise you type a number.
