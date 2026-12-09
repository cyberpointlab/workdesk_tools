"""workdesk: full-screen dashboard over project, scope, findings, health and cheatsheet."""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _tool in ("common", "project", "scope", "findings", "health", "cheatsheet", "repository/src"):
    sys.path.insert(0, str(ROOT / _tool))

import cheatsheet as cs  # noqa: E402
import findings as fd  # noqa: E402
import health as hl  # noqa: E402
import project as pj  # noqa: E402
import scope as sc  # noqa: E402
from repository import actions as ra  # noqa: E402
from repository import catalog as rc  # noqa: E402
from repository import detect as rd  # noqa: E402
from repository import system as rs  # noqa: E402
from repository.tui import Confirm as PlanConfirm  # noqa: E402
from repository.tui import Execution  # noqa: E402
from rich.text import Text  # noqa: E402
from textual import events, work  # noqa: E402
from textual.app import App, ComposeResult  # noqa: E402
from textual.containers import Horizontal, Vertical, VerticalScroll  # noqa: E402
from textual.screen import ModalScreen  # noqa: E402
from textual.widgets import DataTable, Input, Label, Static, TabbedContent, TabPane, Tabs  # noqa: E402
from workdesk import active_name, projects_dir  # noqa: E402

GREEN, YELLOW, RED, GREY, TEXT, TEAL = "#69f0ae", "#ffd54f", "#ff5252", "#607d8b", "#cfd8dc", "#4db6ac"
TABS = ("projects", "scope", "findings", "health", "cheatsheet", "tools")
TOOL_FILTERS = ("all", "installed", "missing", "recommended", "upgradable")
tools_runner = ra.run_async      # runs an install, upgrade or removal plan; replaced in tests


def tools_snapshot() -> tuple[list, object]:
    """Catalog rows with their install state, and the system snapshot they were built from."""
    tools = rc.load()
    snapshot = rs.take_snapshot(tools)
    return rd.catalog_rows(tools, snapshot), snapshot

SEVERITY_STYLE = {"critical": "bold #e040fb", "high": f"bold {RED}", "medium": YELLOW, "low": TEAL, "info": GREY}
LEVEL_STYLE = {hl.OK: ("✓", GREEN), hl.INFO: ("·", GREY), hl.WARN: ("!", f"bold {YELLOW}"),
               hl.PROBLEM: ("✗", f"bold {RED}")}
FINDING_FILTERS = ("open", "all", "new", "confirmed")
QUIT_WINDOW = 2.0        # seconds within which the second q must follow the first
clock = time.monotonic   # replaced in tests
STATUS_KEYS = {"n": "new", "c": "confirmed", "p": "false-positive", "x": "fixed", "k": "accepted"}
KEYS = {
    "projects": (("Enter", "make active"), ("z", "archive and close / reopen"), ("n", "new project")),
    "scope": (("x", "exclude / allow"), ("d", "delete"), ("c", "check"), ("u", "undo delete"), ("a", "add"),
              ("X", "add exclusion"), ("C", "check another target")),
    "findings": (("c", "confirmed"), ("p", "false positive"), ("x", "fixed"), ("k", "accepted"), ("n", "new"),
                 ("[ ]", "severity"), ("d", "delete"), ("u", "undo"), ("e", "note"), ("t", "attach"),
                 ("i", "import"), ("w", "report"), ("f", "filter"), ("/", "search")),
    "health": (("r", "refresh"),),
    "cheatsheet": (("type", "search"), ("Esc", "clear"), ("Enter", "details"), ("Del", "delete"),
                   ("Ctrl-r", "restore"), ("Ctrl-y", "copy"), ("Ctrl-p", "to prompt"), ("+", "add")),
    "tools": (("f", "filter"), ("/", "search"), ("i", "install"), ("u", "upgrade"), ("U", "upgrade all"),
              ("d", "remove")),
}
HELP = f"""[b {GREEN}]WORKDESK[/]
One screen over the workdesk tools. Everything here can also be done with the commands
[b]project[/], [b]scope[/], [b]findings[/], [b]health[/] and [b]cheatsheet[/].

[b {GREEN}]EVERYWHERE[/]
  ← →  choose a tab on the top bar         ↓  go into the tab      ↑  on the first row: back to the bar
  1-6  switch tab        Tab  move between panes      r  reload
  ?    this help         q q  quit (press q twice, so a stray key does not close it)

[b {GREEN}]TABS[/]
  [b]Projects[/]     Enter makes a project active; Scope and Findings always show the active one.
               z archives and closes the selected project at once; z again reopens it.
  [b]Scope[/]        Allowed targets and exclusions of the active project, and the log of
               commands run through `scope run`. x, d and c act at once on the selected entry:
               x flips it between allowed and excluded, d deletes it (u brings it back),
               c says whether it is in scope. a, X and C ask for a new value instead.
  [b]Findings[/]     Everything acts at once on the selected finding: c confirmed, p false positive,
               x fixed, k accepted risk, n new; [ and ] lower and raise the severity; d deletes.
               u undoes the last of these. The cursor stays in place, so you can work down the
               list. e note, t attach evidence, i import and / search ask for text.
               w writes the report (Markdown and HTML).
  [b]Health[/]       Machine overview. Read-only.
  [b]Cheat sheet[/]  Just start typing to search; ↑ ↓ move through the results while you type, Enter
               opens the highlighted one, Esc clears the search. Because letters search here,
               the actions use other keys: Del deletes the selected command at once (Ctrl-r
               restores it), Ctrl-y copies it, + adds one, and q does not quit
               from inside this tab (go up to the bar first).
               Enter opens an entry. For a tool: your saved commands for it and its options,
               read from the tool itself. b builds a command: tick options, fill in values,
               the project's target is filled in for you; then p puts it on your prompt or
               s saves it. a saves a command you type yourself, f shows the full help.
               Ctrl-p (p inside an entry) closes the dashboard and puts the command on your
               shell prompt, ready to edit and run.
  [b]Tools[/]        The repository catalog: i install, u upgrade, U upgrade everything, d remove.
               These change the system and cannot be undone with a key, so they are the one
               place that still shows the exact command first and waits for y."""


# ---------- small file helpers the tabs need ----------

def scope_entries(path: Path) -> list[tuple[int, bool, str]]:
    """(line index, is exclusion, value) for every rule in scope.txt."""
    rows = []
    for i, line in enumerate(path.read_text().splitlines() if path.exists() else []):
        s = line.split("#")[0].strip()
        if s:
            rows.append((i, s.startswith("!"), s.lstrip("! ")))
    return rows


def scope_add(path: Path, value: str, excluded: bool) -> str:
    """Append one rule; returns the normalized value. ValueError if it is not a valid rule or a duplicate."""
    value = sc.normalize(value)
    if any(v == value and e == excluded for _, e, v in scope_entries(path)):
        raise ValueError(f"{value} is already listed")
    text = path.read_text() if path.exists() else ""
    path.write_text(text + ("" if not text or text.endswith("\n") else "\n") + ("!" if excluded else "") + value + "\n")
    return value


def scope_delete(path: Path, line_index: int) -> str:
    """Remove one line; returns it so the removal can be undone."""
    lines = path.read_text().splitlines()
    removed = lines.pop(line_index)
    path.write_text("\n".join(lines) + ("\n" if lines else ""))
    return removed


def scope_restore(path: Path, line_index: int, line: str) -> None:
    lines = path.read_text().splitlines() if path.exists() else []
    lines.insert(min(line_index, len(lines)), line)
    path.write_text("\n".join(lines) + "\n")


def scope_toggle(path: Path, line_index: int) -> bool:
    """Flip one rule between allowed and excluded, keeping any comment. Returns True if it is now excluded."""
    lines = path.read_text().splitlines()
    line = lines[line_index]
    stripped = line.lstrip()
    excluded = not stripped.startswith("!")
    lines[line_index] = "!" + stripped if excluded else stripped.lstrip("! ")
    path.write_text("\n".join(lines) + "\n")
    return excluded


def read_log(path: Path, limit: int = 200) -> list[dict]:
    entries = []
    for line in (path.read_text().splitlines() if path.exists() else [])[-limit:]:
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return entries[::-1]


def open_count(folder: Path) -> str:
    db_path = folder / "findings.db"
    if not db_path.exists():
        return "-"
    db = fd.open_db(db_path)
    try:
        return str(len(fd.search(db, include_closed=False)))
    finally:
        db.close()


# ---------- widgets that hand focus back to the tab bar ----------

class Table(DataTable):
    """A table where Up on the first row returns to the tab bar."""

    def action_cursor_up(self) -> None:
        if self.cursor_row <= 0:
            self.app.focus_menu()
        else:
            super().action_cursor_up()


class Search(Input):
    """The cheat sheet search field. Arrows move through the list and the action keys keep working,
    so there is no need to leave the field while searching."""

    async def _on_key(self, event: events.Key) -> None:
        key = "+" if event.character == "+" else event.key
        if key in ("up", "down", "pageup", "pagedown", "+", "ctrl+y", "ctrl+p", "ctrl+r") \
                and self.app.search_key(key):
            event.stop()
            event.prevent_default()
            return
        await super()._on_key(event)


class Pane(VerticalScroll):
    """A scrolling pane where Up at the top returns to the tab bar."""

    def action_scroll_up(self) -> None:
        if self.scroll_y <= 0:
            self.app.focus_menu()
        else:
            super().action_scroll_up()


# ---------- dialogs ----------

class Help(ModalScreen[None]):
    DEFAULT_CSS = """
    Help { align: center middle; }
    Help > VerticalScroll { width: 96; height: auto; max-height: 90%; padding: 1 2;
                            border: thick #2e7d32; background: #0f161d; }
    """

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Static(HELP)

    def on_key(self, event: events.Key) -> None:
        event.stop()
        self.dismiss(None)


class Details(ModalScreen[None]):
    """One cheat sheet entry in full. For a tool: your saved commands for it and the tool's own help text."""
    DEFAULT_CSS = """
    Details { align: center middle; }
    Details > VerticalScroll { width: 110; height: auto; max-height: 90%; padding: 1 2;
                               border: thick #2e7d32; background: #0f161d; }
    """

    def __init__(self, entry) -> None:
        super().__init__()
        self.entry = entry
        self.is_tool = entry.line == cs.TOOL
        self.help_text: str | None = None          # None while it is being fetched
        self.full = False                          # full help text instead of the option list

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="details-scroll"):
            yield Static(self.text(), id="details-text")

    def on_mount(self) -> None:
        if self.is_tool:
            self.fetch_help()

    @work(thread=True, exclusive=True)
    def fetch_help(self) -> None:
        text = cs.tool_help(self.entry.command)
        self.app.call_from_thread(self.show_help, text)

    def show_help(self, text: str) -> None:
        self.help_text = text
        if self.is_attached:
            self.query_one("#details-text", Static).update(self.text())

    def text(self) -> Text:
        e = self.entry
        t = Text()
        t.append(e.command, style=f"bold {GREEN}")
        t.append(f"  {e.category.removeprefix(cs.TOOLS_PREFIX)}\n", style=GREY)
        if e.description:
            t.append(f"{e.description}\n", style=TEXT)
        if not self.is_tool:
            t.append("ready command from cheatsheet/recipes.toml; shown while the tool is installed\n"
                     if e.line == cs.RECIPE else f"{cs.file_path()}, line {e.line + 1}\n", style=GREY)
        else:
            help_text = self.help_text or ""
            usage = cs.usage_line(help_text, e.command)
            if usage:
                t.append(f"usage: {usage}\n", style=GREY)
            ready = cs.ready_for(e.command, cs.load())
            if ready:
                t.append("\nREADY COMMANDS\n", style=f"bold {TEXT}")
                for r in ready:
                    t.append(f"  {r.command}", style=TEXT)
                    t.append(f"   # {r.description}\n" if r.description else "\n", style=GREY)
            t.append("\nYOUR COMMANDS\n", style=f"bold {TEXT}")
            own = cs.own_for(e.command, cs.load(with_tools=False))
            for o in own:
                t.append(f"  {o.command}", style=TEXT)
                t.append(f"   # {o.description}\n" if o.description else "\n", style=GREY)
            if not own:
                t.append("  none; b builds one from the options, a lets you type one\n", style=GREY)
            t.append("\nHELP\n" if self.full else "\nOPTIONS\n", style=f"bold {TEXT}")
            if self.help_text is None:
                t.append("  asking the tool…\n", style=GREY)
            elif self.full:
                t.append((help_text or "  the tool printed no help") + "\n", style=TEAL if help_text else GREY)
            else:
                opts = cs.options(help_text)
                width = min(max((len(f) for f, _ in opts), default=0), 28)
                for flags, description in opts[:cs.OPTION_LIMIT]:
                    t.append(f"  {flags.ljust(width)}  ", style=TEAL)
                    t.append(f"{description}\n", style=GREY)
                if not opts:
                    t.append("  none found; f shows the full help\n" if help_text else "  the tool printed no help\n",
                             style=GREY)
                elif len(opts) > cs.OPTION_LIMIT:
                    t.append(f"  {len(opts) - cs.OPTION_LIMIT} more; f shows the full help\n", style=GREY)
        t.append("\n")
        keys = [("p", "to prompt"), ("y", "copy")] + ([("b", "build a command"), ("a", "type one"), ("f", "options / full help"), ("↑ ↓", "scroll")]
                                  if self.is_tool else []) + [("Esc", "close")]
        for key, label in keys:
            t.append(f"{key} ", style=f"bold {GREEN}")
            t.append(f"{label}   ", style=GREY)
        return t

    def on_key(self, event: events.Key) -> None:
        scroll = self.query_one("#details-scroll", VerticalScroll)
        moves = {"up": scroll.scroll_up, "down": scroll.scroll_down, "pageup": scroll.scroll_page_up,
                 "pagedown": scroll.scroll_page_down, "home": scroll.scroll_home, "end": scroll.scroll_end}
        event.stop()
        if event.key in moves:
            moves[event.key](animate=False)
        elif event.key == "y":
            self.app.copy_to_clipboard(self.entry.command)
            self.app.notify(f"Copied: {self.entry.command}")
        elif event.key == "p":
            self.app.exit(("prompt", self.entry.command + (" " if self.is_tool else "")))
        elif event.key == "b" and self.is_tool:
            if self.help_text is None:
                self.app.notify("Still asking the tool for its options; try again in a moment.")
                return
            folder = self.app.folder()
            target = pj.read_meta(folder).get("target", "") if folder else ""

            def closed(_result) -> None:
                if self.is_attached:
                    self.query_one("#details-text", Static).update(self.text())

            self.app.push_screen(Builder(self.entry, self.help_text, target), closed)
        elif event.key == "f" and self.is_tool:
            self.full = not self.full
            self.query_one("#details-text", Static).update(self.text())
            scroll.scroll_home(animate=False)
        elif event.key == "a" and self.is_tool:
            def done(values: dict | None) -> None:
                if values and values["command"].strip() not in ("", self.entry.command):
                    cs.add(values["command"], values["description"],
                           self.entry.category.removeprefix(cs.TOOLS_PREFIX))
                    self.app.load_cheatsheet()
                    self.query_one("#details-text", Static).update(self.text())
                    self.app.notify("Saved to your commands.")

            self.app.push_screen(Form(f"Save a command for {self.entry.command}",
                                      [("command", "Command", self.entry.command + " "),
                                       ("description", "What it does", "")]), done)
        elif event.key in ("escape", "q", "enter"):
            self.dismiss(None)


class Builder(ModalScreen[None]):
    """Put a command together for one tool: tick options, fill in values, add the target."""
    DEFAULT_CSS = """
    Builder { align: center middle; }
    Builder > Vertical { width: 120; height: 90%; padding: 0 1; border: thick #2e7d32; background: #0f161d; }
    #builder-preview { height: auto; padding: 1 1; background: #0b1016; }
    #builder-table { height: 1fr; }
    #builder-keys { height: 1; color: #607d8b; }
    """

    def __init__(self, entry, help_text: str, target: str = "") -> None:
        super().__init__()
        self.entry = entry
        self.specs = cs.option_specs(help_text)
        self.values: dict[int, str] = {}        # index of a chosen option -> its value ("" when it takes none)
        self.arguments = target                 # starts with the active project's target
        self.through_scope = False

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("", id="builder-preview")
            yield DataTable(id="builder-table", cursor_type="row", zebra_stripes=True)
            yield Static("", id="builder-keys")

    def on_mount(self) -> None:
        table = self.query_one("#builder-table", DataTable)
        table.add_columns("", "OPTION", "VALUE", "WHAT IT DOES")
        table.border_title = f"options of {self.entry.command} · {len(self.specs)}" + (
            "" if self.specs else " · none found in its help; a adds arguments")
        for i, o in enumerate(self.specs):
            table.add_row(Text("[ ]", style=GREY), Text(o.flags[:34], style=TEXT), Text(o.placeholder[:24], style=GREY),
                          Text(o.description[:70], style=GREY), key=str(i))
        keys = Text()
        for key, label in (("Space", "tick"), ("Enter", "value"), ("a", "arguments"), ("o", "through scope run"),
                           ("p", "to prompt"), ("s", "save"), ("y", "copy"), ("Esc", "close")):
            keys.append(f"{key} ", style=f"bold {GREEN}")
            keys.append(f"{label}  ", style=GREY)
        self.query_one("#builder-keys", Static).update(keys)
        self.redraw()
        table.focus()

    def command(self) -> str:
        chosen = [(self.specs[i], self.values[i]) for i in sorted(self.values)]
        built = cs.build_command(self.entry.command, chosen, self.arguments)
        return f"scope run -- {built}" if self.through_scope else built

    def redraw(self) -> None:
        table = self.query_one("#builder-table", DataTable)
        columns = list(table.columns)
        for i, o in enumerate(self.specs):
            on = i in self.values
            table.update_cell(str(i), columns[0], Text("[x]" if on else "[ ]", style=f"bold {GREEN}" if on else GREY))
            value = self.values.get(i, "")
            table.update_cell(str(i), columns[2], Text((value if on else o.placeholder)[:24], style=YELLOW if on else GREY))
        t = Text()
        t.append("$ ", style=GREY)
        t.append(self.command(), style=f"bold {GREEN}")
        if not self.arguments:
            t.append("\n  no arguments yet: press a to add the target", style=GREY)
        self.query_one("#builder-preview", Static).update(t)

    def current(self) -> int | None:
        table = self.query_one("#builder-table", DataTable)
        if not table.row_count:
            return None
        return int(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)

    def ask_value(self, i: int) -> None:
        option = self.specs[i]

        def done(values: dict | None) -> None:
            if values is not None:
                self.values[i] = values["value"]
                self.redraw()

        self.app.push_screen(Form(f"Value for {option.flag}", [("value", option.placeholder or "value",
                                                              self.values.get(i, ""))]), done)

    def toggle(self, i: int) -> None:
        if i in self.values:
            del self.values[i]
            self.redraw()
        elif self.specs[i].takes_value:
            self.ask_value(i)
        else:
            self.values[i] = ""
            self.redraw()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        i = int(event.row_key.value)
        if self.specs[i].takes_value:
            self.ask_value(i)                    # Enter: set or change the value
        else:
            self.toggle(i)

    def on_key(self, event: events.Key) -> None:
        key = event.character if event.character and event.character.isprintable() else event.key
        if key in ("up", "down", "pageup", "pagedown", "home", "end", "enter", "tab", "shift+tab"):
            return                               # the table handles these
        event.stop()
        i = self.current()
        if key == " " and i is not None:
            self.toggle(i)
        elif key == "a":
            def done(values: dict | None) -> None:
                if values is not None:
                    self.arguments = values["arguments"]
                    self.redraw()

            self.app.push_screen(Form("Arguments", [("arguments", "Target, files and anything else that goes "
                                                     "after the options", self.arguments)]), done)
        elif key == "o":
            self.through_scope = not self.through_scope
            self.redraw()
        elif key == "y":
            self.app.copy_to_clipboard(self.command())
            self.app.notify(f"Copied: {self.command()}")
        elif key == "p":
            self.app.exit(("prompt", self.command()))
        elif key == "s":
            command = self.command()

            def done(values: dict | None) -> None:
                if values is not None:
                    cs.add(command, values["description"], self.entry.category.removeprefix(cs.TOOLS_PREFIX))
                    self.app.load_cheatsheet()
                    self.app.notify(f"Saved: {command}")

            self.app.push_screen(Form("Save this command", [("description", "What it does", "")]), done)
        elif key in ("escape", "q"):
            self.dismiss(None)


class Form(ModalScreen[dict | None]):
    """A few text fields. Enter submits, Esc cancels."""
    DEFAULT_CSS = """
    Form { align: center middle; }
    Form > Vertical { width: 84; height: auto; padding: 1 2; border: thick #2e7d32; background: #0f161d; }
    Form Label { color: #78909c; margin-top: 1; }
    Form .title { color: #69f0ae; text-style: bold; margin-top: 0; }
    Form .hint { color: #607d8b; }
    Form Input { border: round #1b3a24; background: #0b1016; }
    Form Input:focus { border: round #2e7d32; }
    """

    def __init__(self, title: str, fields: list[tuple[str, str, str]]) -> None:
        super().__init__()
        self.form_title, self.fields = title, fields

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.form_title, classes="title")
            for name, label, default in self.fields:
                yield Label(label)
                yield Input(value=default, id=f"field-{name}", select_on_focus=False)
            yield Label("Enter save    Esc cancel", classes="hint")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.dismiss({name: self.query_one(f"#field-{name}", Input).value.strip() for name, _, _ in self.fields})

    def on_key(self, event: events.Key) -> None:
        if event.key == "escape":
            event.stop()
            self.dismiss(None)


class Confirm(ModalScreen[bool]):
    DEFAULT_CSS = """
    Confirm { align: center middle; }
    Confirm > Vertical { width: 76; height: auto; padding: 1 2; border: thick #ff5252; background: #0f161d; }
    """

    def __init__(self, question: str) -> None:
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(Text.assemble((self.question + "\n\n", TEXT), ("y", f"bold {GREEN}"), (" yes    ", GREY),
                                       ("n / Esc", f"bold {GREEN}"), (" no", GREY)))

    def on_key(self, event: events.Key) -> None:
        event.stop()
        if event.key == "y":
            self.dismiss(True)
        elif event.key in ("n", "escape", "q"):
            self.dismiss(False)


# ---------- the app ----------

class Workdesk(App[tuple | None]):
    TITLE = "workdesk"
    ENABLE_COMMAND_PALETTE = False       # Ctrl-p is "to prompt" on the cheat sheet
    CSS = """
    Screen { background: #0b1016; layout: vertical; }
    #top { height: 1; background: #111a22; color: #b0bec5; padding: 0 1; }
    #keys { height: 1; background: #111a22; color: #607d8b; padding: 0 1; }
    TabbedContent { height: 1fr; }
    Tabs { background: #0f161d; }
    Tab { color: #78909c; }
    Tab.-active { color: #69f0ae; text-style: bold; }
    Underline > .underline--bar { color: #2e7d32; background: #1b3a24; }
    TabPane { padding: 0; }
    DataTable { height: 1fr; border: round #1b3a24; background: #0b1016;
                border-title-color: #69f0ae; border-title-style: bold; }
    DataTable:focus { border: round #2e7d32; }
    DataTable > .datatable--header { background: #111a22; color: #78909c; text-style: bold; }
    DataTable > .datatable--cursor { background: #163a22; }
    DataTable > .datatable--even-row { background: #0e151c; }
    .pane { border: round #1b3a24; background: #0f161d; padding: 0 1;
            border-title-color: #69f0ae; border-title-style: bold; }
    #scope-rules { width: 46; }
    #finding-detail { height: 12; }
    #health-view { height: 1fr; }
    #cheat-search { border: round #1b3a24; background: #0f161d; height: 3; }
    #cheat-search:focus { border: round #2e7d32; }
    .empty { color: #607d8b; padding: 1 2; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.finding_filter = "open"
        self.finding_text = ""
        self.health_data: dict | None = None
        self.quit_pressed_at = float("-inf")
        self.stay_in_content = False
        self.tool_rows: list = []
        self.snapshot = None
        self.tools_filter = "all"
        self.tools_text = ""
        self.scope_undo: tuple[Path, int, str] | None = None     # the last deleted scope line
        self.finding_undo: tuple | None = None                   # the last change to a finding
        self.cheat_undo: tuple[Path, int, str] | None = None     # the last deleted cheat sheet line

    # ── layout ────────────────────────────────────────────────────────────────
    def compose(self) -> ComposeResult:
        yield Static("", id="top")
        with TabbedContent(initial="projects"):
            with TabPane("1 Projects", id="projects"):
                yield Table(id="projects-table", cursor_type="row", zebra_stripes=True)
            with TabPane("2 Scope", id="scope"):
                with Horizontal():
                    yield Table(id="scope-rules", cursor_type="row", zebra_stripes=True)
                    yield Table(id="scope-log", cursor_type="row", zebra_stripes=True)
            with TabPane("3 Findings", id="findings"):
                yield Table(id="findings-table", cursor_type="row", zebra_stripes=True)
                with VerticalScroll(id="finding-detail", classes="pane"):
                    yield Static("", id="finding-text")
            with TabPane("4 Health", id="health"):
                with Pane(id="health-view", classes="pane"):
                    yield Static("loading…", id="health-text")
            with TabPane("5 Cheat sheet", id="cheatsheet"):
                yield Search(placeholder="search: just start typing", id="cheat-search", select_on_focus=False)
                yield Table(id="cheat-table", cursor_type="row", zebra_stripes=True)
            with TabPane("6 Tools", id="tools"):
                yield Table(id="tools-table", cursor_type="row", zebra_stripes=True)
        yield Static("", id="keys")

    def on_mount(self) -> None:
        self.query_one("#projects-table", DataTable).add_columns("", "PROJECT", "TARGET", "OPENED", "CLOSED",
                                                                 "OPEN FINDINGS", "DESCRIPTION")
        self.query_one("#tools-table", DataTable).add_columns("", "TOOL", "SOURCE", "VERSION", "CATEGORY",
                                                              "DESCRIPTION")
        self.query_one("#tools-table", DataTable).border_title = "tools · reading what is installed…"
        self.query_one("#scope-rules", DataTable).add_columns("", "RULE")
        self.query_one("#scope-log", DataTable).add_columns("TIME", "RESULT", "COMMAND")
        self.query_one("#findings-table", DataTable).add_columns("ID", "SEVERITY", "STATUS", "TARGET", "TITLE")
        self.query_one("#cheat-table", DataTable).add_columns("CATEGORY", "COMMAND", "DESCRIPTION")
        self.query_one("#finding-detail").border_title = "finding"
        self.query_one("#health-view").border_title = "machine health"
        self.reload()
        self.load_health()
        self.load_tools()
        self.focus_menu()
        self.watch(self.screen, "focused", lambda _widget: self.draw_keys())

    # ── state ─────────────────────────────────────────────────────────────────
    @property
    def tab(self) -> str:
        return self.query_one(TabbedContent).active

    def folder(self) -> Path | None:
        name = active_name()
        folder = projects_dir() / name
        return folder if name and folder.is_dir() else None

    def selected(self, table_id: str) -> str | None:
        table = self.query_one(table_id, DataTable)
        if not table.row_count:
            return None
        try:
            return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        except Exception:  # noqa: BLE001 - the table is being rebuilt
            return None

    def _fill(self, table_id: str, rows: list[tuple], title: str) -> None:
        """Rebuild a table, keeping the cursor on the same row key where possible."""
        table = self.query_one(table_id, DataTable)
        before = self.selected(table_id)
        table.clear()
        for key, *cells in rows:
            table.add_row(*cells, key=str(key))
        table.border_title = title
        keys = [str(r[0]) for r in rows]
        if before in keys:
            table.move_cursor(row=keys.index(before))

    # ── loading ───────────────────────────────────────────────────────────────
    def reload(self) -> None:
        self.load_projects()
        self.load_scope()
        self.load_findings()
        self.load_cheatsheet()
        self.draw_top()
        self.draw_keys()

    def draw_top(self) -> None:
        folder = self.folder()
        t = Text()
        t.append(" ▣ WORKDESK ", style=f"bold {GREEN}")
        t.append(f"  {socket.gethostname()}  ", style=TEXT)
        if folder:
            t.append(" project ", style=GREY)
            t.append(folder.name, style=f"bold {GREEN}")
            target = pj.read_meta(folder).get("target", "")
            if target:
                t.append("  target ", style=GREY)
                t.append(target, style=TEAL)
        else:
            t.append(" no active project", style=YELLOW)
        if self.health_data is not None:
            flat = [x for items in self.health_data.values() for x in items]
            problems = sum(level == hl.PROBLEM for level, _ in flat)
            warnings = sum(level == hl.WARN for level, _ in flat)
            t.append("   health ", style=GREY)
            if problems or warnings:
                t.append(f"✗ {problems} ", style=f"bold {RED}" if problems else GREY)
                t.append(f"! {warnings}", style=f"bold {YELLOW}" if warnings else GREY)
            else:
                t.append("✓ ok", style=GREEN)
        self.query_one("#top", Static).update(t)

    def draw_keys(self) -> None:
        t = Text()
        if self.on_menu:
            keys = (("← →", "choose tab"), ("↓", "go into the tab"), ("1-6", "tabs"), ("?", "help"), ("q q", "quit"))
        else:
            keys = (("↑", "back to menu"), *KEYS[self.tab], ("?", "help"), ("q q", "quit"))
        for key, label in keys:
            t.append(f" {key} ", style=f"bold {GREEN}")
            t.append(f"{label} ", style=GREY)
        self.query_one("#keys", Static).update(t)

    def load_projects(self) -> None:
        active = active_name()
        rows = []
        for name, meta in pj.projects():
            is_active = name == active
            rows.append((name, Text("▶" if is_active else "", style=f"bold {GREEN}"),
                         Text(name, style=f"bold {GREEN}" if is_active else TEXT),
                         Text(meta.get("target", ""), style=TEAL), Text(meta.get("opened", ""), style=GREY),
                         Text(meta.get("closed", ""), style=YELLOW),
                         Text(open_count(projects_dir() / name), style=TEXT),
                         Text(meta.get("description", ""), style=GREY)))
        self._fill("#projects-table", rows, f"projects in {projects_dir()} · {len(rows)}"
                   + ("" if rows else " · press n to create the first one"))

    def load_scope(self) -> None:
        folder = self.folder()
        if folder is None:
            self._fill("#scope-rules", [], "scope · no active project")
            self._fill("#scope-log", [], "run log")
            return
        rules = [(index, Text("✗" if excluded else "✓", style=RED if excluded else GREEN),
                  Text(value + ("  (excluded)" if excluded else ""), style=GREY if excluded else TEXT))
                 for index, excluded, value in scope_entries(folder / "scope.txt")]
        self._fill("#scope-rules", rules, f"scope of {folder.name} · {len(rules)}"
                   + ("" if rules else " · empty: nothing is allowed"))
        log = []
        for i, entry in enumerate(read_log(folder / "log.jsonl")):
            refused = entry.get("outcome") == "refused"
            result = Text("refused", style=RED) if refused else Text(f"exit {entry.get('exit_code', '?')}", style=GREEN)
            log.append((i, Text(str(entry.get("time", ""))[:19].replace("T", " "), style=GREY), result,
                        Text(str(entry.get("command", "")), style=TEXT)))
        self._fill("#scope-log", log, f"run log · {len(log)}")

    def finding_rows(self) -> list:
        folder = self.folder()
        if folder is None or not (folder / "findings.db").exists():
            return []
        db = fd.open_db(folder / "findings.db")
        try:
            status = self.finding_filter if self.finding_filter in fd.STATUSES else ""
            return fd.search(db, status=status, text=self.finding_text,
                             include_closed=self.finding_filter != "open")
        finally:
            db.close()

    def load_findings(self) -> None:
        folder = self.folder()
        rows = [(r["id"], Text(str(r["id"]), style=GREY),
                 Text(r["severity"], style=SEVERITY_STYLE[r["severity"]]),
                 Text(r["status"], style=GREY if r["status"] in ("false-positive", "fixed") else TEXT),
                 Text(r["target"][:44], style=TEAL), Text(r["title"][:90], style=TEXT))
                for r in self.finding_rows()]
        title = "findings · no active project" if folder is None else \
            f"findings of {folder.name} · {len(rows)} · filter: {self.finding_filter}" + (
                f" · search: {self.finding_text}" if self.finding_text else "") + (
                "" if rows or self.finding_filter != "open" else " · press i to import tool output")
        self._fill("#findings-table", rows, title)
        self.draw_finding()

    def draw_finding(self) -> None:
        finding_id = self.selected("#findings-table")
        row = next((r for r in self.finding_rows() if str(r["id"]) == finding_id), None)
        view = self.query_one("#finding-text", Static)
        if row is None:
            view.update(Text("no finding selected", style=GREY))
            return
        t = Text()
        t.append(f"{row['id']}. {row['title']}\n", style=f"bold {TEXT}")
        t.append(row["severity"], style=SEVERITY_STYLE[row["severity"]])
        t.append(f"  ·  {row['status']}  ·  {row['target']}  ·  {row['tool']} ({row['ref']})\n", style=GREY)
        t.append(f"seen {row['first_seen'][:10]} … {row['last_seen'][:10]}\n", style=GREY)
        if row["note"]:
            t.append(f"note: {row['note']}\n", style=YELLOW)
        files = self.finding_files(row["id"])
        if files:
            t.append("attached: " + ", ".join(files) + "\n", style=TEAL)
        if row["description"]:
            t.append(f"\n{row['description']}\n", style=TEXT)
        if row["evidence"]:
            t.append(f"\n{row['evidence']}\n", style=TEAL)
        view.update(t)

    def finding_files(self, finding_id: int) -> list[str]:
        folder = self.folder()
        if folder is None or not (folder / "findings.db").exists():
            return []
        db = fd.open_db(folder / "findings.db")
        try:
            return fd.attachments(db).get(finding_id, [])
        finally:
            db.close()

    def cheat_rows(self) -> list:
        words = self.query_one("#cheat-search", Input).value.split()
        return cs.search(cs.load(), words)

    def load_cheatsheet(self) -> None:
        entries = self.cheat_rows()
        rows = [(e.number, Text(e.category, style=TEAL), Text(e.command, style=TEXT),
                 Text(e.description, style=GREY)) for e in entries]
        tools = sum(e.line == cs.TOOL for e in entries)
        ready = sum(e.line == cs.RECIPE for e in entries)
        self._fill("#cheat-table", rows, f"cheat sheet · {len(rows) - tools - ready} own · {tools} installed "
                                         f"{'tool' if tools == 1 else 'tools'} · {ready} ready "
                                         f"{'command' if ready == 1 else 'commands'} for them")

    @work(thread=True, exclusive=True, group="health")
    def load_health(self) -> None:
        data = hl.collect()
        self.call_from_thread(self.show_health, data)

    def show_health(self, data: dict) -> None:
        self.health_data = data
        diff = hl.changes(data)
        hl.record(data)
        t = Text()
        if diff is not None:
            since, new, gone = diff
            t.append(f"\nSince {since}\n", style=f"bold {TEXT}")
            for text in new:
                t.append("  + ", style=f"bold {YELLOW}")
                t.append(f"new: {text}\n", style=TEXT)
            for text in gone:
                t.append("  - ", style=GREEN)
                t.append(f"gone: {text}\n", style=TEXT)
            if not new and not gone:
                t.append("  · no changes\n", style=GREY)
        for title, items in data.items():
            t.append(f"\n{title}\n", style=f"bold {TEXT}")
            for level, text in items:
                mark, style = LEVEL_STYLE[level]
                t.append(f"  {mark} ", style=style)
                t.append(f"{text}\n", style=GREY if level == hl.INFO else TEXT)
        t.append(f"\nchecked {dt.datetime.now():%H:%M:%S} · r to refresh\n", style=GREY)
        self.query_one("#health-text", Static).update(t)
        self.draw_top()

    # ── tools (the repository catalog) ────────────────────────────────────────
    @work(thread=True, exclusive=True, group="tools")
    def load_tools(self) -> None:
        rows, snapshot = tools_snapshot()
        self.call_from_thread(self.show_tools, rows, snapshot)

    def show_tools(self, rows: list, snapshot) -> None:
        self.tool_rows, self.snapshot = rows, snapshot
        self.draw_tools()
        self.load_cheatsheet()                 # its tool list follows what is installed

    def draw_tools(self) -> None:
        shown = rd.filter_rows(self.tool_rows, self.tools_text, self.tools_filter)
        rows = []
        for r in shown:
            if r.protected and r.installed:
                mark = Text("■", style=RED)
            elif r.installed:
                mark = Text("●", style=f"bold {GREEN}")
            elif r.tool and r.tool.recommended:
                mark = Text("★", style=f"bold {YELLOW}")
            else:
                mark = Text("○", style=GREY)
            source = Text(r.source, style=TEAL) if r.installed else Text(r.tool.method if r.tool else "", style=GREY)
            version = Text(f"↑ {r.newer}"[:16], style=YELLOW) if r.newer else Text(r.version[:16] or "-", style=GREY)
            rows.append((r.key, mark, Text(r.name, style=f"bold {TEXT}" if r.installed else GREY), source, version,
                         Text(r.category[:22], style=GREY),
                         Text(r.description[:80], style=TEXT if r.installed else GREY)))
        installed = sum(r.installed for r in shown)
        self._fill("#tools-table", rows, f"tools · {len(rows)} · installed {installed} · filter: {self.tools_filter}"
                   + (f" · search: {self.tools_text}" if self.tools_text else ""))

    def confirm_plan(self, plan) -> None:
        def after(yes: bool | None) -> None:
            if yes and plan.allowed:
                self.push_screen(Execution(plan, tools_runner), lambda _code: self.load_tools())

        self.push_screen(PlanConfirm(plan), after)

    @work(thread=True, exclusive=True, group="plan")
    def plan_removal(self, row) -> None:
        plan = ra.remove_plan(row, self.snapshot)          # the apt simulation takes about a second
        self.call_from_thread(self.confirm_plan, plan)

    def keys_tools(self, key: str) -> None:
        if key == "f":
            self.tools_filter = TOOL_FILTERS[(TOOL_FILTERS.index(self.tools_filter) + 1) % len(TOOL_FILTERS)]
            self.draw_tools()
            return
        if key == "/":
            def done(values: dict | None) -> None:
                if values is not None:
                    self.tools_text = values["text"]
                    self.draw_tools()

            self.push_screen(Form("Search tools", [("text", "Text in name, description, category or package "
                                                    "(empty = all)", self.tools_text)]), done)
            return
        if self.snapshot is None:
            return
        if key == "U":
            self.confirm_plan(ra.upgrade_all_plan(self.tool_rows, self.snapshot))
            return
        selected = self.selected("#tools-table")
        row = next((r for r in self.tool_rows if r.key == selected), None)
        if row is None:
            return
        if key == "i":
            if row.installed:
                self.notify(f"{row.name} is already installed ({row.source}).")
            elif row.tool is not None:
                self.confirm_plan(ra.install_plan(row.tool))
        elif key == "u":
            if row.installed:
                self.confirm_plan(ra.upgrade_plan(row, self.snapshot))
            else:
                self.notify(f"{row.name} is not installed; i installs it.")
        elif key == "d":
            self.plan_removal(row)

    # ── events ────────────────────────────────────────────────────────────────
    @property
    def on_menu(self) -> bool:
        """True while the focus is on the tab bar rather than inside a tab."""
        return isinstance(self.focused, Tabs)

    def focus_menu(self) -> None:
        self.query_one(TabbedContent).query_one(Tabs).focus()

    def focus_content(self) -> None:
        target = {"projects": "#projects-table", "scope": "#scope-rules", "findings": "#findings-table",
                  "health": "#health-view", "cheatsheet": "#cheat-table", "tools": "#tools-table"}[self.tab]
        self.query_one(target).focus()

    def go(self, tab: str) -> None:
        """Switch tab, staying on the menu or inside the content, whichever the focus was on."""
        self.stay_in_content = not self.on_menu
        if self.tab == tab:
            self.stay_in_content = False
            return
        self.query_one(TabbedContent).active = tab

    def on_tabbed_content_tab_activated(self, _event: TabbedContent.TabActivated) -> None:
        # Only pull the focus along when it was inside the old tab. Otherwise leave it alone: it is
        # on the bar already, or the user has pressed Down in the meantime.
        if self.stay_in_content:
            self.focus_content()
        self.stay_in_content = False
        self.draw_keys()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "findings-table":
            self.draw_finding()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        key = event.row_key.value
        if event.data_table.id == "projects-table" and key:
            self.set_active(key)
        elif event.data_table.id == "cheat-table" and key:
            self.open_cheat_entry()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "cheat-search":
            self.load_cheatsheet()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "cheat-search":
            self.open_cheat_entry()

    def open_cheat_entry(self) -> None:
        number = self.selected("#cheat-table")
        entry = next((e for e in cs.load() if str(e.number) == number), None)
        if entry:
            self.push_screen(Details(entry))

    def search_key(self, key: str) -> bool:
        """Keys pressed in the search field that act on the list below it. True if handled."""
        table = self.query_one("#cheat-table", DataTable)
        if key == "up" and table.cursor_row <= 0:
            self.focus_menu()
        elif key in ("up", "down", "pageup", "pagedown"):
            {"up": table.action_cursor_up, "down": table.action_cursor_down,
             "pageup": table.action_page_up, "pagedown": table.action_page_down}[key]()
        else:
            self.keys_cheatsheet(key)
        return True

    def on_key(self, event: events.Key) -> None:
        if len(self.screen_stack) > 1:
            return
        if isinstance(self.focused, Input):
            if event.key == "escape":
                self.focused.value = ""
                self.query_one("#cheat-table", DataTable).focus()
            return
        key = event.character if event.character and event.character.isprintable() else event.key
        if self.tab == "cheatsheet" and not self.on_menu:
            # inside the cheat sheet, typing searches: letters go straight to the search field
            search = self.query_one("#cheat-search", Input)
            # A search starts with a letter. Once one is under way every printable key belongs to it,
            # including spaces and digits typed faster than the focus moves into the field.
            if len(key) == 1 and (key.isalpha() or key in "/-_." or (search.value and key.isprintable() and key != "+")):
                search.focus()
                if key != "/":
                    search.value += key
                    search.cursor_position = len(search.value)
                event.stop()
                return
            if key == "backspace" and search.value:
                search.value = search.value[:-1]
                event.stop()
                return
            if key == "escape" and search.value:
                search.value = ""
                event.stop()
                return
        if key in "123456" and len(key) == 1:
            self.go(TABS[int(key) - 1])
        elif key == "q":
            now = clock()
            if now - self.quit_pressed_at <= QUIT_WINDOW:
                self.exit(None)
            else:
                self.quit_pressed_at = now
                self.notify("Press q again to quit.", title="workdesk", timeout=QUIT_WINDOW)
        elif key == "?":
            self.push_screen(Help())
        elif key == "r":
            self.reload()
            self.load_health()
            self.load_tools()
            self.notify("Reloaded.", title="workdesk")
        elif self.on_menu:
            if key in ("down", "enter"):
                self.focus_content()
            else:
                return                      # left and right are handled by the tab bar itself
        else:
            handler = getattr(self, f"keys_{self.tab}", None)
            if handler:
                handler(key)
            return
        event.stop()

    # ── projects ──────────────────────────────────────────────────────────────
    def set_active(self, name: str) -> None:
        try:
            pj.activate(name)
        except SystemExit as e:
            self.notify(str(e), severity="error")
            return
        os.environ["PROJECT"] = name          # an inherited PROJECT would otherwise win over the choice
        self.finding_text = ""
        self.reload()
        self.notify(f"Active project: {name}", title="workdesk")

    def keys_projects(self, key: str) -> None:
        name = self.selected("#projects-table")
        if key == "n":
            def done(values: dict | None) -> None:
                if not values or not values["name"]:
                    return
                try:
                    pj.create(values["name"], values["target"], values["description"])
                except SystemExit as e:
                    self.notify(str(e), severity="error")
                    return
                self.set_active(values["name"])

            self.push_screen(Form("New project", [("name", "Name (letters, digits, . - _)", ""),
                                                  ("target", "Main target: domain or IP (optional)", ""),
                                                  ("description", "Description (optional)", "")]), done)
        elif key == "z" and name:
            folder = projects_dir() / name
            if pj.read_meta(folder).get("closed"):
                pj.reopen(name)
                self.reload()
                self.notify(f"Reopened: {name}")
                return

            target = pj.archive(name)              # nothing is deleted, and z again reopens it
            os.environ.pop("PROJECT", None)
            self.reload()
            self.notify(f"Archived to {target} and marked closed. The folder is unchanged; z reopens it.", timeout=10)

    # ── scope ─────────────────────────────────────────────────────────────────
    def keys_scope(self, key: str) -> None:
        folder = self.folder()
        if folder is None:
            self.notify("No active project. Pick one on the Projects tab.", severity="warning")
            return
        path = folder / "scope.txt"
        table = self.query_one("#scope-rules", DataTable)

        def report(target: str) -> None:
            try:
                ok, reason = sc.check(target, sc.parse(path.read_text() if path.exists() else ""))
            except ValueError as e:
                self.notify(str(e), severity="error")
                return
            self.notify(f"{target}: {'IN SCOPE' if ok else 'OUT OF SCOPE'} ({reason})", title="scope",
                        severity="information" if ok else "error", timeout=8)

        # keys that ask for a new value
        if key in ("a", "X"):
            excluded = key == "X"

            def done(values: dict | None) -> None:
                added = []
                for item in (values or {}).get("value", "").replace(",", " ").split():
                    try:
                        added.append(scope_add(path, item, excluded))
                    except ValueError as e:
                        self.notify(str(e), severity="error")
                if added:
                    self.load_scope()
                    self.notify(("Excluded: " if excluded else "Added: ") + ", ".join(added))

            self.push_screen(Form("Exclude from scope" if excluded else "Add to scope",
                                  [("value", "Domain, *.domain, IP or range (several separated by spaces)", "")]), done)
            return
        if key == "C":
            def done(values: dict | None) -> None:
                if (values or {}).get("value"):
                    report(values["value"])

            self.push_screen(Form("Check a target", [("value", "URL, host, IP or range", "")]), done)
            return
        if key == "u":
            if self.scope_undo is None or self.scope_undo[0] != path:
                self.notify("Nothing to undo.")
                return
            _, index, line = self.scope_undo
            scope_restore(path, index, line)
            self.scope_undo = None
            self.load_scope()
            self.notify(f"Restored: {line.strip()}")
            return

        # keys that act at once on the selected entry
        line = self.selected("#scope-rules")
        entry = next(((i, e, v) for i, e, v in scope_entries(path) if str(i) == line), None)
        if entry is None:
            if key in ("x", "d", "c"):
                self.notify("No scope entry selected; a adds one.")
            return
        index, excluded, value = entry
        if key == "x":
            now_excluded = scope_toggle(path, index)
            self.load_scope()
            self.notify(f"{value}: now {'EXCLUDED' if now_excluded else 'allowed'}")
        elif key == "d":
            row = table.cursor_row
            self.scope_undo = (path, index, scope_delete(path, index))
            self.load_scope()
            if table.row_count:
                table.move_cursor(row=min(row, table.row_count - 1))
            self.notify(f"Deleted: {value}   (u brings it back)")
        elif key == "c":
            report(value)

    # ── findings ──────────────────────────────────────────────────────────────
    def _reload_findings_in_place(self) -> None:
        """Redraw after a change, keeping the cursor where it was even if the row left the list."""
        table = self.query_one("#findings-table", DataTable)
        row, selected = table.cursor_row, self.selected("#findings-table")
        self.load_findings()
        if table.row_count and self.selected("#findings-table") != selected:
            table.move_cursor(row=min(row, table.row_count - 1))
            self.draw_finding()
        self.load_projects()

    def _update_finding(self, finding_id: str, column: str, value: str, remember: bool = True) -> None:
        folder = self.folder()
        if folder is None or column not in ("status", "severity", "note"):
            return
        db = fd.open_db(folder / "findings.db")
        try:
            old = db.execute(f"SELECT {column} FROM finding WHERE id=?", (int(finding_id),)).fetchone()
            if old is None:
                return
            db.execute(f"UPDATE finding SET {column}=? WHERE id=?", (value, int(finding_id)))
            db.commit()
        finally:
            db.close()
        if remember:
            self.finding_undo = ("update", folder, finding_id, column, old[0])
        self._reload_findings_in_place()

    def _delete_finding(self, finding_id: str) -> None:
        folder = self.folder()
        db = fd.open_db(folder / "findings.db")
        try:
            saved = fd.delete(db, int(finding_id))
        except ValueError:
            return
        finally:
            db.close()
        self.finding_undo = ("delete", folder, saved)
        self._reload_findings_in_place()
        self.notify(f"Deleted finding {finding_id}: {saved['finding']['title'][:60]}   (u brings it back)")

    def _undo_finding(self) -> None:
        undo, folder = self.finding_undo, self.folder()
        if undo is None or folder is None or undo[1] != folder:
            self.notify("Nothing to undo.")
            return
        self.finding_undo = None
        if undo[0] == "update":
            _, _, finding_id, column, old = undo
            self._update_finding(finding_id, column, old, remember=False)
            self.notify(f"Finding {finding_id}: {column} back to {old or 'empty'}")
        else:
            db = fd.open_db(folder / "findings.db")
            try:
                fd.restore(db, undo[2])
            finally:
                db.close()
            self._reload_findings_in_place()
            self.notify(f"Restored finding {undo[2]['finding']['id']}")

    def keys_findings(self, key: str) -> None:
        folder = self.folder()
        if folder is None:
            self.notify("No active project. Pick one on the Projects tab.", severity="warning")
            return
        finding_id = self.selected("#findings-table")
        row = next((r for r in self.finding_rows() if str(r["id"]) == finding_id), None)
        if key == "f":
            self.finding_filter = FINDING_FILTERS[(FINDING_FILTERS.index(self.finding_filter) + 1) % len(FINDING_FILTERS)]
            self.load_findings()
        elif key == "/":
            def done(values: dict | None) -> None:
                if values is not None:
                    self.finding_text = values["text"]
                    self.load_findings()

            self.push_screen(Form("Search findings", [("text", "Text in title, target or description (empty = all)",
                                                       self.finding_text)]), done)
        elif key == "i":
            def done(values: dict | None) -> None:
                name = (values or {}).get("file", "")
                if not name:
                    return
                file = Path(name).expanduser()
                file = file if file.is_absolute() else folder / file
                try:
                    tool, items = fd.read(file.read_text(errors="replace"))
                except Exception as e:  # noqa: BLE001 - unreadable file or unknown format
                    self.notify(f"{file.name}: {e}", severity="error", timeout=8)
                    return
                db = fd.open_db(folder / "findings.db")
                try:
                    new, known = fd.save(db, items)
                finally:
                    db.close()
                self.load_findings()
                self.load_projects()
                self.notify(f"{file.name}: {tool}, {new} new, {known} already known")
                warning = fd.scope_warning(items, folder)
                if warning:
                    self.notify(warning, title="scope", severity="warning", timeout=15)

            self.push_screen(Form("Import tool output", [("file", f"File (relative to {folder}): nuclei, httpx, "
                                                          "nikto JSON or nmap XML", "scans/")]), done)
        elif key == "w":
            date = dt.date.today().isoformat()
            (folder / "report").mkdir(exist_ok=True)
            db = fd.open_db(folder / "findings.db")
            try:
                rows = fd.search(db, include_closed=False)
                for ext in ("md", "html"):
                    output = folder / "report" / f"findings-{date}.{ext}"
                    output.write_text(fd.write_report(db, rows, folder, ext, date, output))
            finally:
                db.close()
            self.notify(f"Report with {len(rows)} findings written to {folder / 'report'} (md and html)", timeout=8)
        elif key == "u":
            self._undo_finding()
        elif row is None:
            if key in (*STATUS_KEYS, "[", "]", "d", "e", "t"):
                self.notify("No finding selected.")
        elif key in STATUS_KEYS:
            self._update_finding(finding_id, "status", STATUS_KEYS[key])
        elif key == "d":
            self._delete_finding(finding_id)
        elif key in ("[", "]"):
            i = fd.SEVERITIES.index(row["severity"]) + (1 if key == "[" else -1)
            if 0 <= i < len(fd.SEVERITIES):
                self._update_finding(finding_id, "severity", fd.SEVERITIES[i])
        elif key == "t":
            def done(values: dict | None) -> None:
                name = (values or {}).get("file", "").strip()
                if not name:
                    return
                db = fd.open_db(folder / "findings.db")
                try:
                    stored = fd.attach(db, folder, int(finding_id), name)
                except ValueError as e:
                    self.notify(str(e), severity="error", timeout=8)
                    return
                finally:
                    db.close()
                self.draw_finding()
                self.notify(f"Attached to finding {finding_id}: {stored}")

            self.push_screen(Form(f"Attach evidence to finding {finding_id}",
                                  [("file", f"File (relative to {folder}, or a full path; copied into evidence/)",
                                    "evidence/")]), done)
        elif key == "e":
            def done(values: dict | None) -> None:
                if values is not None:
                    self._update_finding(finding_id, "note", values["note"])

            self.push_screen(Form(f"Note on finding {finding_id}", [("note", "Note", row["note"] or "")]), done)

    # ── health ────────────────────────────────────────────────────────────────
    def keys_health(self, _key: str) -> None:
        return

    # ── cheat sheet ───────────────────────────────────────────────────────────
    def keys_cheatsheet(self, key: str) -> None:
        number = self.selected("#cheat-table")
        entry = next((e for e in cs.load() if str(e.number) == number), None)
        if key == "+":
            def done(values: dict | None) -> None:
                if values and values["command"]:
                    cs.add(values["command"], values["description"], values["category"] or cs.DEFAULT_CATEGORY)
                    self.load_cheatsheet()
                    self.notify("Added to the cheat sheet.")

            self.push_screen(Form("Add a command", [("command", "Command", ""), ("description", "Description", ""),
                                                    ("category", "Category", entry.category if entry else "")]), done)
        elif key == "ctrl+r":
            if self.cheat_undo is None or self.cheat_undo[0] != cs.file_path():
                self.notify("Nothing to restore.")
                return
            path, index, line = self.cheat_undo
            scope_restore(path, index, line)       # same job: put one line back where it was
            self.cheat_undo = None
            self.load_cheatsheet()
            self.notify(f"Restored: {line.strip()}")
        elif entry is None:
            return
        elif key == "ctrl+p":
            self.exit(("prompt", entry.command))
        elif key == "ctrl+y":
            self.copy_to_clipboard(entry.command)
            self.notify(f"Copied: {entry.command}")
        elif key == "delete":
            if entry.line < 0:
                self.notify("This entry is generated from the repository catalog and recipes.toml; it disappears "
                            "when the tool is uninstalled.", severity="warning", timeout=6)
                return

            table = self.query_one("#cheat-table", DataTable)
            row = table.cursor_row
            line = cs.file_path().read_text().splitlines()[entry.line]
            cs.remove(entry.number)
            self.cheat_undo = (cs.file_path(), entry.line, line)
            self.load_cheatsheet()
            if table.row_count:
                table.move_cursor(row=min(row, table.row_count - 1))
            self.notify(f"Deleted: {entry.command}   (Ctrl-r brings it back)")


def hand_over(command: str) -> None:
    """Give a command chosen in the dashboard to the shell.

    The zsh function from `cheatsheet zsh` sets WORKDESK_PROMPT_FILE and puts what is written there on
    the next prompt. Without it the command is only printed.
    """
    target = os.environ.get("WORKDESK_PROMPT_FILE")
    if target:
        Path(target).write_text(command)
        return
    print(command)
    print("workdesk: this terminal has not loaded the shell helper, so the command is only printed.\n"
          "          Run this once here (new terminals load it by themselves):   source ~/.zshrc",
          file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("-h", "--help"):
        print("workdesk: full-screen dashboard over project, scope, findings, health and cheatsheet.\n"
              "Run it without arguments. Keys: 1-6 tabs, ? help, q twice to quit.")
        return 0
    result = Workdesk().run()
    if result and result[0] == "prompt":
        hand_over(result[1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
