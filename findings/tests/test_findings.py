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
