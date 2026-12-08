from repository.detect import catalog_rows, deb_protected, filter_rows, inventory, path_source
from repository.system import parse_snap, parse_uv


def _by_name(tools, snapshot):
    return {r.name: r for r in catalog_rows(tools, snapshot)}


def test_source_is_recognised_from_the_path(snapshot):
    h = snapshot.home
    assert path_source(f"{h}/.local/bin/sqlmap", f"{h}/.local/share/pipx/venvs/sqlmap/bin/sqlmap",
                       snapshot) == ("pipx", "sqlmap")
    assert path_source(f"{h}/.local/bin/theHarvester",
                       f"{h}/.local/share/uv/tools/theharvester/bin/theHarvester",
                       snapshot) == ("uv", "theharvester")
    assert path_source("/snap/bin/chromium", "/usr/bin/snap", snapshot) == ("snap", "chromium")
    assert path_source("/usr/bin/dig", "/usr/bin/dig", snapshot) == ("apt", "bind9-dnsutils")
    assert path_source("/usr/local/bin/wpscan", "/usr/local/bin/wpscan", snapshot) == ("gem", "wpscan")
    assert path_source("/usr/local/bin/whatweb", "/opt/whatweb/whatweb", snapshot) == ("opt", "/opt/whatweb")
    assert path_source(f"{h}/go/bin/gau", f"{h}/go/bin/gau", snapshot) == ("go", f"{h}/go/bin/gau")
    assert path_source("/usr/local/bin/nuclei", "/usr/local/bin/nuclei", snapshot) == \
        ("binary", "/usr/local/bin/nuclei")
    assert path_source("/srv/x", "/srv/x", snapshot) == ("unknown", "")


def test_state_of_catalog_tools(tools, snapshot):
    r = _by_name(tools, snapshot)
    assert r["nuclei"].installed and r["nuclei"].source == "binary"
    assert r["sqlmap"].source == "pipx" and r["sqlmap"].version == "1.10"
    assert r["dig"].source == "apt" and r["dig"].package == "bind9-dnsutils" and r["dig"].version == "9.20"
    assert r["scapy"].installed and r["scapy"].source == "apt"        # check by package
    assert not r["lynis"].installed and r["lynis"].source == ""
    assert not r["zaproxy"].installed
    assert r["git"].protected


def test_snap_without_a_command_is_recognised_by_package(tools, snapshot):
    snapshot.snap["zaproxy"] = "2.16"
    r = _by_name(tools, snapshot)["zaproxy"]
    assert r.installed and r.source == "snap" and r.version == "2.16"


def test_protected_packages(snapshot):
    assert deb_protected("openssh-server", snapshot)
    assert deb_protected("bash", snapshot)                 # Essential
    assert deb_protected("linux-image-azure", snapshot)
    assert deb_protected("python3.14-minimal", snapshot)
    assert not deb_protected("htop", snapshot)
    assert not deb_protected("lynis", snapshot)


def test_inventory_by_source(snapshot):
    apt = {r.name: r for r in inventory(snapshot, "apt")}
    assert set(apt) == {"git", "openssh-server", "htop", "bash"}      # only those actually installed
    assert apt["openssh-server"].protected and not apt["htop"].protected
    pipx = {r.name: r for r in inventory(snapshot, "pipx")}
    assert pipx["uv"].protected and "sqlmap" in pipx["sqlmap"].description
    snap = {r.name: r for r in inventory(snapshot, "snap")}
    assert snap["snapd"].protected and snap["core26"].protected and not snap["chromium"].protected
    loc = {r.name: r for r in inventory(snapshot, "local")}
    assert loc["whatweb"].source == "opt" and loc["gau"].source == "go"
    assert loc["tmux"].protected
    assert inventory(snapshot, "uv")[0].version == "5.0.0"


def test_filtering(tools, snapshot):
    rows = catalog_rows(tools, snapshot)
    assert {r.name for r in filter_rows(rows, state="missing")} == {"zaproxy", "lynis", "auditctl"}
    assert {r.name for r in filter_rows(rows, state="recommended")} == {"zaproxy", "lynis", "auditctl"}
    assert all(r.installed for r in filter_rows(rows, state="installed"))
    assert [r.name for r in filter_rows(rows, "SQL")] == ["sqlmap"]
    assert [r.name for r in filter_rows(rows, "dnsutils")] == ["dig"]         # by package name
    assert {r.name for r in filter_rows(rows, "audit")} == {"lynis", "auditctl"}  # by category


def test_parsing_tool_output():
    assert parse_uv("theharvester v5.0.0\n- harvest-report\n- theHarvester\nruff v0.9\n- ruff\n") == {
        "theharvester": ("5.0.0", ("harvest-report", "theHarvester")), "ruff": ("0.9", ("ruff",))}
    assert parse_uv("") == {}
    assert parse_snap("Name  Version  Rev\nchromium  158.0  3610\ncups  2.4.20-1  1277\n") == {
        "chromium": "158.0", "cups": "2.4.20-1"}
