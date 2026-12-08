import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scope  # noqa: E402

TEXT = """
# client
example.com
*.test.example.org
10.0.0.0/24
192.168.5.7
!admin.test.example.org
!10.0.0.200
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path))
    monkeypatch.setenv("PROJECT", "p")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "scope.txt").write_text(TEXT)
    return tmp_path / "p"


@pytest.mark.parametrize("target,expected", [
    ("example.com", True), ("https://example.com/login?x=1", True), ("EXAMPLE.com:8443", True),
    ("www.example.com", False),                    # without the asterisk only the exact domain counts
    ("api.test.example.org", True), ("test.example.org", True),
    ("admin.test.example.org", False),             # exclusion
    ("evilexample.com", False), ("example.com.evil.net", False),
    ("10.0.0.15", True), ("http://10.0.0.15:8080/", True), ("10.0.0.200", False), ("10.0.1.1", False),
    ("10.0.0.0/25", True), ("10.0.0.128/25", False),   # the second range contains the excluded address
    ("10.0.0.0/16", False), ("192.168.5.7", True), ("192.168.5.8", False), ("", False),
])
def test_check(target, expected):
    assert scope.check(target, scope.parse(TEXT))[0] is expected


def test_empty_scope_allows_nothing():
    assert scope.parse("# nothing\n").empty
    assert not scope.check("example.com", scope.parse(""))[0]


def test_invalid_entry():
    with pytest.raises(ValueError):
        scope.parse("not a domain!\n")


def test_targets_from_command(tmp_path):
    f = scope.targets_from_command
    assert f(["nuclei", "-u", "https://example.com", "-o", "result.json"]) == ["https://example.com"]
    assert f(["nmap", "-sV", "-p", "80,443", "10.0.0.5", "10.0.0.0/28"]) == ["10.0.0.5", "10.0.0.0/28"]
    assert f(["httpx", "-u=a.example.com,b.example.com"]) == ["a.example.com", "b.example.com"]
    assert f(["tool", "-l", "targets.txt", "-rate", "5"]) == []


def test_run_and_log(project, capsys):
    py = sys.executable
    assert scope.main(["run", "--", py, "-c", "import sys; sys.exit(3)", "example.com"]) == 3
    assert scope.main(["run", "--", py, "-c", "open('NO','w')", "http://elsewhere.net"]) == 2
    assert not Path("NO").exists()
    assert scope.main(["run", "--", py, "-c", "pass"]) == 2                     # no target
    assert scope.main(["run", "-t", "10.0.0.9", "--", py, "-c", "pass"]) == 0   # explicit target
    records = [json.loads(r) for r in (project / "log.jsonl").read_text().splitlines()]
    assert [z["outcome"] for z in records] == ["ran", "refused", "refused", "ran"]
    assert records[0]["exit_code"] == 3 and "elsewhere.net" in records[1]["reason"]
    capsys.readouterr()
    scope.main(["log"])
    assert capsys.readouterr().out.count("\n") == 4


def test_add_and_check_from_command_line(project, capsys):
    assert scope.main(["add", "New.Example.NET", "172.16.0.1/24", "example.com"]) == 0
    assert "already exists" in capsys.readouterr().out
    assert scope.main(["exclude", "172.16.0.50"]) == 0
    assert scope.main(["check", "new.example.net", "172.16.0.9"]) == 0
    assert scope.main(["check", "172.16.0.50"]) == 1
    with pytest.raises(SystemExit):
        scope.main(["add", "this is not a target"])
