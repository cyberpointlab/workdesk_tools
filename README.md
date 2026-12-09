# workdesk_tools

Small tools for day-to-day work on a security testing machine. The interface and messages are
in English. Everything except `repository` and `workdesk` is plain Python (3.11+) with no extra packages.

| Command | What it is for |
|---|---|
| `project` | a workspace per engagement: folders, active project |
| `scope` | scope guard: checks the target before running a command and keeps a log |
| `findings` | findings notebook: tool output import, statuses, report |
| `health` | machine health overview on one screen |
| `cheatsheet` | your commands in one place, with insertion into the command line |
| `repository` | tool browser: what is installed, install, upgrade, remove ([instructions](repository/README.md)) |
| `workdesk` | full-screen dashboard over all of the above |

## Setup

```bash
git clone git@github.com:cyberpointlab/workdesk_tools.git ~/tooling_custom/workdesk
~/tooling_custom/workdesk/install.sh        # links the commands into ~/.local/bin
```

Tests: `pytest project scope findings health cheatsheet`, and for `repository`
`cd repository && uv run --frozen pytest`.

## How the tools work together

Projects are folders in `~/projects` (or `$PROJECTS_DIR`). One of them is **active**; `scope` and
`findings` work on it unless you pass `-p name`.

```bash
project new client-a -t example.com       # folders + scope.txt + notes.md, becomes active
scope add '*.example.com' 10.0.0.0/24     # what may be touched
cd "$(project path)"                      # go to the project folder
scope run -- command https://example.com -o scans/output.json
findings import scans/output.json         # into the project database, without duplicates
findings mark confirmed 3 -n "checked by hand"
findings report -f html                   # into the report/ folder
```

## project

`project new NAME [-t target] [-d description]`, `project list`, `project use NAME`,
`project path [NAME]`, `project info [NAME]`, `project archive [NAME]`, `project reopen NAME`.

`project archive` packs the whole project folder (scope, log, findings database, evidence, report)
into one dated file in `~/projects/.archive/` and marks the project closed. Nothing is deleted:
the folder stays, the archive is the copy to hand over or store. `project reopen` removes the mark.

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
- `findings attach ID FILE…`, `findings remove ID…`, `findings summary`, `findings report [-f md|html] [-o file]`

Severities: `critical`, `high`, `medium`, `low`, `info`. Statuses: `new`, `confirmed`,
`false-positive`, `fixed`, `accepted`. The report leaves out false positives and fixed findings
unless you add `--all`. To get a PDF, print the HTML report from a browser.

After every import the targets are checked against the project's scope, and targets outside it are
named in a warning. The findings are still imported; the warning is there to catch a scan run
against the wrong host.

`findings attach` ties evidence files (screenshots, saved output) to a finding. A file from outside
the project is copied into `evidence/`. The reports link the files; the HTML report shows images
and small text files inline.

## health

`health` prints: system and kernel (whether a reboot is needed), load, memory, disk, ports
listening externally, failed services, packages waiting for an upgrade, SSH logins and the
state of the `attackmon` sensor. `health -b` shows only warnings and problems, `--json` is for
scripts, `--strict` returns exit code 1 if something is wrong. The tool only reads and does not
need `sudo`.

Each run also keeps the day's facts in `~/.local/state/workdesk/health/` (30 days) and ends with
a `Since DATE` section: what is new and what is gone compared with the last earlier day. It tracks
what listens to the outside, failed services, and warnings appearing or going away; changing
numbers inside a warning are not reported.

## cheatsheet

The cheat sheet has two parts. Your own commands are in `cheatsheet/commands.txt`: `[Category]` on
its own line, then `command  ## description`. Below them it lists every tool from the `repository`
catalog that is installed right now, with its command and what it is for, under
`Tools · <category>`. That part is not stored anywhere: install or remove a tool, or edit the
catalog, and the list follows. `--own` hides it.

Ready commands for a tool live in `cheatsheet/recipes.toml`: a `[tool]` table, then
`"command" = "what it does"` lines. They are shown under the tool only while that tool is
installed, so the cheat sheet follows the repository in both directions: install a tool and its
commands appear, remove it and they go, and your own saved commands for a tool that is not
installed are left out until it is back (`--own` still shows your whole file). `{target}` in a
ready command is replaced with the active project's target. The file ships with commands for the
everyday, networking and database client tools; add other tools the same way, or save commands
from the builder.

`cheatsheet tool NAME` shows one tool on one screen: what it is, the commands you saved for it,
and its options. The options are read from the tool's own `--help` at that moment and trimmed to
flag and one-line description; `--full` prints the complete help. A saved command belongs to a
tool when it calls it, so `cheatsheet add "NAME …" -d "what it does"` is all it takes.

`cheatsheet build NAME` puts a command together step by step: it lists the tool's options with
numbers, you pick the ones you want, it asks for the value of each option that needs one and for
the arguments, then shows the finished command and offers to save it.

- `cheatsheet` prints everything, `cheatsheet word…` searches (all words must match)
- `cheatsheet add "command" -d description -c category`, `cheatsheet remove NUMBER`, `cheatsheet edit`
- in zsh `Ctrl-x` then `s` opens the picker and inserts the command into the line without
  running it; whatever is already typed on the line is used as the search. Enable it with the
  line `eval "$(cheatsheet zsh)"` in `~/.zshrc`. If `fzf` is installed the picker uses it;
  otherwise you type a number.
- the same line also lets the dashboard hand a command to the shell: `Ctrl-p` on the cheat sheet
  tab closes the dashboard and the command is on your prompt, ready to edit and run

## workdesk

`workdesk` opens a full-screen terminal dashboard with six tabs. It reads and writes the same
files as the commands, so the two can be mixed freely. It needs `uv`; the first run builds its
environment.

| Tab | What you can do |
|---|---|
| 1 Projects | `Enter` makes a project active, `z` archives and closes the selected one at once (`z` again reopens it), `n` creates one |
| 2 Scope | on the selected entry, at once: `x` exclude / allow again, `d` delete (`u` undoes it), `c` check it; asking for a value: `a` add, `X` add an exclusion, `C` check another target; the right pane is the `scope run` log |
| 3 Findings | on the selected finding, at once: `c` confirmed, `p` false positive, `x` fixed, `k` accepted, `n` new, `[` `]` severity, `d` delete, and `u` undoes the last of these; asking for text: `e` note, `t` attach evidence, `i` import (warns about targets outside the scope), `/` search; `w` write the report; `f` filter |
| 4 Health | the machine overview, starting with what changed since the last earlier day; `r` refreshes |
| 5 Cheat sheet | start typing to search, `↑` `↓` move through the results while you type, `Esc` clears; `Enter` opens an entry (for a tool: your commands for it and its options; `b` builds a command, `a` saves one you type, `f` full help); `Del` deletes the selected command at once (`Ctrl-r` restores it), `Ctrl-y` copy, `Ctrl-p` put the command on the shell prompt, `+` add |
| 6 Tools | the `repository` catalog: `i` install, `u` upgrade, `U` upgrade everything, `d` remove, `f` filter, `/` search; these change the system and cannot be undone with a key, so each one still shows the exact command and waits for `y` |

The dashboard starts with the focus on the tab bar: `←` `→` choose a tab and the focus stays on the
bar, `↓` goes into the tab, and `↑` on the first row returns to the bar. The keys in the table above
work once you are inside a tab. `1`-`6` switch tabs from anywhere, `?` shows help, pressing `q`
twice quits. Scope and Findings always show the active project.

Keys act at once on the selected row, without a question, wherever the result can be undone:
status, severity, delete, exclude, archive. Each such tab has an undo key. Only keys that need
text from you open a small form.

The command builder (`b` on a tool's entry) lists the tool's options: `Space` ticks one, and an
option that needs a value asks for it (`Enter` changes it later). The active project's target is
already filled in as the argument; `a` edits it. `o` wraps the command in `scope run --`. The
finished command is always shown at the top; `p` puts it on your shell prompt, `s` saves it to
your commands for that tool, `y` copies it.
Tests: `cd dashboard && uv run --frozen pytest`.
