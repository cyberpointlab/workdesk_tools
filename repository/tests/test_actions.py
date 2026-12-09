import sys

from repository.actions import (_go_binary_name, install_plan, parse_simulation, remove_plan, run,
                                run_async, upgrade_all_plan, upgrade_plan)
from repository.detect import catalog_rows, inventory
from repository.model import Plan


def _tool(tools, name):
    return next(t for t in tools if t.id == name)


def _row(tools, snapshot, name):
    return next(r for r in catalog_rows(tools, snapshot) if r.name == name)


def test_install_plan_by_method(tools):
    apt = install_plan(_tool(tools, "lynis"))
    assert apt.allowed and apt.commands[0][-4:] == ["install", "-y", "--no-install-recommends", "lynis"]
    assert apt.commands[0][:2] == ["sudo", "-n"] and "DEBIAN_FRONTEND=noninteractive" in apt.commands[0]
    assert install_plan(_tool(tools, "sqlmap")).commands == [["pipx", "install", "sqlmap"]]
    assert install_plan(_tool(tools, "nuclei")).commands == \
        [["go", "install", "example.com/nuclei/cmd/nuclei@latest"]]
    assert install_plan(_tool(tools, "zaproxy")).commands[0][-3:] == ["install", "zaproxy", "--classic"]
    assert install_plan(_tool(tools, "wpscan")).commands[0][-4:] == \
        ["gem", "install", "wpscan", "--no-document"]


def test_manual_install_has_no_command(tools):
    p = install_plan(_tool(tools, "whatweb"))
    assert not p.allowed and "example.com/whatweb" in p.blocker


def test_service_gets_a_warning(tools):
    assert any("service" in w for w in install_plan(_tool(tools, "auditctl")).warnings)
    assert not install_plan(_tool(tools, "lynis")).warnings


def test_removal_by_source(tools, snapshot):
    sim = lambda p: [p]
    assert remove_plan(_row(tools, snapshot, "sqlmap"), snapshot, sim).commands == \
        [["pipx", "uninstall", "sqlmap"]]
    assert remove_plan(_row(tools, snapshot, "nuclei"), snapshot, sim).commands == \
        [["sudo", "-n", "rm", "--", "/usr/local/bin/nuclei"]]
    assert remove_plan(_row(tools, snapshot, "wpscan"), snapshot, sim).commands == \
        [["sudo", "-n", "gem", "uninstall", "-x", "wpscan"]]
    gau = next(r for r in inventory(snapshot, "local") if r.name == "gau")
    assert remove_plan(gau, snapshot, sim).commands == [["rm", "--", "/home/k/go/bin/gau"]]
    uv = inventory(snapshot, "uv")[0]
    assert remove_plan(uv, snapshot, sim).commands == [["uv", "tool", "uninstall", "theharvester"]]
    chromium = next(r for r in inventory(snapshot, "snap") if r.name == "chromium")
    assert remove_plan(chromium, snapshot, sim).commands == [["sudo", "-n", "snap", "remove", "chromium"]]


def test_apt_removal_removes_the_whole_package_and_warns(tools, snapshot):
    p = remove_plan(_row(tools, snapshot, "dig"), snapshot, lambda _p: ["bind9-dnsutils", "bind9-host"])
    assert p.allowed and p.commands[0][-3:] == ["remove", "-y", "bind9-dnsutils"]
    assert any("bind9-host" in w for w in p.warnings)
    assert any("whole package" in w for w in p.warnings)


def test_removal_blockers(tools, snapshot):
    sim = lambda p: [p]
    assert "Protected" in remove_plan(_row(tools, snapshot, "git"), snapshot, sim).blocker
    assert "Not installed" in remove_plan(_row(tools, snapshot, "lynis"), snapshot, sim).blocker
    assert "/opt/whatweb" in remove_plan(_row(tools, snapshot, "whatweb"), snapshot, sim).blocker
    ssh = next(r for r in inventory(snapshot, "apt") if r.name == "openssh-server")
    assert not remove_plan(ssh, snapshot, sim).allowed
    # an ordinary package whose removal would take a protected one with it
    htop = next(r for r in inventory(snapshot, "apt") if r.name == "htop")
    p = remove_plan(htop, snapshot, lambda _p: ["htop", "openssh-server"])
    assert not p.allowed and "openssh-server" in p.blocker and not p.commands
    assert remove_plan(htop, snapshot, sim).allowed


def test_parsing_the_apt_simulation():
    output = "Reading package lists...\nRemv htop [3.4]\nRemv libfoo1 [1.0] [bar:amd64 ]\nConf x\n"
    assert parse_simulation(output) == ["htop", "libfoo1"]
    assert parse_simulation("E: Unable to locate package x\n") == []


def test_running_stops_at_the_first_error():
    lines = []
    plan = Plan("t", commands=[[sys.executable, "-c", "print('first')"],
                               [sys.executable, "-c", "import sys; print('second'); sys.exit(3)"],
                               [sys.executable, "-c", "print('third')"]])
    assert run(plan, lines.append) == 3
    assert "first" in lines and "second" in lines and "third" not in lines
    assert run(Plan("t", commands=[["/no/such/command"]]), lines.append) == 127


async def test_async_running():
    lines = []
    plan = Plan("t", commands=[[sys.executable, "-c", "print('a'); print('b')"]])
    assert await run_async(plan, lines.append) == 0
    assert lines[1:] == ["a", "b"] and lines[0].startswith("$ ")


def test_upgrade_by_source(tools, snapshot):
    assert upgrade_plan(_row(tools, snapshot, "sqlmap"), snapshot).commands == [["pipx", "upgrade", "sqlmap"]]
    assert upgrade_plan(_row(tools, snapshot, "wpscan"), snapshot).commands == \
        [["sudo", "-n", "gem", "update", "wpscan", "--no-document"]]
    assert upgrade_plan(inventory(snapshot, "uv")[0], snapshot).commands == \
        [["uv", "tool", "upgrade", "theharvester"]]
    chromium = next(r for r in inventory(snapshot, "snap") if r.name == "chromium")
    assert upgrade_plan(chromium, snapshot).commands == [["sudo", "-n", "snap", "refresh", "chromium"]]
    dig = upgrade_plan(_row(tools, snapshot, "dig"), snapshot)
    assert dig.commands[0][-4:] == ["install", "-y", "--only-upgrade", "bind9-dnsutils"]
    assert any("whole package" in w for w in dig.warnings)
    # a protected package may be upgraded, just not removed
    assert upgrade_plan(_row(tools, snapshot, "git"), snapshot).allowed


def test_upgrade_without_a_source_is_blocked(tools, snapshot):
    assert "Not installed" in upgrade_plan(_row(tools, snapshot, "lynis"), snapshot).blocker
    p = upgrade_plan(_row(tools, snapshot, "whatweb"), snapshot)   # directory in /opt
    assert not p.allowed and "manually" in p.blocker and not p.commands
    gau = next(r for r in inventory(snapshot, "local") if r.name == "gau")
    assert not upgrade_plan(gau, snapshot).allowed   # outside the catalog: unknown Go module


def test_upgrade_of_a_go_binary_outside_go_bin(tools, snapshot):
    p = upgrade_plan(_row(tools, snapshot, "nuclei"), snapshot)
    assert p.commands == [
        ["env", "GOBIN=/home/k/.cache/repository/gobin", "go", "install", "example.com/nuclei/cmd/nuclei@latest"],
        ["sudo", "-n", "install", "-m", "755", "/home/k/.cache/repository/gobin/nuclei", "/usr/local/bin/nuclei"]]
    assert _go_binary_name("github.com/x/nuclei/v3/cmd/nuclei@v3.1.0") == "nuclei"
    assert _go_binary_name("github.com/x/tool/v2") == "tool"


def test_newer_version_mark_and_upgrade_all(tools, snapshot):
    from repository.detect import filter_rows
    from repository.system import parse_upgradable
    snapshot.upgradable = parse_upgradable(
        "Listing...\nbind9-dnsutils/resolute-updates 9.21 amd64 [upgradable from: 9.20]\n"
        "something/resolute 2 amd64 [upgradable from: 1]\n")
    assert snapshot.upgradable == {"bind9-dnsutils": "9.21", "something": "2"}
    rows = catalog_rows(tools, snapshot)
    assert [(r.name, r.newer) for r in filter_rows(rows, "", "upgradable")] == [("dig", "9.21")]
    p = upgrade_all_plan(rows, snapshot)
    assert p.commands[0][-4:] == ["install", "-y", "--only-upgrade", "bind9-dnsutils"]   # catalog tools only
    assert p.commands[1:] == [["pipx", "upgrade-all"], ["uv", "tool", "upgrade", "--all"]]
    snapshot.upgradable, snapshot.pipx, snapshot.uv = {}, {}, {}
    assert not upgrade_all_plan(catalog_rows(tools, snapshot), snapshot).allowed


def test_pipx_inject_follows_the_install():
    from repository.catalog import parse
    tool = parse('''["Web".demo]
description = "Needs a module it does not declare"
method = "pipx"
package = "demo"
inject = "setuptools<81 six"
''')[0]
    assert install_plan(tool).commands == [["pipx", "install", "demo"],
                                           ["pipx", "inject", "demo", "setuptools<81", "six"]]
