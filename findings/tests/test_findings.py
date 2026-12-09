import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import findings  # noqa: E402

NUCLEI = "\n".join(json.dumps(z) for z in [
    {"template-id": "tls-version", "info": {"name": "TLS 1.0", "severity": "low"},
     "host": "https://example.com", "matched-at": "example.com:443", "extracted-results": ["tls10"]},
    {"template-id": "cve-x", "matcher-name": "v2", "host": "https://example.com",
     "info": {"name": "Vulnerable version", "severity": "critical", "description": "Description.",
              "reference": ["https://r.example/1"]}, "matched-at": "https://example.com/a"},
])
HTTPX = json.dumps({"url": "https://example.com", "status_code": 200, "title": "Title",
                    "webserver": "nginx", "tech": ["PHP", "jQuery"]})
NIKTO = json.dumps({"host": "example.com", "ip": "10.0.0.1", "port": "443", "vulnerabilities": [
    {"id": "999100", "method": "GET", "url": "/", "msg": "The X-Frame-Options header is missing."}]})
NMAP = """<?xml version="1.0"?><nmaprun><host><address addr="10.0.0.1" addrtype="ipv4"/>
<ports><port protocol="tcp" portid="22"><state state="open"/>
<service name="ssh" product="OpenSSH" version="9.9"/><script id="ssh-hostkey" output="key"/></port>
<port protocol="tcp" portid="81"><state state="closed"/></port></ports></host></nmaprun>"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path))
    monkeypatch.setenv("PROJECT", "p")
    (tmp_path / "p").mkdir()
    for name, text in (("n.jsonl", NUCLEI), ("h.json", HTTPX), ("k.json", NIKTO), ("s.xml", NMAP)):
        (tmp_path / name).write_text(text)
    return tmp_path


def test_format_detection():
    tool, n = findings.read(NUCLEI)
    assert tool == "nuclei" and [x["severity"] for x in n] == ["low", "critical"]
    assert n[1]["ref"] == "cve-x:v2" and "r.example" in n[1]["description"] and "tls10" in n[0]["evidence"]
    assert findings.read("[" + NUCLEI.replace("\n", ",") + "]")[1] == n      # also as a JSON array
    tool, n = findings.read(HTTPX)
    assert tool == "httpx" and "nginx" in n[0]["evidence"] and n[0]["severity"] == "info"
    tool, n = findings.read(NIKTO)
    assert tool == "nikto" and n[0]["target"] == "example.com:443" and n[0]["evidence"] == "GET /"
    tool, n = findings.read(NMAP)
    assert tool == "nmap" and len(n) == 1 and n[0]["title"] == "Open port 22/tcp (ssh OpenSSH 9.9)"
    with pytest.raises(ValueError):
        findings.read("plain text")


def test_import_without_duplicates_and_statuses(project, capsys):
    files = [str(project / x) for x in ("n.jsonl", "h.json", "k.json", "s.xml")]
    assert findings.main(["import", *files]) == 0
    assert findings.main(["import", files[0]]) == 0
    assert "0 new, 2 already known" in capsys.readouterr().out
    db = findings.open_db(project / "p" / "findings.db")
    rows = findings.search(db)
    assert len(rows) == 5 and rows[0]["severity"] == "critical"        # most severe first
    assert {r["title"] for r in findings.search(db, severity="low")} == {
        "Vulnerable version", "TLS 1.0", "The X-Frame-Options header is missing."}
    tls = next(r["id"] for r in rows if r["title"] == "TLS 1.0")
    assert findings.main(["mark", "false-positive", str(tls), "-n", "intentional"]) == 0
    assert findings.main(["severity", "high", str(rows[0]["id"])]) == 0
    db = findings.open_db(project / "p" / "findings.db")
    assert len(findings.search(db, include_closed=False)) == 4
    assert findings.search(db, status="false-positive")[0]["note"] == "intentional"
    assert findings.main(["import", files[0]]) == 0                    # re-import leaves the status alone
    assert findings.search(findings.open_db(project / "p" / "findings.db"), status="false-positive")
    with pytest.raises(SystemExit):
        findings.main(["mark", "confirmed", "999"])
    assert findings.main(["import", str(project / "missing.json")]) == 1


def test_manual_finding_and_report(project, capsys):
    findings.main(["import", str(project / "n.jsonl")])
    findings.main(["add", "Weak <password>", "-t", "10.0.0.1", "-s", "high", "-d", "admin/admin"])
    findings.main(["mark", "false-positive", "1"])
    capsys.readouterr()
    assert findings.main(["report", "-o", "-"]) == 0
    md = capsys.readouterr().out
    assert "| Critical | 1 |" in md and "Weak <password>" in md and "TLS 1.0" not in md
    assert findings.main(["report", "-f", "html", "--all"]) == 0
    out = next((project / "p" / "report").glob("findings-*.html"))
    h = out.read_text()
    assert "Weak &lt;password&gt;" in h and "TLS 1.0" in h
    assert findings.main(["summary"]) == 0 and findings.main(["show", "2"]) == 0 and findings.main([]) == 0


def test_import_warns_about_targets_outside_the_scope(project, capsys):
    folder = project / "p"
    one = {"tool": "t", "target": "https://example.com/x", "ref": "a"}
    two = {"tool": "t", "target": "10.9.9.9", "ref": "b"}
    assert findings.out_of_scope([one], folder) is None                 # no scope file
    assert findings.main(["import", str(project / "n.jsonl")]) == 0
    assert "scope not checked" in capsys.readouterr().out
    (folder / "scope.txt").write_text("# nothing yet\n")
    assert findings.out_of_scope([one], folder) is None                 # empty scope
    (folder / "scope.txt").write_text("example.com\n10.0.0.0/24\n")
    assert findings.out_of_scope([one, two], folder) == ["10.9.9.9"]
    assert findings.scope_warning([one], folder) == ""
    assert findings.main(["import", str(project / "n.jsonl"), str(project / "s.xml")]) == 0
    out = capsys.readouterr().out
    assert "OUTSIDE" not in out                                          # example.com and 10.0.0.1 are in scope
    (folder / "scope.txt").write_text("other.example.net\n")
    assert findings.main(["import", str(project / "s.xml")]) == 0
    assert "1 target OUTSIDE THE SCOPE: 10.0.0.1" in capsys.readouterr().out


def test_evidence_attachments_and_report(project, capsys):
    folder = project / "p"
    findings.main(["import", str(project / "n.jsonl")])
    shot = project / "shot one.png"
    shot.write_bytes(b"\x89PNG fake")
    (folder / "evidence").mkdir()
    (folder / "evidence" / "resp.txt").write_text("HTTP/1.1 200 <ok>\n")
    assert findings.main(["attach", "1", str(shot), str(folder / "evidence" / "resp.txt")]) == 0
    assert findings.main(["attach", "1", str(shot)]) == 0               # again: no duplicate
    db = findings.open_db(folder / "findings.db")
    assert findings.attachments(db) == {1: ["evidence/shot one.png", "evidence/resp.txt"]}
    assert (folder / "evidence" / "shot one.png").read_bytes() == b"\x89PNG fake"
    other = project / "elsewhere"
    other.mkdir()
    (other / "shot one.png").write_bytes(b"different")                  # same name, other content
    assert findings.attach(db, folder, 2, other / "shot one.png") == "evidence/finding2-shot one.png"
    assert findings.main(["attach", "99", str(shot)]) == 1 and findings.main(["attach", "1", "missing.png"]) == 1
    capsys.readouterr()
    findings.main(["show", "1"])
    assert "evidence/resp.txt" in capsys.readouterr().out
    assert findings.main(["report", "-f", "html", "--all"]) == 0 and findings.main(["report", "--all"]) == 0
    page = next((folder / "report").glob("*.html")).read_text()
    assert "<img src='../evidence/shot%20one.png'" in page and "HTTP/1.1 200 &lt;ok&gt;" in page
    md = next((folder / "report").glob("*.md")).read_text()
    assert "![shot one.png](../evidence/shot%20one.png)" in md and "Evidence: [resp.txt](../evidence/resp.txt)" in md
    assert findings.main(["report", "--all", "-o", str(project / "out" / "r.md")]) == 0
    assert "(../p/evidence/resp.txt)" in (project / "out" / "r.md").read_text()


def test_remove_and_restore(project, capsys):
    folder = project / "p"
    findings.main(["import", str(project / "n.jsonl")])
    (folder / "evidence").mkdir()
    (folder / "evidence" / "a.txt").write_text("x")
    findings.main(["attach", "1", str(folder / "evidence" / "a.txt")])
    findings.main(["mark", "confirmed", "1", "-n", "seen"])
    db = findings.open_db(folder / "findings.db")
    saved = findings.delete(db, 1)
    assert [r["id"] for r in findings.search(db)] == [2] and findings.attachments(db) == {}
    assert (folder / "evidence" / "a.txt").exists()                     # files are never deleted
    findings.restore(db, saved)
    back = db.execute("SELECT * FROM finding WHERE id=1").fetchone()
    assert back["status"] == "confirmed" and back["note"] == "seen"
    assert findings.attachments(db) == {1: ["evidence/a.txt"]}
    with pytest.raises(ValueError):
        findings.delete(db, 99)
    assert findings.main(["remove", "2", "99"]) == 1
    assert [r["id"] for r in findings.search(findings.open_db(folder / "findings.db"))] == [1]
