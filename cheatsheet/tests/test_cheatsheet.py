import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cheatsheet as s  # noqa: E402

TEXT = """# comment
[Disk]
du -sh *  ## size of items
df -h

[Git]
git log --oneline | head  ## latest changes
echo "a ## b"  ## quotes with hashes
"""


@pytest.fixture(autouse=True)
def sheet(tmp_path, monkeypatch):
    f = tmp_path / "n.txt"
    f.write_text(TEXT)
    monkeypatch.setenv("CHEATSHEET", str(f))
    monkeypatch.setattr(s.shutil, "which", lambda _x: None)     # no fzf
    return f


def test_parsing_and_search():
    st = s.load()
    assert [(x.number, x.category, x.command, x.description) for x in st[:3]] == [
        (1, "Disk", "du -sh *", "size of items"), (2, "Disk", "df -h", ""),
        (3, "Git", "git log --oneline | head", "latest changes")]
    assert (st[3].command, st[3].description) == ('echo "a ## b"', "quotes with hashes")
    assert [x.number for x in s.search(st, ["DISK"])] == [1, 2]            # by category too
    assert [x.number for x in s.search(st, ["git", "changes"])] == [3]     # all words
    assert [x.number for x in s.search(st, [], "git")] == [3, 4]
    assert s.search(st, ["absent"]) == []


def test_add_and_remove(sheet):
    s.add("ls -la", "listing", "disk")             # into an existing category, case-insensitive
    s.add("htop", category="System")               # a new category at the end
    lines = sheet.read_text().splitlines()
    assert lines[lines.index("df -h") + 1] == "ls -la  ## listing"
    assert lines[-2:] == ["[System]", "htop"]
    assert [x.command for x in s.load() if x.category == "Disk"] == ["du -sh *", "df -h", "ls -la"]
    assert s.remove(2).command == "df -h"
    assert "df -h" not in sheet.read_text() and "# comment" in sheet.read_text()
    with pytest.raises(SystemExit):
        s.remove(99)


def test_pick():
    st = s.load()
    assert s.pick(s.search(st, ["changes"])) == "git log --oneline | head"   # one match: straight away
    assert s.pick(st, io.StringIO("2\n")) == "df -h"
    assert s.pick(st, io.StringIO("\n")) == ""
    assert s.pick([]) == ""


def test_command_line(capsys):
    assert s.main(["disk"]) == 0                          # no subcommand = search
    assert "du -sh *" in capsys.readouterr().out
    assert s.main(["nonexistent"]) == 1
    assert s.main(["pick", "changes"]) == 0
    assert capsys.readouterr().out.strip().endswith("git log --oneline | head")
    assert s.main(["zsh"]) == 0 and "bindkey '^Xs'" in capsys.readouterr().out
