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



def test_archive_and_reopen(base, capsys):
    import tarfile
    project.create("client-a", "example.com")
    project.activate("client-a")
    (base / "client-a" / "scans" / "out.json").write_text("{}")
    target = project.archive("", today="2026-12-09")
    assert target == base / ".archive" / "client-a-2026-12-09.tar.gz"
    with tarfile.open(target) as tar:
        names = tar.getnames()
        packed = tar.extractfile("client-a/project.toml").read().decode()
    assert "client-a/scans/out.json" in names and 'closed = "2026-12-09"' in packed
    meta = project.read_meta(base / "client-a")
    assert meta["closed"] == "2026-12-09" and meta["target"] == "example.com"
    assert project.active_name() == "" and (base / "client-a" / "scans" / "out.json").exists()
    assert [n for n, _ in project.projects()] == ["client-a"]        # the archive folder is not a project
    project.main(["list"])
    assert "closed 2026-12-09" in capsys.readouterr().out
    project.main(["reopen", "client-a"])
    assert "closed" not in project.read_meta(base / "client-a")
    with pytest.raises(SystemExit):
        project.archive("missing")
