"""Terminal interface: categories on the left, tools in the middle, details at the bottom."""
from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable, Callable

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from .actions import (command_text, install_plan, remove_plan, run_async, simulate_apt,
                      upgrade_all_plan, upgrade_plan)
from .catalog import categories, load
from .detect import SYSTEM_GROUPS, SYSTEM_LABELS, catalog_rows, filter_rows, inventory
from .model import Plan, Row, Snapshot, Tool
from .system import take_snapshot

GREEN, DARK, GREY, TEXT, YELLOW, RED, TEAL = (
    "#69f0ae", "#2e7d32", "#607d8b", "#cfd8dc", "#ffd54f", "#ff5252", "#4db6ac")
STATES = ("all", "installed", "missing", "recommended", "upgradable")

def _pairs(*items: tuple[str, str], width: int = 44) -> str:
    """Two 'key description' columns per line, aligned regardless of the markup."""
    lines = []
    for i in range(0, len(items), 2):
        cells = []
        for key, description in items[i:i + 2]:
            cells.append(f"  [b]{key}[/]" + " " * (10 - len(key)) + description.ljust(width - 12))
        lines.append("".join(cells).rstrip())
    return "\n".join(lines)


HELP = f"""[b {GREEN}]KEYS[/]
{_pairs(("↑ ↓", "move through the list"), ("Tab", "switch between views ↔ tools"),
        ("/", "search (name, description, package)"), ("Esc", "clear the search"),
        ("i", "install the selected tool"), ("d", "remove the selected tool"),
        ("u", "upgrade the selected tool"), ("U", "upgrade all (apt, pipx, uv)"),
        ("r", "re-read the machine state"), ("q", "quit"),
        ("f", "filter: all → installed → missing → recommended → upgradable"))}

[b {GREEN}]MARKS[/]
  [b {GREEN}]●[/] installed   [{GREY}]○[/] not installed   [b {YELLOW}]★[/] recommended   [{YELLOW}]↑[/] newer version available (apt)   [{RED}]■[/] protected (not removed here)

[b {GREEN}]SOURCE[/]  where the tool was installed from, and so how it is removed
{_pairs(("apt", "Ubuntu package"), ("pipx, uv", "Python tool in its own environment"),
        ("snap", "snap package"), ("gem", "Ruby gem"),
        ("go", "file in ~/go/bin"), ("binary", "file in /usr/local/bin"),
        ("opt", "set up by hand in /opt (removed by hand)"))}

[b {GREEN}]CATALOG AND SYSTEM[/]
  CATALOG is the list of tools we keep track of: what you have and what is worth adding.
  SYSTEM shows everything installed on the machine from each source, including outside the catalog.

Before every install, upgrade and removal you see the exact command and have to confirm it.
For apt, removal first checks what else would go; packages the system depends on are blocked.
The catalog is edited in the file [b]src/repository/catalog.toml[/]."""


def _truncate(text: str, width: int) -> str:
    return text if len(text) <= width else text[:max(1, width - 1)] + "…"


class Help(ModalScreen[None]):
    DEFAULT_CSS = """
    Help { align: center middle; }
    Help > VerticalScroll { width: 96; height: auto; max-height: 90%; padding: 1 2;
                            border: thick #2e7d32; background: #0f161d; }
    """

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Static(Text.from_markup(HELP))

    def on_key(self, event: events.Key) -> None:
        event.stop()
        self.dismiss(None)


class Confirm(ModalScreen[bool]):
    """Shows the plan. If it is allowed, asks for confirmation; otherwise just explains why not."""
    DEFAULT_CSS = """
    Confirm { align: center middle; }
    Confirm > Vertical { width: 92; height: auto; max-height: 80%; padding: 1 2;
                         border: thick #2e7d32; background: #0f161d; }
    Confirm.-blocked > Vertical { border: thick #ff5252; }
    """

    def __init__(self, plan: Plan) -> None:
        super().__init__()
        self.plan = plan
        if not plan.allowed:
            self.add_class("-blocked")

    def compose(self) -> ComposeResult:
        t = Text()
        t.append(self.plan.title + "\n", style=f"bold {GREEN if self.plan.allowed else RED}")
        for w in self.plan.warnings:
            t.append(f"\n! {w}", style=YELLOW)
        if self.plan.blocker:
            t.append(f"\n{self.plan.blocker}", style=TEXT)
            t.append("\n\nany key to go back", style=GREY)
        else:
            t.append("\n")
            for argv in self.plan.commands:
                t.append(f"\n$ {command_text(argv)}", style=f"bold {TEXT}")
            t.append("\n\n")
            t.append("y", style=f"bold {GREEN}")
            t.append(" run     ", style=GREY)
            t.append("n / Esc", style=f"bold {TEXT}")
            t.append(" cancel", style=GREY)
        with Vertical():
            yield Static(t)

    def on_key(self, event: events.Key) -> None:
        event.stop()
        if not self.plan.allowed:
            self.dismiss(False)
        elif event.key == "y":
            self.dismiss(True)
        elif event.key in ("n", "escape", "q"):
            self.dismiss(False)


class Execution(ModalScreen[int]):
    """Runs the plan and shows the command output live."""
    DEFAULT_CSS = """
    Execution { align: center middle; }
    Execution > Vertical { width: 90%; height: 80%; border: thick #2e7d32; background: #0b1016; }
    #run-title { height: 1; padding: 0 1; background: #111a22; color: #69f0ae; text-style: bold; }
    #run-log { height: 1fr; padding: 0 1; background: #0b1016; }
    #run-status { height: 1; padding: 0 1; background: #111a22; color: #607d8b; }
    """

    def __init__(self, plan: Plan,
                 executor: Callable[[Plan, Callable[[str], None]], Awaitable[int]]) -> None:
        super().__init__()
        self.plan, self.executor = plan, executor
        self.exit_code: int | None = None

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(self.plan.title, id="run-title")
            yield RichLog(id="run-log", wrap=True, markup=False, highlight=False)
            yield Static("running…", id="run-status")

    def on_mount(self) -> None:
        self.run_worker(self._execute(), exclusive=True)

    async def _execute(self) -> None:
        log = self.query_one("#run-log", RichLog)

        def emit(line: str) -> None:
            log.write(Text(line, style=f"bold {GREEN}" if line.startswith("$ ") else TEXT))

        try:
            self.exit_code = await self.executor(self.plan, emit)
        except Exception as e:  # noqa: BLE001 - an executor error must not crash the interface
            emit(f"error: {e}")
            self.exit_code = 1
        status = self.query_one("#run-status", Static)
        if self.exit_code == 0:
            status.update(Text("done  ·  Enter to go back", style=f"bold {GREEN}"))
        else:
            status.update(Text(f"failed (exit code {self.exit_code})  ·  Enter to go back",
                               style=f"bold {RED}"))

    def on_key(self, event: events.Key) -> None:
        if self.exit_code is not None and event.key in ("enter", "escape", "q"):
            event.stop()
            self.dismiss(self.exit_code)


class Repository(App[None]):
    TITLE = "repository"
    CSS = """
    Screen { background: #0b1016; layout: vertical; }
    #top { height: 1; background: #111a22; color: #b0bec5; padding: 0 1; }
    #middle { height: 1fr; }
    #groups { width: 40; height: 1fr; border: round #1b3a24; background: #0f161d; padding: 0 1;
              border-title-color: #69f0ae; border-title-style: bold; scrollbar-size-vertical: 1; }
    #groups:focus { border: round #2e7d32; }
    #groups > .option-list--option-highlighted { background: #163a22; color: #e8f5e9; }
    #groups > .option-list--option-disabled { color: #4db6ac; text-style: bold; }
    #right { width: 1fr; }
    #table { height: 1fr; border: round #1b3a24; background: #0b1016;
             border-title-color: #69f0ae; border-title-style: bold; }
    #table:focus { border: round #2e7d32; }
    #table > .datatable--header { background: #111a22; color: #78909c; text-style: bold; }
    #table > .datatable--cursor { background: #163a22; }
    #table > .datatable--even-row { background: #0e151c; }
    #detail { height: 10; border: round #1b3a24; background: #0f161d; padding: 0 1;
              border-title-color: #69f0ae; border-title-style: bold; }
    #filter { display: none; height: 3; border: round #2e7d32; background: #0f161d; }
    #filter.-visible { display: block; }
    #keys { height: 1; background: #111a22; color: #607d8b; padding: 0 1; }
    """
    BINDINGS = [
        Binding("q", "quit", "quit"),
        Binding("slash", "search", "search"),
        Binding("f", "cycle_filter", "filter"),
        Binding("i", "install", "install"),
        Binding("d", "uninstall", "remove"),
        Binding("u", "upgrade", "upgrade"),
        Binding("U", "upgrade_all", "upgrade all"),
        Binding("r", "reload", "refresh"),
        Binding("question_mark", "show_help", "help"),
        Binding("escape", "clear_search", "clear", show=False),
    ]

    def __init__(self, tools: list[Tool] | None = None,
                 snapshotter: Callable[[list[Tool]], Snapshot] = take_snapshot,
                 executor: Callable[[Plan, Callable[[str], None]], Awaitable[int]] = run_async,
                 simulate: Callable[[str], list[str]] = simulate_apt) -> None:
        super().__init__()
        self.tools = load() if tools is None else tools
        self.snapshotter, self.executor, self.simulate = snapshotter, executor, simulate
        self.snapshot: Snapshot | None = None
        self.catalog: list[Row] = []
        self.view = "c:*"                    # c:* | c:<category> | s:<group>
        self.search_text = ""
        self.state = "all"
        self.shown: dict[str, Row] = {}

    # ── layout ────────────────────────────────────────────────────────────────
    def compose(self) -> ComposeResult:
        yield Static("", id="top")
        with Horizontal(id="middle"):
            yield OptionList(id="groups")
            with Vertical(id="right"):
                yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
                yield Static("", id="detail")
        yield Input(placeholder="search… (Enter to confirm, Esc to clear)", id="filter")
        yield Static("", id="keys")

    def on_mount(self) -> None:
        self.query_one("#groups").border_title = "VIEW"
        self.query_one("#detail").border_title = "DETAILS"
        t = self.query_one("#table", DataTable)
        t.add_column(" ", key="mark", width=2)
        t.add_column("NAME", key="name", width=24)
        t.add_column("SOURCE", key="source", width=8)
        t.add_column("VERSION", key="version", width=16)
        t.add_column("CATEGORY", key="category", width=22)
        t.add_column("DESCRIPTION", key="description")
        t.border_title = "reading the machine state…"
        self._render_keys()
        t.focus()
        self.action_reload()

    # ── data ──────────────────────────────────────────────────────────────────
    def action_reload(self) -> None:
        self.query_one("#top", Static).update(Text(" ▣ REPOSITORY   reading…", style=f"bold {GREEN}"))
        self.run_worker(self._load_snapshot, thread=True, exclusive=True, group="snapshot")

    def _load_snapshot(self) -> None:
        snapshot = self.snapshotter(self.tools)
        self.call_from_thread(self._apply_snapshot, snapshot)

    def _apply_snapshot(self, snapshot: Snapshot) -> None:
        self.snapshot = snapshot
        self.catalog = catalog_rows(self.tools, snapshot)
        self._render_groups()
        self._render_top()
        self.call_after_refresh(self._render_table)      # the table width is only known after layout

    def _view_rows(self) -> list[Row]:
        if self.snapshot is None:
            return []
        kind, _, name = self.view.partition(":")
        if kind == "s":
            return inventory(self.snapshot, name)
        return self.catalog if name == "*" else [r for r in self.catalog if r.category == name]

    # ── rendering ─────────────────────────────────────────────────────────────
    def _render_top(self) -> None:
        have = sum(r.installed for r in self.catalog)
        rec = [r for r in self.catalog if r.tool and r.tool.recommended]
        t = Text()
        t.append(" ▣ REPOSITORY ", style=f"bold {GREEN}")
        t.append(f"  {socket.gethostname()}  ", style=TEXT)
        t.append(f" catalog {len(self.catalog)}", style=GREY)
        t.append(f" · installed {have}", style=GREEN)
        t.append(f" · missing {len(self.catalog) - have}", style=GREY)
        t.append(f" · recommended {sum(r.installed for r in rec)}/{len(rec)}", style=YELLOW)
        newer = sum(bool(r.newer) for r in self.catalog)
        if newer:
            t.append(f" · ↑ upgradable {newer}", style=f"bold {YELLOW}")
        self.query_one("#top", Static).update(t)

    def _render_keys(self) -> None:
        t = Text()
        for key, description in (("/", "search"), ("f", f"filter: {self.state}"), ("i", "install"),
                                 ("d", "remove"), ("u", "upgrade"), ("r", "refresh"),
                                 ("Tab", "view"),
                                 ("?", "help"), ("q", "quit")):
            t.append(f" {key} ", style=f"bold {GREEN}")
            t.append(f"{description}  ", style=GREY)
        if self.search_text:
            t.append(f" search: {self.search_text} ", style=f"bold {YELLOW}")
        self.query_one("#keys", Static).update(t)

    def _render_groups(self) -> None:
        ol = self.query_one("#groups", OptionList)
        options: list[Option | None] = [Option(Text("CATALOG"), id="h:c", disabled=True)]

        def item(label: str, have: int, total: int | None, key: str) -> Option:
            t = Text()
            t.append(f"{label[:26]:<26}", style=TEXT)
            count = f"{have}/{total}" if total is not None else str(have)
            t.append(f"{count:>8}", style=GREEN if total is None or have == total else GREY)
            return Option(t, id=key)

        options.append(item("All", sum(r.installed for r in self.catalog), len(self.catalog), "c:*"))
        for c in categories(self.tools):
            group = [r for r in self.catalog if r.category == c]
            options.append(item(c, sum(r.installed for r in group), len(group), f"c:{c}"))
        options.append(None)
        options.append(Option(Text("SYSTEM (everything installed)"), id="h:s", disabled=True))
        for g in SYSTEM_GROUPS:
            n = len(inventory(self.snapshot, g)) if self.snapshot else 0
            options.append(item(SYSTEM_LABELS[g], n, None, f"s:{g}"))
        ol.clear_options()
        ol.add_options(options)
        for i, o in enumerate(options):
            if o is not None and o.id == self.view:
                ol.highlighted = i
                break

    def _render_table(self) -> None:
        t = self.query_one("#table", DataTable)
        before = self._selected_row()
        rows = filter_rows(self._view_rows(), self.search_text, self.state)
        self.shown = {r.key: r for r in rows}
        # other columns: 2+24+8+16+22, two spaces around each, the border and the scrollbar
        description_width = max(20, t.size.width - 72 - 12 - 4)
        t.clear()
        for r in rows:
            if r.protected and r.installed:
                mark = Text("■", style=RED)
            elif r.installed:
                mark = Text("●", style=f"bold {GREEN}")
            elif r.tool and r.tool.recommended:
                mark = Text("★", style=f"bold {YELLOW}")
            else:
                mark = Text("○", style=GREY)
            source = Text(r.source, style=TEAL) if r.installed else \
                Text(r.tool.method if r.tool else "", style=GREY)
            t.add_row(mark,
                      Text(r.name, style=f"bold {TEXT}" if r.installed else GREY),
                      source,
                      Text(f"↑ {r.newer}"[:16], style=YELLOW) if r.newer else Text(r.version[:16] or "-", style=GREY),
                      Text(r.category[:22], style=GREY),
                      Text(_truncate(r.description, description_width), style=TEXT if r.installed else GREY),
                      key=r.key)
        kind, _, name = self.view.partition(":")
        title = ("CATALOG · " + ("all" if name == "*" else name)) if kind == "c" else \
            "SYSTEM · " + SYSTEM_LABELS.get(name, name)
        have = sum(r.installed for r in rows)
        t.border_title = f"{title} · {len(rows)} · installed {have}" + (
            f" · filter: {self.state}" if self.state != "all" else "")
        if before and before.key in self.shown:
            t.move_cursor(row=list(self.shown).index(before.key))
        self._render_detail()

    def _selected_row(self) -> Row | None:
        t = self.query_one("#table", DataTable)
        if not t.row_count or t.cursor_row is None:
            return None
        try:
            key = t.coordinate_to_cell_key((t.cursor_row, 0)).row_key.value
        except Exception:  # noqa: BLE001 - the table is being cleared right now
            return None
        return self.shown.get(key or "")

    def _render_detail(self) -> None:
        r = self._selected_row()
        d = self.query_one("#detail", Static)
        if r is None:
            d.update(Text("no items for this view and filter", style=GREY))
            return
        tool = r.tool
        t = Text()
        t.append(r.name, style=f"bold {GREEN if r.installed else TEXT}")
        t.append(f"  ·  {r.category}", style=GREY)
        if tool and tool.recommended:
            t.append("  ★ recommended", style=YELLOW)
        if r.protected:
            t.append("  ■ protected", style=RED)
        t.append(f"\n{r.description}\n" if r.description else "\n", style=TEXT)
        if r.installed:
            t.append("installed", style=f"bold {GREEN}")
            t.append(f"  source {r.source}" + (f" ({r.package})" if r.package and r.package != r.name else ""),
                     style=TEAL)
            if r.version:
                t.append(f"  version {r.version}", style=GREY)
            if r.newer:
                t.append(f"  ↑ available {r.newer} (u key)", style=YELLOW)
            if r.path:
                t.append(f"\n{r.path}", style=GREY)
        else:
            t.append("not installed", style=GREY)
        if tool:
            if tool.method == "manual":
                t.append("\ninstall: manual", style=GREY)
                if tool.url:
                    t.append(f"  {tool.url}", style=TEAL)
            elif not r.installed:
                plan = install_plan(tool)
                t.append(f"\n$ {command_text(plan.commands[0])}", style=TEXT)
            if tool.service:
                t.append("\n! starts a service or opens a port", style=YELLOW)
            if tool.note:
                t.append(f"\n! {tool.note}", style=YELLOW)
        d.update(t)

    # ── events ────────────────────────────────────────────────────────────────
    def on_resize(self, event: events.Resize) -> None:
        if self.snapshot is not None:
            self.call_after_refresh(self._render_table)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        key = event.option.id or ""
        if key[:2] in ("c:", "s:") and key != self.view and self.snapshot is not None:
            self.view = key
            self._render_table()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.query_one("#table").focus()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._render_detail()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.search_text = event.value
        self._render_table()
        self._render_keys()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.query_one("#filter").remove_class("-visible")
        self.query_one("#table").focus()

    # ── actions ───────────────────────────────────────────────────────────────
    def action_search(self) -> None:
        f = self.query_one("#filter", Input)
        f.add_class("-visible")
        f.focus()

    def action_clear_search(self) -> None:
        f = self.query_one("#filter", Input)
        f.remove_class("-visible")
        if f.value:
            f.value = ""
        self.query_one("#table").focus()

    def action_cycle_filter(self) -> None:
        self.state = STATES[(STATES.index(self.state) + 1) % len(STATES)]
        self._render_table()
        self._render_keys()

    def action_show_help(self) -> None:
        self.push_screen(Help())

    def action_install(self) -> None:
        r = self._selected_row()
        if r is None:
            return
        if r.installed:
            self.notify(f"{r.name} is already installed ({r.source}).", title="repository")
            return
        if r.tool is None:
            return
        self._confirm_and_run(install_plan(r.tool))

    async def action_uninstall(self) -> None:
        r = self._selected_row()
        if r is None or self.snapshot is None:
            return
        # the apt simulation takes up to a second; it must not freeze the interface
        plan = await asyncio.to_thread(remove_plan, r, self.snapshot, self.simulate)
        self._confirm_and_run(plan)

    def action_upgrade(self) -> None:
        r = self._selected_row()
        if r is None or self.snapshot is None:
            return
        if not r.installed:
            self.notify(f"{r.name} is not installed; the i key installs it.", title="repository")
            return
        self._confirm_and_run(upgrade_plan(r, self.snapshot))

    def action_upgrade_all(self) -> None:
        if self.snapshot is not None:
            self._confirm_and_run(upgrade_all_plan(self.catalog, self.snapshot))

    def _confirm_and_run(self, plan: Plan) -> None:
        def after_confirm(yes: bool | None) -> None:
            if yes and plan.allowed:
                self.push_screen(Execution(plan, self.executor), lambda _code: self.action_reload())

        self.push_screen(Confirm(plan), after_confirm)
