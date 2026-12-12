import logging
import re
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from core import paths
from core import tracker

XLSX_PATH = paths.XLSX_PATH
DESC_CHARS = 600

COLUMNS = {
    "applied": ("Date applied", 20, lambda r: _local(r["applied_at"])),
    "found": ("Date found", 20, lambda r: _local(r["date"])),
    "company": ("Company", 22, lambda r: r["company"]),
    "title": ("Job title", 38, lambda r: r["title"]),
    "site": ("Website", 14, lambda r: tracker.source_site(r["url"])),
    "score": ("Match score", 12, lambda r: r["score"]),
    "status": ("Status", 18, lambda r: r["status"]),
    "about": ("Job description", 70, lambda r: _short(r["description"])),
    "why": ("Why it matched / red flags", 50, lambda r: r["reasons"]),
    "url": ("Job link", 45, lambda r: r["url"]),
    "shot": ("Form screenshot", 40, lambda r: r["screenshot"]),
}
SHEETS = (
    ("Applied", ("applied",), "applied company title site score about why url shot".split()),
    ("Ready to submit", ("pending_approval", "approved"), "found company title site score about why url shot".split()),
    ("Manual queue", ("manual",), "found company title site score about why url".split()),
    ("Scored", ("new", "scored"), "found company title site score status about why url".split()),
    ("All jobs", None, "found company title site score status applied about url".split()),
)


def _local(iso):
    return datetime.fromisoformat(iso).astimezone().strftime("%d %b %Y %H:%M") if iso else ""


def _short(text):
    if not text:
        return ""
    flat = re.sub(r"\s+", " ", text).strip()
    return flat if len(flat) <= DESC_CHARS else flat[:DESC_CHARS].rsplit(" ", 1)[0] + " ..."


def _write_sheet(ws, rows, keys):
    ws.append([COLUMNS[k][0] for k in keys])
    for r in rows:
        ws.append([COLUMNS[k][2](r) for k in keys])
    for i, k in enumerate(keys, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = COLUMNS[k][1]
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="305496")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def export(conn, path=XLSX_PATH):
    all_rows = conn.execute("SELECT * FROM jobs ORDER BY COALESCE(applied_at, date) DESC, id DESC").fetchall()
    wb = Workbook()
    wb.remove(wb.active)
    for name, statuses, keys in SHEETS:
        rows = [r for r in all_rows if statuses is None or r["status"] in statuses]
        _write_sheet(wb.create_sheet(name), rows, keys)
    try:
        wb.save(path)
    except PermissionError:
        logging.warning("report: %s is open in Excel; close it so it can be updated", path)
        return False
    logging.info("report: wrote %d jobs to %s", len(all_rows), path)
    return True
