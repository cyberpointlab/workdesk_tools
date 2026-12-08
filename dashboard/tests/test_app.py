import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as wd  # noqa: E402
from textual.widgets import DataTable, Input, Static, TabbedContent  # noqa: E402

NUCLEI = json.dumps({"template-id": "t1", "info": {"name": "Sample issue", "severity": "medium"},
                     "host": "https://example.com", "matched-at": "https://example.com/"})


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.delenv("PROJECT", raising=False)
    sheet = tmp_path / "commands.txt"
    sheet.write_text("[Disk]\ndf -h  ## free space\ndu -sh *  ## sizes\n[Git]\ngit status -sb  ## short status\n")
    monkeypatch.setenv("CHEATSHEET", str(sheet))
    monkeypatch.setattr(wd.hl, "collect", lambda: {"System": [(wd.hl.OK, "fine"), (wd.hl.WARN, "needs reboot")],
                                                   "Services": [(wd.hl.PROBLEM, "failed service: x")]})
    wd.pj.create("alpha", "example.com", "First")
    wd.pj.create("beta")
    wd.pj.activate("alpha")
    (tmp_path / "projects" / "alpha" / "scans" / "n.jsonl").write_text(NUCLEI)
    return tmp_path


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
        for key, tab in zip("2345", ("scope", "findings", "health", "cheatsheet")):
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
        await pilot.press("down", "enter")                    # second row: beta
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
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("2")
        await pilot.pause(0.1)
        assert rows(app, "#scope-rules") == 1 and rows(app, "#scope-log") == 2
        await pilot.press("a")
        await pilot.pause(0.2)
        await fill(pilot, "*.example.com 10.0.0.0/24")
        assert rows(app, "#scope-rules") == 3
        await pilot.press("x")
        await pilot.pause(0.2)
        await fill(pilot, "10.0.0.9")
        path = world / "projects" / "alpha" / "scope.txt"
        assert "!10.0.0.9" in path.read_text()
        await pilot.press("a")
        await pilot.pause(0.2)
        await fill(pilot, "nonsense")                          # invalid: nothing added
        assert rows(app, "#scope-rules") == 4
        await pilot.press("d")
        await pilot.pause(0.2)
        assert isinstance(app.screen, wd.Confirm)
        await pilot.press("n")
        await pilot.pause(0.1)
        assert rows(app, "#scope-rules") == 4
        await pilot.press("d")
        await pilot.pause(0.2)
        await pilot.press("y")
        await pilot.pause(0.2)
        assert rows(app, "#scope-rules") == 3 and "example.com\n" not in path.read_text().replace("*.example.com", "")


async def test_findings_tab(world):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("3")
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
        await pilot.press("p")                                  # false positive leaves the open list
        await pilot.pause(0.1)
        assert rows(app, "#findings-table") == 0
        await pilot.press("f")                                  # filter: all
        await pilot.pause(0.1)
        assert rows(app, "#findings-table") == 1 and app.finding_filter == "all"


async def test_cheatsheet_tab(world):
    app = wd.Workdesk()
    async with app.run_test(size=(160, 44)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("5")
        await pilot.pause(0.1)
        assert rows(app, "#cheat-table") == 3
        await pilot.press("slash")
        await pilot.pause(0.1)
        assert isinstance(app.focused, Input)
        await pilot.press(*"git", "enter")                      # digits and q would be typed, not acted on
        await pilot.pause(0.1)
        assert rows(app, "#cheat-table") == 1 and isinstance(app.focused, DataTable)
        await pilot.press("a")
        await pilot.pause(0.2)
        await fill(pilot, "git log", "history")
        assert "git log  ## history" in (world / "commands.txt").read_text()
        await pilot.press("enter")
        await pilot.pause(0.2)
    assert app.return_value == ("print", "git status -sb")
