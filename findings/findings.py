#!/usr/bin/env python3
"""findings: findings notebook. Imports tool output into the project database, tracks status, writes the report."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import shutil
import sqlite3
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scope"))
import scope as scope_tool  # noqa: E402
from workdesk import colour, plural, project_dir  # noqa: E402

SEVERITIES = ("critical", "high", "medium", "low", "info")
STATUSES = ("new", "confirmed", "false-positive", "fixed", "accepted")
_CLOSED = ("false-positive", "fixed")
_SEVERITY = {"critical": "critical", "high": "high", "medium": "medium", "low": "low",
             "info": "info", "informational": "info", "unknown": "info"}
_SEVERITY_COLOUR = {"critical": "1;35", "high": "1;31", "medium": "33", "low": "36", "info": "90"}
_SEVERITY_LABEL = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "info": "Info"}
_STATUS_LABEL = {"new": "new", "confirmed": "confirmed", "false-positive": "false positive",
                 "fixed": "fixed", "accepted": "accepted risk"}

SCHEMA = """CREATE TABLE IF NOT EXISTS finding (
  id INTEGER PRIMARY KEY, key TEXT UNIQUE, tool TEXT, target TEXT, ref TEXT, title TEXT,
  severity TEXT, description TEXT, evidence TEXT, status TEXT DEFAULT 'new', note TEXT DEFAULT '',
  first_seen TEXT, last_seen TEXT)"""


# ---------- reading tool output: every function returns a list of dicts ----------

def _f(tool, target, ref, title, severity="info", description="", evidence=""):
    return {"tool": tool, "target": str(target), "ref": str(ref), "title": str(title).strip(),
            "severity": severity if severity in SEVERITIES else "info",
            "description": (description or "").strip(), "evidence": (evidence or "").strip()}


def _json_records(text: str) -> list:
    """A JSON array, a single object or JSON Lines."""
    text = text.strip()
    if not text:
        return []
    try:
        d = json.loads(text)
        return d if isinstance(d, list) else [d]
    except json.JSONDecodeError:
        records = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        return records


def from_nuclei(records: list) -> list[dict]:
    out = []
    for z in records:
        info = z.get("info") or {}
        ref = z.get("template-id") or z.get("templateID") or "?"
        if z.get("matcher-name"):
            ref += ":" + z["matcher-name"]
        evidence = [f"matched: {z.get('matched-at') or z.get('matched') or ''}"]
        if z.get("extracted-results"):
            evidence.append("extracted: " + ", ".join(map(str, z["extracted-results"])))
        links = info.get("reference") or []
        description = (info.get("description") or "").strip()
        if links:
            description += "\nReferences: " + ", ".join(links if isinstance(links, list) else [links])
        out.append(_f("nuclei", z.get("host") or z.get("url") or z.get("matched-at") or "?", ref,
                      info.get("name") or ref, _SEVERITY.get(str(info.get("severity", "")).lower(), "info"),
                      description, "\n".join(evidence)))
    return out


def from_httpx(records: list) -> list[dict]:
    out = []
    for z in records:
        url = z.get("url") or z.get("input")
        if not url:
            continue
        parts = [f"status {z.get('status_code', z.get('status-code', '?'))}"]
        if z.get("title"):
            parts.append(f"title: {z['title']}")
        if z.get("webserver"):
            parts.append(f"server: {z['webserver']}")
        if z.get("tech"):
            parts.append("technologies: " + ", ".join(z["tech"]))
        out.append(_f("httpx", url, "web", "Live web server", "info", "", "; ".join(parts)))
    return out


def from_nikto(records: list) -> list[dict]:
    out = []
    for h in records:
        target = f"{h.get('host') or h.get('ip') or '?'}:{h.get('port', '')}".rstrip(":")
        for v in h.get("vulnerabilities") or []:
            message = v.get("msg") or "?"
            evidence = f"{v.get('method', '')} {v.get('url', '')}".strip()
            out.append(_f("nikto", target, f"{v.get('id', '?')}:{v.get('url', '')}", message[:110], "low",
                          message + (f"\nReferences: {v['references']}" if v.get("references") else ""), evidence))
    return out


def from_nmap(text: str) -> list[dict]:
    out = []
    for host in ET.fromstring(text).iter("host"):
        addr = host.find("address")
        name = host.find("hostnames/hostname")
        target = (name.get("name") if name is not None else None) or (addr.get("addr") if addr is not None else "?")
        for port in host.iter("port"):
            state = port.find("state")
            if state is None or state.get("state") != "open":
                continue
            s = port.find("service")
            service = " ".join(x for x in ((s.get("name"), s.get("product"), s.get("version"))
                                           if s is not None else ()) if x)
            ref = f"{port.get('portid')}/{port.get('protocol')}"
            scripts = [f"{sc.get('id')}: {(sc.get('output') or '').strip()}" for sc in port.findall("script")]
            out.append(_f("nmap", target, ref, f"Open port {ref}" + (f" ({service})" if service else ""),
                          "info", "", "\n".join(scripts)))
    return out


def read(text: str, tool: str = "") -> tuple[str, list[dict]]:
    """Detect the format and return (tool, findings). ValueError if the format is unknown."""
    if tool == "nmap" or (not tool and "<nmaprun" in text[:2000]):
        return "nmap", from_nmap(text)
    records = [z for z in _json_records(text) if isinstance(z, dict)]
    if not tool and records:
        z = records[0]
        tool = "nuclei" if ("template-id" in z or "templateID" in z) else \
            "nikto" if "vulnerabilities" in z else \
            "httpx" if ("status_code" in z or "webserver" in z or "status-code" in z) else ""
    if tool == "nuclei":
        return tool, from_nuclei(records)
    if tool == "nikto":
        return tool, from_nikto(records)
    if tool == "httpx":
        return tool, from_httpx(records)
    raise ValueError("unrecognised format (supported: nuclei and httpx JSON/JSONL, nikto JSON, nmap XML)")


# ---------- database ----------

ATTACHMENTS = """CREATE TABLE IF NOT EXISTS attachment (
  id INTEGER PRIMARY KEY, finding_id INTEGER NOT NULL, path TEXT NOT NULL, UNIQUE (finding_id, path))"""
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")
TEXT_TYPES = (".txt", ".log", ".json", ".jsonl", ".xml", ".csv", ".md", ".http", ".out")
INLINE_LIMIT = 20_000        # bytes of a text attachment shown inside the HTML report


def open_db(path: Path | str) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute(SCHEMA)
    db.execute(ATTACHMENTS)
    return db


def out_of_scope(findings: list[dict], folder: Path) -> list[str] | None:
    """Targets among the findings that the project's scope does not cover.

    None means there is nothing to check against: the scope is empty or unreadable.
    """
    try:
        rules = scope_tool.parse((folder / "scope.txt").read_text())
    except (OSError, ValueError):
        return None
    if rules.empty:
        return None
    return sorted({f["target"] for f in findings if not scope_tool.check(f["target"], rules)[0]})


def scope_warning(findings: list[dict], folder: Path) -> str:
    """One line to show after an import, or an empty string when every target is in scope."""
    outside = out_of_scope(findings, folder)
    if outside is None:
        return "scope not checked: the project's scope is empty" if findings else ""
    if not outside:
        return ""
    shown = ", ".join(outside[:5]) + (f" and {len(outside) - 5} more" if len(outside) > 5 else "")
    return f"{plural(len(outside), 'target')} OUTSIDE THE SCOPE: {shown}"


def attach(db: sqlite3.Connection, folder: Path, finding_id: int, file: Path | str) -> str:
    """Attach a file to a finding as evidence. Files from outside the project are copied into evidence/.

    Returns the path stored, relative to the project folder.
    """
    if not db.execute("SELECT 1 FROM finding WHERE id=?", (finding_id,)).fetchone():
        raise ValueError(f"finding {finding_id} does not exist")
    source = Path(file).expanduser()
    if not source.is_absolute():
        source = (Path.cwd() / source) if (Path.cwd() / source).is_file() else folder / source
    if not source.is_file():
        raise ValueError(f"{file}: no such file")
    source, root = source.resolve(), folder.resolve()
    if root in source.parents:
        stored = source
    else:
        (root / "evidence").mkdir(exist_ok=True)
        stored = root / "evidence" / source.name
        if stored.exists() and stored.read_bytes() != source.read_bytes():
            stored = root / "evidence" / f"finding{finding_id}-{source.name}"
        if not stored.exists():
            shutil.copy2(source, stored)
    relative = stored.relative_to(root).as_posix()
    db.execute("INSERT OR IGNORE INTO attachment (finding_id, path) VALUES (?, ?)", (finding_id, relative))
    db.commit()
    return relative


def delete(db: sqlite3.Connection, finding_id: int) -> dict:
    """Remove a finding and its attachment records (the files stay). Returns what restore() needs."""
    row = db.execute("SELECT * FROM finding WHERE id=?", (finding_id,)).fetchone()
    if row is None:
        raise ValueError(f"finding {finding_id} does not exist")
    saved = {"finding": dict(row), "files": attachments(db).get(finding_id, [])}
    db.execute("DELETE FROM attachment WHERE finding_id=?", (finding_id,))
    db.execute("DELETE FROM finding WHERE id=?", (finding_id,))
    db.commit()
    return saved


def restore(db: sqlite3.Connection, saved: dict) -> None:
    """Put back a finding removed with delete(), under its old number."""
    finding = saved["finding"]
    columns = ", ".join(finding)
    db.execute(f"INSERT INTO finding ({columns}) VALUES ({', '.join('?' * len(finding))})", list(finding.values()))
    for path in saved["files"]:
        db.execute("INSERT OR IGNORE INTO attachment (finding_id, path) VALUES (?, ?)", (finding["id"], path))
    db.commit()


def attachments(db: sqlite3.Connection) -> dict[int, list[str]]:
    """Attached files per finding id, as paths relative to the project folder."""
    result: dict[int, list[str]] = {}
    for row in db.execute("SELECT finding_id, path FROM attachment ORDER BY id"):
        result.setdefault(row["finding_id"], []).append(row["path"])
    return result


def key(f: dict) -> str:
    return hashlib.sha1("\x1f".join((f["tool"], f["target"], f["ref"])).encode()).hexdigest()


def save(db: sqlite3.Connection, findings: list[dict], now: str = "") -> tuple[int, int]:
    """Store findings; for known ones only refresh 'last seen'. Returns (new, known)."""
    now = now or dt.datetime.now().isoformat(timespec="seconds")
    new = known = 0
    for f in findings:
        k = key(f)
        if db.execute("SELECT 1 FROM finding WHERE key=?", (k,)).fetchone():
            db.execute("UPDATE finding SET last_seen=?, evidence=? WHERE key=?", (now, f["evidence"], k))
            known += 1
        else:
            db.execute("INSERT INTO finding (key,tool,target,ref,title,severity,description,evidence,"
                       "first_seen,last_seen) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (k, f["tool"], f["target"], f["ref"], f["title"], f["severity"], f["description"],
                        f["evidence"], now, now))
            new += 1
    db.commit()
    return new, known


_ORDER = "CASE severity " + " ".join(f"WHEN '{s}' THEN {i}" for i, s in enumerate(SEVERITIES)) + " END"


def search(db, status="", severity="", target="", text="", include_closed=True) -> list[sqlite3.Row]:
    conditions, args = [], []
    if status:
        conditions.append("status=?"); args.append(status)
    elif not include_closed:
        conditions.append("status NOT IN ('false-positive','fixed')")
    if severity:
        conditions.append(f"{_ORDER} <= ?"); args.append(SEVERITIES.index(severity))
    if target:
        conditions.append("target LIKE ?"); args.append(f"%{target}%")
    if text:
        conditions.append("(title LIKE ? OR ref LIKE ? OR description LIKE ? OR target LIKE ?)")
        args += [f"%{text}%"] * 4
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    return db.execute(f"SELECT * FROM finding{where} ORDER BY {_ORDER}, target, id", args).fetchall()


# ---------- report ----------

def report_md(rows: list, project: str, date: str, attached: dict | None = None, base: str = "..") -> str:
    """attached: files per finding id; base: path from the report file to the project folder."""
    attached = attached or {}
    t = [f"# Findings report: {project}", "", f"Date: {date}  ", f"Number of findings: {len(rows)}", "",
         "## Summary", "", "| Severity | Count |", "|---|---|"]
    t += [f"| {_SEVERITY_LABEL[x]} | {sum(r['severity'] == x for r in rows)} |" for x in SEVERITIES]
    t += ["", "## Findings", ""]
    for r in rows:
        t += [f"### {r['id']}. {r['title']}", "",
              f"- **Severity:** {_SEVERITY_LABEL[r['severity']]}", f"- **Target:** `{r['target']}`",
              f"- **Status:** {_STATUS_LABEL[r['status']]}", f"- **Source:** {r['tool']} (`{r['ref']}`)",
              f"- **First seen:** {r['first_seen'][:10]}, last seen {r['last_seen'][:10]}", ""]
        if r["description"]:
            t += [r["description"], ""]
        if r["evidence"]:
            t += ["```", r["evidence"], "```", ""]
        if r["note"]:
            t += [f"**Note:** {r['note']}", ""]
        for path in attached.get(r["id"], []):
            link = f"{base}/{path}".replace(" ", "%20")
            name = Path(path).name
            t += [f"![{name}]({link})" if path.lower().endswith(IMAGE_TYPES) else f"Evidence: [{name}]({link})", ""]
    return "\n".join(t).rstrip() + "\n"


def _attachment_html(path: str, base: str, folder: Path | None) -> str:
    e = html.escape
    link, name = e(f"{base}/{path}".replace(" ", "%20"), quote=True), e(Path(path).name)
    if path.lower().endswith(IMAGE_TYPES):
        return f"<figure><a href='{link}'><img src='{link}' alt='{name}'></a><figcaption>{name}</figcaption></figure>"
    file = folder / path if folder else None
    if file and path.lower().endswith(TEXT_TYPES) and file.is_file() and file.stat().st_size <= INLINE_LIMIT:
        return f"<p class=f><a href='{link}'>{name}</a></p><pre>{e(file.read_text(errors='replace'))}</pre>"
    return f"<p class=f>Evidence: <a href='{link}'>{name}</a></p>"


def report_html(rows: list, project: str, date: str, attached: dict | None = None, base: str = "..",
                folder: Path | None = None) -> str:
    """attached and base as in report_md; folder lets small text attachments be shown inline."""
    attached = attached or {}
    e = html.escape
    colours = {"critical": "#7b1fa2", "high": "#c62828", "medium": "#ef6c00", "low": "#1565c0", "info": "#607d8b"}
    d = ["<!DOCTYPE html><html lang=en><meta charset=utf-8>", f"<title>Findings: {e(project)}</title>",
         "<style>body{font:15px/1.5 system-ui,sans-serif;max-width:900px;margin:2em auto;padding:0 1em;color:#222}"
         "h2{border-bottom:1px solid #ccc}article{border-left:5px solid #999;padding:.2em 1em;margin:1.2em 0;"
         "break-inside:avoid}pre{background:#f4f4f4;padding:.7em;white-space:pre-wrap;word-break:break-all}"
         "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.3em .8em}"
         ".t{color:#fff;padding:.1em .6em;border-radius:3px;font-size:.85em}"
         "figure{margin:1em 0}img{max-width:100%;border:1px solid #ccc}figcaption,.f{font-size:.85em;color:#555}"
         "</style>",
         f"<h1>Findings report: {e(project)}</h1><p>Date: {e(date)} · Number of findings: {len(rows)}</p>",
         "<h2>Summary</h2><table><tr><th>Severity<th>Count"]
    d += [f"<tr><td>{_SEVERITY_LABEL[x]}<td>{sum(r['severity'] == x for r in rows)}" for x in SEVERITIES]
    d.append("</table><h2>Findings</h2>")
    for r in rows:
        d.append(f"<article style='border-color:{colours[r['severity']]}'><h3>{r['id']}. {e(r['title'])}</h3>"
                 f"<p><span class=t style='background:{colours[r['severity']]}'>{_SEVERITY_LABEL[r['severity']]}</span> "
                 f"<code>{e(r['target'])}</code> · {_STATUS_LABEL[r['status']]} · {e(r['tool'])} "
                 f"(<code>{e(r['ref'])}</code>)</p>"
                 + (f"<p>{e(r['description']).replace(chr(10), '<br>')}</p>" if r["description"] else "")
                 + (f"<pre>{e(r['evidence'])}</pre>" if r["evidence"] else "")
                 + (f"<p><b>Note:</b> {e(r['note'])}</p>" if r["note"] else "")
                 + "".join(_attachment_html(p, base, folder) for p in attached.get(r["id"], [])) + "</article>")
    return "\n".join(d) + "\n</html>\n"


def write_report(db: sqlite3.Connection, rows: list, folder: Path, fmt: str, date: str,
                 output: Path | None) -> str:
    """Report text with evidence links that work from where the report file will be."""
    base = os.path.relpath(folder, output.parent) if output else ".."
    files = attachments(db)
    if fmt == "html":
        return report_html(rows, folder.name, date, files, base, folder)
    return report_md(rows, folder.name, date, files, base)


# ---------- command line ----------

def _print_rows(rows: list) -> None:
    if not rows:
        print("(no findings)")
        return
    for r in rows:
        closed = r["status"] in _CLOSED
        print(f"{r['id']:>4}  {colour(_SEVERITY_LABEL[r['severity']].ljust(8), _SEVERITY_COLOUR[r['severity']])} "
              f"{r['status']:<14} {r['target'][:38]:<38} "
              f"{colour(r['title'][:70], '90') if closed else r['title'][:70]}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="findings", description="Findings notebook for the active project.")
    p.add_argument("-p", "--project", default="", help="project (default: the active one)")
    sp = p.add_subparsers(dest="command")
    x = sp.add_parser("import", help="import tool output (nuclei, httpx, nikto JSON; nmap XML)")
    x.add_argument("files", nargs="+")
    x.add_argument("-t", "--tool", choices=("nuclei", "httpx", "nikto", "nmap"), default="",
                   help="format, if it is not detected automatically")
    x = sp.add_parser("add", help="record a finding by hand")
    x.add_argument("title")
    x.add_argument("-t", "--target", required=True)
    x.add_argument("-s", "--severity", choices=SEVERITIES, default="medium")
    x.add_argument("-d", "--description", default="")
    x.add_argument("-e", "--evidence", default="")
    for name, text in (("list", "list findings"), ("report", "report in Markdown or HTML")):
        x = sp.add_parser(name, help=text)
        x.add_argument("text", nargs="?", default="")
        x.add_argument("--status", choices=STATUSES, default="")
        x.add_argument("-s", "--severity", choices=SEVERITIES, default="", help="this severity and above")
        x.add_argument("-t", "--target", default="")
        x.add_argument("--all", action="store_true", help="include false positives and fixed findings")
        if name == "report":
            x.add_argument("-f", "--format", choices=("md", "html"), default="md")
            x.add_argument("-o", "--output", default="", help="file (default: report/findings-DATE)")
    x = sp.add_parser("show", help="one finding in full")
    x.add_argument("id", type=int)
    x = sp.add_parser("remove", help="delete findings for good (a later import of the same result adds it again)")
    x.add_argument("id", type=int, nargs="+")
    x = sp.add_parser("attach", help="attach evidence files (screenshots, output) to a finding")
    x.add_argument("id", type=int)
    x.add_argument("files", nargs="+")
    x = sp.add_parser("mark", help="change status: " + ", ".join(STATUSES))
    x.add_argument("status", choices=STATUSES)
    x.add_argument("id", type=int, nargs="+")
    x.add_argument("-n", "--note", default=None)
    x = sp.add_parser("note", help="attach a note to a finding")
    x.add_argument("id", type=int)
    x.add_argument("text")
    x = sp.add_parser("severity", help="correct the severity of findings")
    x.add_argument("severity", choices=SEVERITIES)
    x.add_argument("id", type=int, nargs="+")
    sp.add_parser("summary", help="counts by severity and status")
    a = p.parse_args(argv)

    folder = project_dir(a.project)
    db = open_db(folder / "findings.db")
    if a.command == "import":
        code = 0
        for d in a.files:
            try:
                tool, findings = read(Path(d).read_text(errors="replace"), a.tool)
            except (OSError, ValueError, ET.ParseError) as e:
                print(f"{d}: {e}", file=sys.stderr)
                code = 1
                continue
            new, known = save(db, findings)
            print(f"{d}: {tool}, {new} new, {known} already known")
            warning = scope_warning(findings, folder)
            if warning:
                print(colour(f"  ! {warning}", "1;33"))
        return code
    if a.command == "remove":
        code = 0
        for i in a.id:
            try:
                print(f"Removed finding {i}: {delete(db, i)['finding']['title']}")
            except ValueError as e:
                print(f"findings: {e}", file=sys.stderr)
                code = 1
        return code
    if a.command == "attach":
        code = 0
        for file in a.files:
            try:
                print(f"Attached to finding {a.id}: {attach(db, folder, a.id, file)}")
            except ValueError as e:
                print(f"findings: {e}", file=sys.stderr)
                code = 1
        return code
    if a.command == "add":
        f = _f("manual", a.target, a.title, a.title, a.severity, a.description, a.evidence)
        new, _ = save(db, [f])
        print("Recorded." if new else "That finding already exists.")
    elif a.command in (None, "list"):
        if a.command is None:
            rows = search(db, include_closed=False)
        else:
            rows = search(db, a.status, a.severity, a.target, a.text, a.all)
        _print_rows(rows)
        print(f"\n{plural(len(rows), 'finding')} · project {folder.name}")
    elif a.command == "show":
        r = db.execute("SELECT * FROM finding WHERE id=?", (a.id,)).fetchone()
        if not r:
            raise SystemExit(f"Finding {a.id} does not exist.")
        print(colour(f"{r['id']}. {r['title']}", "1"))
        print(f"  severity: {_SEVERITY_LABEL[r['severity']]}\n  status:   {_STATUS_LABEL[r['status']]}\n"
              f"  target:   {r['target']}\n  source:   {r['tool']} ({r['ref']})\n"
              f"  seen:     {r['first_seen']} … {r['last_seen']}")
        for field in ("description", "evidence", "note"):
            if r[field]:
                print(f"\n  {field}:\n    " + r[field].replace("\n", "\n    "))
        files = attachments(db).get(r["id"], [])
        if files:
            print("\n  attached:\n    " + "\n    ".join(files))
    elif a.command in ("mark", "severity", "note"):
        ids = a.id if isinstance(a.id, list) else [a.id]
        unknown = [i for i in ids if not db.execute("SELECT 1 FROM finding WHERE id=?", (i,)).fetchone()]
        if unknown:
            raise SystemExit("No such finding: " + ", ".join(map(str, unknown)))
        for i in ids:
            if a.command == "mark":
                db.execute("UPDATE finding SET status=? WHERE id=?", (a.status, i))
                if a.note is not None:
                    db.execute("UPDATE finding SET note=? WHERE id=?", (a.note, i))
            elif a.command == "severity":
                db.execute("UPDATE finding SET severity=? WHERE id=?", (a.severity, i))
            else:
                db.execute("UPDATE finding SET note=? WHERE id=?", (a.text, i))
        db.commit()
        print(f"Updated: {len(ids)}")
    elif a.command == "summary":
        print(colour(f"Project {folder.name}", "1"))
        print("            " + "".join(f"{s:>16}" for s in STATUSES) + f"{'total':>9}")
        for sev in SEVERITIES:
            counts = [db.execute("SELECT COUNT(*) FROM finding WHERE severity=? AND status=?", (sev, s)).fetchone()[0]
                      for s in STATUSES]
            print(colour(f"  {_SEVERITY_LABEL[sev]:<10}", _SEVERITY_COLOUR[sev])
                  + "".join(f"{n or '·':>16}" for n in counts) + f"{sum(counts):>9}")
    elif a.command == "report":
        rows = search(db, a.status, a.severity, a.target, a.text, a.all)
        date = dt.date.today().isoformat()
        output = None if a.output == "-" else \
            Path(a.output) if a.output else folder / "report" / f"findings-{date}.{a.format}"
        text = write_report(db, rows, folder, a.format, date, output)
        if output is None:
            sys.stdout.write(text)
            return 0
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text)
        print(f"Report with {plural(len(rows), 'finding')}: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
