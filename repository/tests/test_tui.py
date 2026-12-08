from textual.widgets import DataTable, Input, OptionList, Static

from repository.tui import Confirm, Execution, Repository


def _app(tools, snapshot, calls=None):
    async def executor(plan, emit):
        (calls if calls is not None else []).append(plan.commands)
        emit("$ fake")
        emit("done")
        return 0

    return Repository(tools=tools, snapshotter=lambda _t: snapshot, executor=executor,
                      simulate=lambda p: [p])


def _names(app):
    return [r.name for r in app.shown.values()]


async def _goto(app, pilot, name):
    t = app.query_one("#table", DataTable)
    t.move_cursor(row=_names(app).index(name))
    await pilot.pause(0.1)


async def test_browse_filter_and_search(tools, snapshot):
    app = _app(tools, snapshot)
    async with app.run_test(size=(170, 46)) as pilot:
        await pilot.pause(0.4)
        t = app.query_one("#table", DataTable)
        assert t.row_count == len(tools)
        assert "installed 7" in str(app.query_one("#top", Static).render())
        assert "nuclei" in str(app.query_one("#detail", Static).render())

        await pilot.press("f")                                  # installed
        assert t.row_count == 7 and app.state == "installed"
        await pilot.press("f")                                  # missing
        assert set(_names(app)) == {"zaproxy", "lynis", "auditctl"}
        await pilot.press("f", "f", "f")                        # recommended → upgradable → all
        assert app.state == "all" and t.row_count == len(tools)

        await pilot.press("slash")
        assert app.query_one("#filter", Input).has_focus
        await pilot.press("s", "q", "l")
        assert _names(app) == ["sqlmap"]
        await pilot.press("enter")
        assert t.has_focus and _names(app) == ["sqlmap"]
        await pilot.press("escape")
        assert t.row_count == len(tools) and app.search_text == ""


async def test_category_and_system_views(tools, snapshot):
    app = _app(tools, snapshot)
    async with app.run_test(size=(170, 46)) as pilot:
        await pilot.pause(0.4)
        ol = app.query_one("#groups", OptionList)
        ids = [ol.get_option_at_index(i).id for i in range(ol.option_count)]
        assert ids[:5] == ["h:c", "c:*", "c:Web", "c:Audit", "c:Basics"] and "s:apt" in ids
        ol.focus()
        ol.highlighted = ids.index("c:Audit")
        await pilot.pause(0.1)
        assert _names(app) == ["lynis", "auditctl"]
        ol.highlighted = ids.index("s:apt")
        await pilot.pause(0.1)
        assert set(_names(app)) == {"git", "openssh-server", "htop", "bash"}
        assert "SYSTEM" in str(app.query_one("#table", DataTable).border_title)
        await pilot.press("enter")
        assert app.query_one("#table", DataTable).has_focus


async def test_install_asks_for_confirmation(tools, snapshot):
    calls = []
    app = _app(tools, snapshot, calls)
    async with app.run_test(size=(170, 46)) as pilot:
        await pilot.pause(0.4)
        await _goto(app, pilot, "lynis")
        await pilot.press("i")
        await pilot.pause(0.2)
        assert isinstance(app.screen, Confirm) and app.screen.plan.allowed
        await pilot.press("n")                                  # cancel: nothing is run
        await pilot.pause(0.2)
        assert calls == [] and not isinstance(app.screen, Confirm)

        await pilot.press("i")
        await pilot.pause(0.2)
        await pilot.press("d")                                  # the old confirm key does nothing now
        await pilot.pause(0.2)
        assert calls == [] and isinstance(app.screen, Confirm)
        await pilot.press("y")
        await pilot.pause(0.4)
        assert isinstance(app.screen, Execution) and app.screen.exit_code == 0
        assert len(calls) == 1 and calls[0][0][-1] == "lynis"
        await pilot.press("enter")
        await pilot.pause(0.4)
        assert not isinstance(app.screen, Execution)


async def test_blocked_actions_are_not_run(tools, snapshot):
    calls = []
    app = _app(tools, snapshot, calls)
    async with app.run_test(size=(170, 46)) as pilot:
        await pilot.pause(0.4)
        for name, key in (("git", "d"), ("whatweb", "d"), ("lynis", "d")):
            await _goto(app, pilot, name)
            await pilot.press(key)
            await pilot.pause(0.3)
            assert isinstance(app.screen, Confirm) and not app.screen.plan.allowed, name
            await pilot.press("y")                              # "y" only closes it here
            await pilot.pause(0.2)
            assert not isinstance(app.screen, (Confirm, Execution)), name
        await _goto(app, pilot, "nuclei")                        # already installed: i does nothing
        await pilot.press("i")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, Confirm)
        assert calls == []


async def test_removal_and_help(tools, snapshot):
    calls = []
    app = _app(tools, snapshot, calls)
    async with app.run_test(size=(170, 46)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("question_mark")
        await pilot.pause(0.2)
        assert type(app.screen).__name__ == "Help"
        await pilot.press("x")
        await pilot.pause(0.2)
        await _goto(app, pilot, "sqlmap")
        await pilot.press("d")
        await pilot.pause(0.3)
        assert isinstance(app.screen, Confirm)
        await pilot.press("y")
        await pilot.pause(0.4)
        assert calls == [[["pipx", "uninstall", "sqlmap"]]]


async def test_upgrade(tools, snapshot):
    calls = []
    app = _app(tools, snapshot, calls)
    async with app.run_test(size=(170, 46)) as pilot:
        await pilot.pause(0.4)
        await _goto(app, pilot, "lynis")          # not installed: just a notification
        await pilot.press("u")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, Confirm)
        await _goto(app, pilot, "sqlmap")
        await pilot.press("u")
        await pilot.pause(0.3)
        assert isinstance(app.screen, Confirm)
        await pilot.press("y")
        await pilot.pause(0.4)
        assert calls == [[["pipx", "upgrade", "sqlmap"]]]


async def test_upgrade_all(tools, snapshot):
    calls = []
    app = _app(tools, snapshot, calls)
    async with app.run_test(size=(170, 46)) as pilot:
        await pilot.pause(0.4)
        await pilot.press("U")
        await pilot.pause(0.3)
        assert isinstance(app.screen, Confirm)
        await pilot.press("y")
        await pilot.pause(0.4)
        assert calls == [[["pipx", "upgrade-all"], ["uv", "tool", "upgrade", "--all"]]]
