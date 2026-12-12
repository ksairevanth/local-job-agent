import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from core import paths

DB_PATH = paths.DB_PATH

STATUSES = ("new", "scored", "pending_approval", "approved", "applied", "skipped", "failed", "manual", "external", "needs_answers", "ready")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    url     TEXT NOT NULL UNIQUE,
    company TEXT,
    title   TEXT,
    score   INTEGER,
    status  TEXT NOT NULL DEFAULT 'new',
    date    TEXT NOT NULL,
    description TEXT,
    reasons TEXT,
    screenshot TEXT,
    applied_at TEXT
)
"""
NEW_COLUMNS = ("description", "reasons", "screenshot", "applied_at")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path=DB_PATH):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    have = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
    for col in NEW_COLUMNS:
        if col not in have:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
    return conn


def add_job(conn, url, company, title, description=None):
    cur = conn.execute(
        "INSERT OR IGNORE INTO jobs (url, company, title, date, description) VALUES (?, ?, ?, ?, ?)",
        (url, company, title, _now(), description),
    )
    conn.commit()
    return cur.lastrowid if cur.rowcount else None


def set_score(conn, job_id, score, reasons=None):
    conn.execute("UPDATE jobs SET score = ?, reasons = ?, "
                 "status = CASE WHEN status = 'manual' THEN 'manual' ELSE 'scored' END WHERE id = ?",
                 (score, reasons, job_id))
    conn.commit()


LIST_ORDERS = {"newest": "COALESCE(applied_at, date) DESC, id DESC", "score": "score DESC, id DESC"}


def list_jobs(conn, statuses=None, limit=15, order="newest", scored_only=False):
    where, params = [], []
    if statuses:
        where.append("status IN (%s)" % ",".join("?" * len(statuses)))
        params += list(statuses)
    if scored_only:
        where.append("score IS NOT NULL")
    sql = "SELECT * FROM jobs" + (" WHERE " + " AND ".join(where) if where else "")
    return conn.execute(f"{sql} ORDER BY {LIST_ORDERS[order]} LIMIT ?", params + [limit]).fetchall()


def set_description(conn, job_id, text):
    conn.execute("UPDATE jobs SET description = ? WHERE id = ?", (text, job_id))
    conn.commit()


def _where(ref):
    return ("id = ?", int(ref)) if str(ref).isdigit() else ("url = ?", ref)


def set_status(conn, ref, status):
    if status not in STATUSES:
        raise ValueError(f"unknown status: {status}")
    clause, value = _where(ref)
    cur = conn.execute(f"UPDATE jobs SET status = ? WHERE {clause}", (status, value))
    conn.commit()
    return cur.rowcount > 0


def mark_applied(conn, ref):
    clause, value = _where(ref)
    cur = conn.execute(f"UPDATE jobs SET status = 'applied', applied_at = ? WHERE {clause}", (_now(), value))
    conn.commit()
    return cur.rowcount > 0


def count_applied_today(conn):
    midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    since = midnight.astimezone(timezone.utc).isoformat(timespec="seconds")
    return conn.execute("SELECT COUNT(*) FROM jobs WHERE applied_at >= ?", (since,)).fetchone()[0]


def get_job(conn, ref):
    clause, value = _where(ref)
    return conn.execute(f"SELECT * FROM jobs WHERE {clause}", (value,)).fetchone()


def set_screenshot(conn, url, path):
    conn.execute("UPDATE jobs SET screenshot = ? WHERE url = ?", (str(path), url))
    conn.commit()


def get_by_status(conn, status):
    return conn.execute("SELECT * FROM jobs WHERE status = ? ORDER BY id", (status,)).fetchall()


def source_site(url):
    labels = urlparse(url).netloc.lower().split(":")[0].split(".")
    if len(labels) > 2 and labels[-2] in ("co", "com", "org", "net", "ac", "gov"):
        labels = labels[:-1]
    return labels[-2] if len(labels) > 1 else labels[0]


def main(argv):
    from core import report
    cmd, *args = argv or ["report"]
    conn = connect()
    if cmd == "applied" and args:
        print("marked applied" if mark_applied(conn, args[0]) else "job not found")
    elif cmd == "skip" and args:
        print("marked skipped" if set_status(conn, args[0], "skipped") else "job not found")
    elif cmd not in ("report", "status"):
        print("usage: python src\\agent.py status | report | applied <id|url> | skip <id|url>")
        return
    report.export(conn)
    counts = conn.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status").fetchall()
    print("jobs by status:", {r["status"]: r["n"] for r in counts}, "->", report.XLSX_PATH)


if __name__ == "__main__":
    main(sys.argv[1:])
