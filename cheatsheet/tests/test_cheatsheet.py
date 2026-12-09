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
    monkeypatch.setenv("CHEATSHEET_CATALOG", "")                # tool catalog off unless a test turns it on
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


CATALOG = '''
["Web".alpha]
description = "Alpha does web things"
method = "go"

["Web".beta]
description = "Not installed"
method = "apt"

["Host audit".gamma-suite]
description = "Gamma suite"
method = "apt"
bin = ["gamma-cli", "gamma-extra"]

["Passwords".wordlists]
description = "A folder, not a command"
method = "manual"
bin = ["/usr/share/wordlists"]
'''


def test_tools_come_from_the_catalog(sheet, tmp_path, monkeypatch, capsys):
    catalog = tmp_path / "catalog.toml"
    catalog.write_text(CATALOG)
    monkeypatch.setenv("CHEATSHEET_CATALOG", str(catalog))
    installed = {"alpha", "gamma-extra"}
    monkeypatch.setattr(s, "find_tool", lambda n: n if n in installed else None)
    tools = s.tool_entries(start=5)
    assert [(e.number, e.category, e.command, e.description) for e in tools] == [
        (5, "Tools · Web", "alpha", "Alpha does web things"),
        (6, "Tools · Host audit", "gamma-extra", "Gamma suite")]          # first command that is installed
    everything = s.load()
    assert len(everything) == 6 and [e.line < 0 for e in everything] == [False] * 4 + [True] * 2
    assert len(s.load(with_tools=False)) == 4
    assert [e.command for e in s.search(everything, ["web"])] == ["alpha"]
    with pytest.raises(SystemExit):
        s.remove(5)                                              # generated entries are not in the file
    assert s.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "Tools · Web" in out and "2 installed tools" in out
    assert s.main(["list", "--own"]) == 0 and "Tools ·" not in capsys.readouterr().out
    installed.clear()                                            # uninstalling a tool drops it from the list
    assert s.tool_entries() == [] and len(s.load()) == 4
    catalog.write_text("not toml [")
    assert s.tool_entries() == []


HELP = """Banner v1.2 (c) somebody

usage: demo [-h] [-o FILE]
            target

options:
  -h, --help            show this help message and exit
  -o FILE, --output FILE
                        write the result to FILE. A second sentence
                        that continues here.
  -q: quiet mode
  --threads N           number of threads
  --threads to control concurrency, see above
  -v                    verbose
  -v                    verbose
"""


def test_options_and_usage_are_extracted():
    opts = s.options(HELP)
    assert opts == [("-h, --help", "show this help message and exit"),
                    ("-o FILE, --output FILE", "write the result to FILE"),
                    ("-q", "quiet mode"), ("--threads N", "number of threads"), ("-v", "verbose")]
    assert s.usage_line(HELP, "demo") == "demo [-h] [-o FILE]"
    assert s.options("no options here\n") == [] and s.usage_line("nothing", "demo") == ""
    long = s.options("  --" + "x" * 40 + "  " + "word " * 30)[0]
    assert len(long[0]) == 28 and long[0].endswith("…") and len(long[1]) == 64 and long[1].endswith("…")


def test_tool_view(sheet, tmp_path, monkeypatch, capsys):
    tool = tmp_path / "demo"
    tool.write_text("#!/bin/sh\ncat <<'X'\n" + HELP + "X\n")
    tool.chmod(0o755)
    monkeypatch.setattr(s, "find_tool", lambda n: str(tool) if n == "demo" else None)
    assert s.tool_help("demo").startswith("Banner v1.2") and s.tool_help("missing") == ""
    s.add("demo -q target", "quiet run", "Web")
    s.add("echo demonstration", "not a call of the tool")
    assert [e.command for e in s.own_for("demo", s.load())] == ["demo -q target"]
    assert s.main(["tool", "demo"]) == 0
    out = capsys.readouterr().out
    assert "usage: demo [-h] [-o FILE]" in out and "demo -q target" in out and "quiet run" in out
    assert "-o FILE, --output FILE  write the result to FILE" in out and "Banner" not in out
    assert s.main(["tool", "demo", "--full"]) == 0 and "Banner v1.2" in capsys.readouterr().out
    assert s.main(["tool", "missing"]) == 1


def test_help_never_hangs(tmp_path, monkeypatch):
    slow = tmp_path / "slow"
    slow.write_text("#!/bin/sh\necho started\nsleep 30\n")
    slow.chmod(0o755)
    monkeypatch.setattr(s, "find_tool", lambda n: str(slow))
    assert s.tool_help("slow", timeout=0.5) == "started"


def test_option_specs_and_build_command():
    text = """options:
  -h, --help            show help
  -p, --port N          the port
  -o FILE, --output FILE
                        where to write
  --input-file=FILE, -i  read targets from a file
  -l, --level {info,warn,fail}
                        minimum level
  -iL <inputfilename>   input from a list
  -v                    verbose
"""
    specs = {o.flag: o for o in s.option_specs(text)}
    assert list(specs) == ["--help", "--port", "--output", "--input-file", "--level", "-iL", "-v"]
    assert not specs["--help"].takes_value and not specs["-v"].takes_value
    assert (specs["--port"].placeholder, specs["--port"].joiner) == ("N", " ")
    assert (specs["--output"].placeholder, specs["--input-file"].joiner) == ("FILE", "=")
    assert specs["--level"].placeholder == "{info,warn,fail}" and specs["-iL"].placeholder == "<inputfilename>"
    chosen = [(specs["-v"], ""), (specs["--port"], "8443"), (specs["--output"], "my file.txt"),
              (specs["--input-file"], "t.txt"), (specs["--level"], "")]
    assert s.build_command("demo", chosen, " example.com ") == \
        "demo -v --port 8443 --output 'my file.txt' --input-file=t.txt --level example.com"
    assert s.build_command("demo", []) == "demo"


def test_build_interactively(sheet, tmp_path, monkeypatch):
    import io
    tool = tmp_path / "demo"
    tool.write_text("#!/bin/sh\ncat <<'X'\n" + HELP + "X\n")
    tool.chmod(0o755)
    monkeypatch.setattr(s, "find_tool", lambda n: str(tool) if n == "demo" else None)
    out = io.StringIO()
    answers = io.StringIO("2 5 99 x\nout.txt\nexample.com\nquiet run to a file\n")
    assert s.build_interactively("demo", answers, out) == 0
    shown = out.getvalue()
    assert "demo --output out.txt -v example.com" in shown and "skipped '99'" in shown and "Saved" in shown
    assert "demo --output out.txt -v example.com  ## quiet run to a file" in sheet.read_text()
    out = io.StringIO()
    assert s.build_interactively("demo", io.StringIO("\n\n\n"), out) == 0     # nothing chosen, not saved
    assert sheet.read_text().count("demo") == 1
    assert s.build_interactively("missing", io.StringIO(""), io.StringIO()) == 1


def test_ready_commands_follow_the_repository(sheet, tmp_path, monkeypatch, capsys):
    catalog = tmp_path / "catalog.toml"
    catalog.write_text(CATALOG)
    ready = tmp_path / "recipes.toml"
    ready.write_text('''[alpha]
"alpha --check {target}" = "check the target"
"alpha --version" = "its version"

[beta]
"beta run" = "only once beta is installed"
''')
    monkeypatch.setenv("CHEATSHEET_CATALOG", str(catalog))
    monkeypatch.setenv("CHEATSHEET_RECIPES", str(ready))
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.delenv("PROJECT", raising=False)
    installed = {"alpha"}
    monkeypatch.setattr(s, "find_tool", lambda n: n if n in installed else None)
    s.add("sudo beta --all", "mine, for beta", "Web")
    s.add("scope run -- alpha -x", "mine, for alpha", "Web")

    def generated():
        return [(e.command, e.line) for e in s.load() if e.line < 0]

    assert generated() == [("alpha", s.TOOL), ("alpha --check <target>", s.RECIPE), ("alpha --version", s.RECIPE)]
    assert s.calls("sudo beta --all") == "beta" and s.calls("scope run -- alpha -x") == "alpha"
    assert s.calls("FOO=1 alpha") == "alpha" and s.calls("") == ""
    assert [e.command for e in s.hidden_own()] == ["sudo beta --all"]           # beta is not installed
    own = [e.command for e in s.load() if e.line >= 0]
    assert "scope run -- alpha -x" in own and "sudo beta --all" not in own
    assert "sudo beta --all" in [e.command for e in s.load(with_tools=False)]   # the file itself is untouched
    assert [e.command for e in s.ready_for("alpha", s.load())] == ["alpha --check <target>", "alpha --version"]
    assert s.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "2 ready commands" in out and "left out because the tool is not installed: beta" in out
    with pytest.raises(SystemExit):
        s.remove(next(e.number for e in s.load() if e.line == s.RECIPE))

    (tmp_path / "projects" / "p").mkdir(parents=True)                            # an active project fills the target
    (tmp_path / "projects" / "p" / "project.toml").write_text('target = "example.com"\n')
    (tmp_path / "projects" / ".active").write_text("p\n")
    assert ("alpha --check example.com", s.RECIPE) in generated()

    installed.add("beta")                                                        # installing beta brings its commands
    assert ("beta run", s.RECIPE) in generated() and s.hidden_own() == []
    installed.clear()                                                            # removing everything removes them
    assert generated() == [] and len(s.hidden_own()) == 2
    ready.write_text("broken [")
    assert s.recipes() == {}
