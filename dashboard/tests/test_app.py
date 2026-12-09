import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as wd  # noqa: E402
from textual.widgets import DataTable, Input, Static, TabbedContent, Tabs  # noqa: E402

NUCLEI = json.dumps({"template-id": "t1", "info": {"name": "Sample issue", "severity": "medium"},
                     "host": "https://example.com", "matched-at": "https://example.com/"})


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.delenv("PROJECT", raising=False)
    sheet = tmp_path / "commands.txt"
    sheet.write_text("[Disk]\ndf -h  ## free space\ndu -sh *  ## sizes\n[Git]\ngit status -sb  ## short status\n")
    monkeypatch.setenv("CHEATSHEET", str(sheet))
    monkeypatch.setenv("CHEATSHEET_CATALOG", "")
    monkeypatch.setenv("WORKDESK_STATE", str(tmp_path / "state"))
    monkeypatch.delenv("WORKDESK_PROMPT_FILE", raising=False)
    monkeypatch.setattr(wd, "tools_snapshot", fake_tools)
    monkeypatch.setattr(wd.hl, "collect", lambda: {"System": [(wd.hl.OK, "fine"), (wd.hl.WARN, "needs reboot")],
                                                   "Services": [(wd.hl.PROBLEM, "failed service: x")]})
    wd.pj.create("alpha", "example.com", "First")
    wd.pj.create("beta")
    wd.pj.activate("alpha")
    (tmp_path / "projects" / "alpha" / "scans" / "n.jsonl").write_text(NUCLEI)
    return tmp_path


TOOL_CATALOG = '''
["Web".sqlmap]
description = "SQL injection"
method = "pipx"
package = "sqlmap"

["Host audit".lynis]
description = "System audit"
method = "apt"
package = "lynis"
recommended = true

["Everyday use".git]
description = "Version control"
method = "apt"
package = "git"
protected = true
'''


def fake_tools():
    from repository.model import Deb, Snapshot
    snapshot = Snapshot(deb={"git": Deb("1:2.53")}, manual={"git"}, pipx={"sqlmap": ("1.10", ("sqlmap",))},
                        paths={"sqlmap": ("/home/k/.local/bin/sqlmap", "/home/k/.local/share/pipx/venvs/sqlmap/bin/sqlmap"),
                               "git": ("/usr/bin/git", "/usr/bin/git")},
                        owners={"/usr/bin/git": "git"}, home="/home/k")
    return wd.rd.catalog_rows(wd.rc.parse(TOOL_CATALOG), snapshot), snapshot


def rows(app, table_id):
    return app.query_one(table_id, DataTable).row_count


async def fill(pilot, *texts):
    """Type into the fields of the open form, one per field, then submit."""
    for i, text in enumerate(texts):
        if i:
            await pilot.press("tab")
        await pilot.press(*text)
    await pilot.press("enter")
    await pilot.pause(0.2)


async def test_scope_helpers(world):
    path = world / "scope.txt"
    assert wd.scope_add(path, "Example.COM", False) == "example.com"
    wd.scope_add(path, "10.0.0.5", True)
    with pytest.raises(ValueError):
        wd.scope_add(path, "example.com", False)
    with pytest.raises(ValueError):
        wd.scope_add(path, "not a target", False)
    assert [(e, v) for _, e, v in wd.scope_entries(path)] == [(False, "example.com"), (True, "10.0.0.5")]
    wd.scope_delete(path, wd.scope_entries(path)[0][0])
    assert [v for _, _, v in wd.scope_entries(path)] == ["10.0.0.5"]


async def test_tabs_projects_and_health(world):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        top = str(app.query_one("#top", Static).render())
        assert "alpha" in top and "example.com" in top and "✗ 1" in top and "! 1" in top
        assert rows(app, "#projects-table") == 2
        for key, tab in zip("23456", ("scope", "findings", "health", "cheatsheet", "tools")):
            await pilot.press(key)
            await pilot.pause(0.1)
            assert app.query_one(TabbedContent).active == tab
        await pilot.press("4")
        await pilot.pause(0.1)
        assert "failed service: x" in str(app.query_one("#health-text", Static).render())
        await pilot.press("question_mark")
        await pilot.pause(0.1)
        assert isinstance(app.screen, wd.Help)
        await pilot.press("x")
        await pilot.press("1")
        await pilot.pause(0.1)
        await pilot.press("down", "down", "enter")            # into the tab, second row: beta
        await pilot.pause(0.2)
        assert wd.active_name() == "beta" and "beta" in str(app.query_one("#top", Static).render())
        await pilot.press("n")
        await pilot.pause(0.2)
        assert isinstance(app.screen, wd.Form)
        await fill(pilot, "gamma", "10.0.0.1")
        assert wd.active_name() == "gamma" and rows(app, "#projects-table") == 3
        assert (world / "projects" / "gamma" / "scope.txt").read_text().strip().endswith("10.0.0.1")
        await pilot.press("n")
        await pilot.pause(0.2)
        await pilot.press("escape")
        await pilot.pause(0.1)
        assert rows(app, "#projects-table") == 3


async def test_scope_tab(world):
    (world / "projects" / "alpha" / "log.jsonl").write_text(
        json.dumps({"time": "2026-12-08T10:00:00+00:00", "command": "echo a", "outcome": "ran", "exit_code": 0})
        + "\n" + json.dumps({"time": "2026-12-08T10:01:00+00:00", "command": "echo b", "outcome": "refused"}) + "\n")
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44), notifications=True) as pilot:
        await pilot.pause(0.4)
        await pilot.press("2", "down")
        await pilot.pause(0.1)
        assert rows(app, "#scope-rules") == 1 and rows(app, "#scope-log") == 2
        await pilot.press("a")
        await pilot.pause(0.2)
        await fill(pilot, "*.example.com 10.0.0.0/24")
        assert rows(app, "#scope-rules") == 3
        await pilot.press("X")                                  # capital: add an exclusion by typing it
        await pilot.pause(0.2)
        await fill(pilot, "10.0.0.9")
        path = world / "projects" / "alpha" / "scope.txt"
        assert "!10.0.0.9" in path.read_text()
        await pilot.press("a")
        await pilot.pause(0.2)
        await fill(pilot, "nonsense")                          # invalid: nothing added
        assert rows(app, "#scope-rules") == 4
        table = app.query_one("#scope-rules", DataTable)

        def entries():
            return [(e, v) for _, e, v in wd.scope_entries(path)]

        assert entries()[0] == (False, "example.com") and table.cursor_row == 0
        await pilot.press("c")                                  # checks the selected entry, no question asked
        await pilot.pause(0.2)
        assert not isinstance(app.screen, wd.Form)
        assert any("example.com: IN SCOPE" in n.message for n in app._notifications)
        await pilot.press("x")                                  # excludes it at once
        await pilot.pause(0.2)
        assert entries()[0] == (True, "example.com") and not isinstance(app.screen, wd.Form)
        await pilot.press("c")
        await pilot.pause(0.2)
        assert any("example.com: OUT OF SCOPE" in n.message for n in app._notifications)
        await pilot.press("x")                                  # and allows it again
        await pilot.pause(0.2)
        assert entries()[0] == (False, "example.com") and table.cursor_row == 0
        await pilot.press("down", "d")                          # deletes the second entry without asking
        await pilot.pause(0.2)
        assert not isinstance(app.screen, wd.Confirm)
        assert [v for _, v in entries()] == ["example.com", "10.0.0.0/24", "10.0.0.9"] and table.cursor_row == 1
        await pilot.press("u")                                  # undo puts it back where it was
        await pilot.pause(0.2)
        assert [v for _, v in entries()] == ["example.com", "*.example.com", "10.0.0.0/24", "10.0.0.9"]
        await pilot.press("u")
        await pilot.pause(0.2)
        assert rows(app, "#scope-rules") == 4                   # nothing more to undo
        await pilot.press("C")
        await pilot.pause(0.2)
        await fill(pilot, "elsewhere.net")
        assert any("elsewhere.net: OUT OF SCOPE" in n.message for n in app._notifications)


async def test_findings_tab(world):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("3", "down")
        await pilot.pause(0.1)
        assert rows(app, "#findings-table") == 0
        await pilot.press("i")
        await pilot.pause(0.2)
        await fill(pilot, "n.jsonl")                           # the field starts with "scans/"
        assert rows(app, "#findings-table") == 1
        assert "Sample issue" in str(app.query_one("#finding-text", Static).render())

        def row():
            return app.finding_rows()[0] if app.finding_rows() else None

        await pilot.press("c")
        await pilot.pause(0.1)
        assert row()["status"] == "confirmed"
        await pilot.press("right_square_bracket")
        await pilot.pause(0.1)
        assert row()["severity"] == "high"
        await pilot.press("left_square_bracket", "left_square_bracket")
        await pilot.pause(0.1)
        assert row()["severity"] == "low"
        await pilot.press("e")
        await pilot.pause(0.2)
        await fill(pilot, "checked")
        assert row()["note"] == "checked"
        await pilot.press("w")
        await pilot.pause(0.2)
        reports = sorted(p.suffix for p in (world / "projects" / "alpha" / "report").iterdir())
        assert reports == [".html", ".md"]
        await pilot.press("u")                                  # undo the last change: the note
        await pilot.pause(0.1)
        assert row()["note"] == ""
        await pilot.press("p")                                  # false positive leaves the open list
        await pilot.pause(0.1)
        assert rows(app, "#findings-table") == 0
        await pilot.press("u")                                  # and undo brings it back as confirmed
        await pilot.pause(0.1)
        assert rows(app, "#findings-table") == 1 and row()["status"] == "confirmed"
        await pilot.press("d")                                  # delete at once, no question
        await pilot.pause(0.2)
        assert rows(app, "#findings-table") == 0 and not isinstance(app.screen, wd.Confirm)
        await pilot.press("f")                                  # filter: all — it is really gone
        await pilot.pause(0.1)
        assert rows(app, "#findings-table") == 0 and app.finding_filter == "all"
        await pilot.press("u")
        await pilot.pause(0.2)
        assert rows(app, "#findings-table") == 1 and row()["id"] == 1 and row()["severity"] == "low"
        await pilot.press("u")
        await pilot.pause(0.1)
        assert rows(app, "#findings-table") == 1                # nothing more to undo


async def test_findings_cursor_stays_in_place(world):
    folder = world / "projects" / "alpha"
    db = wd.fd.open_db(folder / "findings.db")
    wd.fd.save(db, [{"tool": "t", "target": f"10.0.0.{i}", "ref": "r", "title": f"Finding {i}", "severity": "low",
                     "description": "", "evidence": ""} for i in range(1, 5)])
    db.close()
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("3", "down", "down")                  # second of four
        await pilot.pause(0.2)
        table = app.query_one("#findings-table", DataTable)
        assert table.cursor_row == 1 and app.selected("#findings-table") == "2"
        await pilot.press("x")                                  # fixed: leaves the open list
        await pilot.pause(0.2)
        assert table.row_count == 3 and table.cursor_row == 1 and app.selected("#findings-table") == "3"
        await pilot.press("p", "p")                             # the next two, without moving
        await pilot.pause(0.2)
        assert table.row_count == 1 and table.cursor_row == 0 and app.selected("#findings-table") == "1"


async def test_cheatsheet_tab(world):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("5", "down")
        await pilot.pause(0.1)
        assert rows(app, "#cheat-table") == 3
        await pilot.press("d")                                  # typing in the list starts a search…
        await pilot.pause(0.1)
        search = app.query_one("#cheat-search", Input)
        assert app.focused is search and search.value == "d" and not isinstance(app.screen, wd.Confirm)
        await pilot.press("i", "s", "k")                        # …and the rest goes into the same field
        await pilot.pause(0.1)
        assert search.value == "disk" and rows(app, "#cheat-table") == 2
        table = app.query_one("#cheat-table", DataTable)
        await pilot.press("down")                               # arrows move through the results…
        await pilot.pause(0.1)
        assert app.focused is search and table.cursor_row == 1 and search.value == "disk"
        await pilot.press("up")
        await pilot.pause(0.1)
        assert app.focused is search and table.cursor_row == 0  # …and the focus stays in the search field
        await pilot.press("backspace")
        await pilot.pause(0.1)
        assert search.value == "dis"
        await pilot.press("escape")                             # clears the search, moves to the list
        await pilot.pause(0.1)
        assert search.value == "" and rows(app, "#cheat-table") == 3 and isinstance(app.focused, DataTable)
        await pilot.press("q", "q")                             # q is a letter here, not quit
        await pilot.pause(0.1)
        assert app._exit is False and search.value == "qq"
        await pilot.press("escape")
        await pilot.press(*"git")
        await pilot.pause(0.1)
        assert rows(app, "#cheat-table") == 1 and app.focused is search
        await pilot.press("enter")                              # Enter in the search opens the highlighted entry
        await pilot.pause(0.2)
        assert isinstance(app.screen, wd.Details)
        await pilot.press("escape")
        await pilot.pause(0.2)
        assert app.focused is search
        await pilot.press("up")                                 # Up on the first result: back to the bar
        await pilot.pause(0.2)
        assert isinstance(app.focused, Tabs)
        await pilot.press("down", "g")                          # into the list and typing again
        await pilot.pause(0.2)
        assert app.focused is search and search.value == "gitg"
        await pilot.press("backspace")
        await pilot.press("plus")
        await pilot.pause(0.2)
        await fill(pilot, "git log", "history")
        assert "git log  ## history" in (world / "commands.txt").read_text()
        await pilot.press("enter")                              # details, without leaving the dashboard
        await pilot.pause(0.2)
        assert isinstance(app.screen, wd.Details) and app.is_running
        text = str(app.screen.query_one("#details-text", Static).render())
        assert "git status -sb" in text and "short status" in text and "commands.txt, line" in text
        await pilot.press("escape")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, wd.Details) and app.is_running


async def test_quit_needs_two_presses(world, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(wd, "clock", lambda: clock[0])
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("q")
        await pilot.pause(0.1)
        assert app.is_running and app._exit is False
        clock[0] += wd.QUIT_WINDOW + 1                 # too late: counts as a first press again
        await pilot.press("q")
        await pilot.pause(0.1)
        assert app._exit is False
        clock[0] += 0.5
        await pilot.press("q")
        await pilot.pause(0.1)
        assert app._exit is True


async def test_arrow_navigation(world):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        tabs = app.query_one(TabbedContent)
        assert isinstance(app.focused, Tabs) and tabs.active == "projects"     # starts on the top bar
        await pilot.press("right", "right")
        await pilot.pause(0.2)
        assert tabs.active == "findings" and isinstance(app.focused, Tabs)     # focus stays on the bar
        await pilot.press("left")
        await pilot.pause(0.2)
        assert tabs.active == "scope" and isinstance(app.focused, Tabs)
        await pilot.press("a")                                                 # tab keys do nothing from the bar
        await pilot.pause(0.2)
        assert not isinstance(app.screen, wd.Form)
        assert "choose tab" in str(app.query_one("#keys", Static).render())
        await pilot.press("down")
        await pilot.pause(0.2)
        assert app.focused.id == "scope-rules"                                 # only Down moves into the tab
        assert "back to menu" in str(app.query_one("#keys", Static).render())
        await pilot.press("3")
        await pilot.pause(0.2)
        assert app.focused.id == "findings-table"                              # number keys keep you in the content
        await pilot.press("1", "down")
        await pilot.pause(0.2)
        assert app.focused.id == "projects-table" and app.focused.cursor_row == 1
        await pilot.press("up")
        await pilot.pause(0.1)
        assert app.focused.id == "projects-table" and app.focused.cursor_row == 0
        await pilot.press("up")                                                # Up on the first row: back to the bar
        await pilot.pause(0.2)
        assert isinstance(app.focused, Tabs) and tabs.active == "projects"
        await pilot.press("4", "down")
        await pilot.pause(0.2)
        assert app.focused.id == "health-view"
        await pilot.press("up")
        await pilot.pause(0.2)
        assert isinstance(app.focused, Tabs) and tabs.active == "health"


async def test_tool_details(world, monkeypatch):
    help_text = "usage: demo [-h]\n\noptions:\n  -h, --help  show help\n  -x          extra\n"
    monkeypatch.setattr(wd.cs, "tool_entries",
                        lambda start=1: [wd.cs.Entry(start, "Tools · Web", "demo", "A demo tool", -1)])
    monkeypatch.setattr(wd.cs, "tool_help", lambda _c: help_text)
    monkeypatch.setattr(wd.cs, "find_tool", lambda _c: "/usr/bin/demo")
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("5", "down")
        await pilot.pause(0.1)
        assert rows(app, "#cheat-table") == 4
        await pilot.press("slash", *"demo", "enter")
        await pilot.pause(0.5)
        assert isinstance(app.screen, wd.Details)

        def text():
            return str(app.screen.query_one("#details-text", Static).render())

        assert "A demo tool" in text() and "usage: demo [-h]" in text() and "b builds one" in text()
        assert "-x" in text() and "extra" in text() and "options:" not in text()
        await pilot.press("f")
        await pilot.pause(0.1)
        assert "options:" in text()                                 # the full help text
        await pilot.press("a")
        await pilot.pause(0.2)
        await fill(pilot, "-x now", "run with extra")              # the field starts with "demo "
        assert "demo -x now  ## run with extra" in (world / "commands.txt").read_text()
        assert isinstance(app.screen, wd.Details) and "demo -x now" in text()
        await pilot.press("escape")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, wd.Details)


async def test_project_archive_and_reopen(world):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("down", "z")                          # first row: alpha; archived at once
        await pilot.pause(0.3)
        assert not isinstance(app.screen, wd.Confirm)
        packed = list((world / "projects" / ".archive").glob("alpha-*.tar.gz"))
        assert len(packed) == 1 and wd.pj.read_meta(world / "projects" / "alpha").get("closed")
        assert wd.active_name() == "" and rows(app, "#projects-table") == 2
        await pilot.press("z")                                  # on a closed project: reopen, no question
        await pilot.pause(0.2)
        assert "closed" not in wd.pj.read_meta(world / "projects" / "alpha")


async def test_import_scope_warning_and_evidence(world):
    folder = world / "projects" / "alpha"
    (folder / "scope.txt").write_text("other.example.net\n")
    (folder / "evidence" / "shot.png").write_bytes(b"png")
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44), notifications=True) as pilot:
        await pilot.pause(0.4)
        await pilot.press("3", "down", "i")
        await pilot.pause(0.2)
        await fill(pilot, "n.jsonl")
        assert rows(app, "#findings-table") == 1
        assert any("OUTSIDE THE SCOPE" in n.message for n in app._notifications)
        await pilot.press("t")
        await pilot.pause(0.2)
        await fill(pilot, "shot.png")                           # the field starts with "evidence/"
        assert "attached: evidence/shot.png" in str(app.query_one("#finding-text", Static).render())
        await pilot.press("w")
        await pilot.pause(0.3)
        page = next((folder / "report").glob("*.html")).read_text()
        assert "<img src='../evidence/shot.png'" in page


async def test_health_tab_shows_changes(world):
    wd.hl.record({"Services": [(wd.hl.PROBLEM, "failed service: old")]}, "2020-01-01")
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.5)
        text = str(app.query_one("#health-text", Static).render())
        assert "Since 2020-01-01" in text and "new: Services: failed service: x" in text
        assert "gone: Services: failed service: old" in text
    assert len(list((world / "state" / "health").glob("*.json"))) == 2      # today was recorded


async def test_tools_tab(world, monkeypatch):
    ran = []

    async def runner(plan, emit):
        ran.append(plan.commands)
        emit("done")
        return 0

    monkeypatch.setattr(wd, "tools_runner", runner)
    monkeypatch.setattr(wd.ra, "simulate_apt", lambda p: [p])
    app = wd.Workdesk()
    async with app.run_test(size=(170, 44), notifications=True) as pilot:
        await pilot.pause(0.5)
        await pilot.press("6", "down")
        await pilot.pause(0.2)
        table = app.query_one("#tools-table", DataTable)
        assert table.row_count == 3 and app.focused is table
        names = [r.name for r in app.tool_rows]
        await pilot.press("i")                                  # sqlmap is installed: nothing to confirm
        await pilot.pause(0.2)
        assert not isinstance(app.screen, wd.PlanConfirm)
        table.move_cursor(row=names.index("lynis"))
        await pilot.pause(0.1)
        await pilot.press("i")
        await pilot.pause(0.3)
        assert isinstance(app.screen, wd.PlanConfirm)
        await pilot.press("n")
        await pilot.pause(0.2)
        assert ran == []
        await pilot.press("i")
        await pilot.pause(0.3)
        await pilot.press("y")
        await pilot.pause(0.5)
        assert ran and ran[0][0][-2:] == ["--no-install-recommends", "lynis"]
        assert isinstance(app.screen, wd.Execution)
        await pilot.press("enter")
        await pilot.pause(0.3)
        table.move_cursor(row=names.index("git"))
        await pilot.pause(0.1)
        await pilot.press("d")                                  # protected: the plan only explains, y does nothing
        await pilot.pause(0.5)
        assert isinstance(app.screen, wd.PlanConfirm)
        await pilot.press("y")
        await pilot.pause(0.3)
        assert len(ran) == 1
        await pilot.press("escape")
        await pilot.pause(0.2)
        table.move_cursor(row=names.index("sqlmap"))
        await pilot.pause(0.1)
        await pilot.press("u")
        await pilot.pause(0.3)
        await pilot.press("y")
        await pilot.pause(0.5)
        assert ran[1] == [["pipx", "upgrade", "sqlmap"]]
        await pilot.press("enter")
        await pilot.pause(0.3)
        await pilot.press("f", "f")                             # all → installed → missing
        await pilot.pause(0.2)
        assert app.tools_filter == "missing" and table.row_count == 1


async def test_send_to_prompt(world, monkeypatch, capsys):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("5", "down", "down", "ctrl+p")        # second row: du -sh *
        await pilot.pause(0.2)
    assert app.return_value == ("prompt", "du -sh *")
    target = world / "prompt.txt"
    monkeypatch.setenv("WORKDESK_PROMPT_FILE", str(target))
    wd.hand_over("du -sh *")
    assert target.read_text() == "du -sh *" and capsys.readouterr().out == ""
    monkeypatch.delenv("WORKDESK_PROMPT_FILE")
    wd.hand_over("du -sh *")
    assert capsys.readouterr().out == "du -sh *\n"


async def test_command_builder(world, monkeypatch):
    help_text = ("usage: demo [-h]\n\noptions:\n  -v, --verbose   more output\n"
                 "  -p, --port N    the port\n  -o, --output FILE  where to write\n")
    monkeypatch.setattr(wd.cs, "tool_entries",
                        lambda start=1: [wd.cs.Entry(start, "Tools · Web", "demo", "A demo tool", -1)])
    monkeypatch.setattr(wd.cs, "tool_help", lambda _c: help_text)
    monkeypatch.setattr(wd.cs, "find_tool", lambda _c: "/usr/bin/demo")
    app = wd.Workdesk()
    async with app.run_test(size=(170, 46)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("5", "down", *"demo", "enter")
        await pilot.pause(0.5)
        await pilot.press("b")
        await pilot.pause(0.3)
        builder = app.screen
        assert isinstance(builder, wd.Builder)
        assert builder.command() == "demo example.com"              # the active project's target is filled in
        await pilot.press("space")                                   # -v: no value, just ticked
        await pilot.pause(0.1)
        assert builder.command() == "demo --verbose example.com"
        await pilot.press("down", "space")                           # --port asks for its value
        await pilot.pause(0.2)
        assert isinstance(app.screen, wd.Form)
        await fill(pilot, "8443")
        assert builder.command() == "demo --verbose --port 8443 example.com"
        await pilot.press("enter")                                   # Enter on a ticked option: change the value
        await pilot.pause(0.2)
        await pilot.press("backspace", "backspace", "backspace", "backspace")
        await fill(pilot, "9000")
        assert builder.command() == "demo --verbose --port 9000 example.com"
        await pilot.press("up", "space")                             # untick -v
        await pilot.pause(0.1)
        await pilot.press("a")
        await pilot.pause(0.2)
        await fill(pilot, "/login")                                  # appended to the prefilled target
        await pilot.press("o")
        await pilot.pause(0.1)
        assert builder.command() == "scope run -- demo --port 9000 example.com/login"
        await pilot.press("s")
        await pilot.pause(0.2)
        await fill(pilot, "login page on 9000")
        saved = (world / "commands.txt").read_text()
        assert "scope run -- demo --port 9000 example.com/login  ## login page on 9000" in saved
        await pilot.press("p")
        await pilot.pause(0.2)
    assert app.return_value == ("prompt", "scope run -- demo --port 9000 example.com/login")


async def test_fast_typing_keeps_spaces_and_digits(world):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("5", "down")
        await pilot.pause(0.2)
        table = app.query_one("#cheat-table", DataTable)
        search = app.query_one("#cheat-search", wd.Search)
        for key in ("d", "space", "2", "h"):                     # as if typed before the focus has moved
            table.focus()
            await pilot.pause(0.05)
            await pilot.press(key)
        await pilot.pause(0.1)
        assert search.value == "d 2h" and app.query_one(TabbedContent).active == "cheatsheet"


async def test_cheatsheet_delete_and_restore(world):
    sheet = world / "commands.txt"
    before = sheet.read_text()
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("5", "down", "down")                  # second row: du -sh *
        await pilot.pause(0.2)
        table = app.query_one("#cheat-table", DataTable)
        await pilot.press("delete")                             # gone at once, no question
        await pilot.pause(0.2)
        assert not isinstance(app.screen, wd.Confirm) and "du -sh" not in sheet.read_text()
        assert table.row_count == 2 and table.cursor_row == 1
        await pilot.press("ctrl+r")                             # back on the same line
        await pilot.pause(0.2)
        assert sheet.read_text() == before and table.row_count == 3
        await pilot.press("ctrl+r")
        await pilot.pause(0.2)
        assert sheet.read_text() == before                      # nothing more to restore
