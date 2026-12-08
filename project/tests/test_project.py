import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import project  # noqa: E402


@pytest.fixture(autouse=True)
def base(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path))
    monkeypatch.delenv("PROJECT", raising=False)
    return tmp_path


def test_new_project_and_active(base, capsys):
    assert project.main(["new", "client-a", "-t", "example.com", "-d", "External test"]) == 0
    d = base / "client-a"
    assert all((d / sub).is_dir() for sub in project.SUBDIRS)
    assert "example.com" in (d / "scope.txt").read_text()
    assert project.read_meta(d)["target"] == "example.com"
    assert project.active_name() == "client-a"
    project.main(["new", "another"])
    project.main(["use", "client-a"])
    capsys.readouterr()
    project.main(["list"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith("▶ client-a") and lines[0].strip().startswith("another")
    project.main(["path"])
    assert capsys.readouterr().out.strip() == str(d)


def test_errors(base):
    with pytest.raises(SystemExit):
        project.create("bad name")
    project.create("a")
    with pytest.raises(SystemExit):
        project.create("a")
    with pytest.raises(SystemExit):
        project.activate("missing")
    with pytest.raises(SystemExit):
        project.main(["path"])        # no active project


def test_variable_takes_precedence(base, monkeypatch):
    project.create("a"); project.create("b"); project.activate("a")
    monkeypatch.setenv("PROJECT", "b")
    assert project.project_dir().name == "b"


def test_tmux_commands(base):
    n = project.tmux_commands("k.a", base / "k.a", "10.0.0.1")
    assert n[0][:5] == ["tmux", "new-session", "-d", "-s", "k_a"]
    assert ["tmux", "set-environment", "-t", "k_a", "TARGET", "10.0.0.1"] in n
    assert [x[6] for x in n if x[1] == "new-window"] == ["scans", "notes"]
