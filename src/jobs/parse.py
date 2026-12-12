import re
from urllib.parse import urlparse

from core import tracker
from jobs import find

GREENHOUSE = re.compile(r"greenhouse\.io/([^/?#]+)/jobs/(\d+)")
LEVER = re.compile(r"jobs\.lever\.co/([^/?#]+)/([0-9a-f-]{20,})")
GREENHOUSE_BOARD = re.compile(r"greenhouse\.io/([a-z0-9][\w-]*)(?:[/?#]|$)", re.I)
LEVER_BOARD = re.compile(r"jobs\.lever\.co/([a-z0-9][\w-]*)(?:[/?#]|$)", re.I)
NOT_BOARDS = {"embed", "v1", "boards", "job_board", "jobs"}
LISTING_TITLE = re.compile(r"\bjobs\b.*\b(in|at|near)\b|\d{1,3}(?:,\d{3})+|\d[\d,]*\+?\s*(open roles|jobs|job vacancies|vacancies)|open jobs|jobs today", re.I)
BLOCKED = ("linkedin.", "indeed.", "naukri.", "glassdoor.")
MD_LINK = re.compile(r"\[([^\]]{4,700})\]\((https?://[^)\s]+)\)")
AGO = re.compile(r"\b(ago|today|yesterday|just now)\b", re.I)
YEARS = re.compile(r"(\d+)\s*\+?\s*(?:-\s*\d+\s*)?years?", re.I)
TITLE_SEPARATORS = (" – ", " — ", " | ", " - ", " at ")


def allowed(url):
    host = urlparse(url).netloc.lower()
    return bool(host) and not any(b in host for b in BLOCKED)


def is_ats_job_url(url):
    return bool(GREENHOUSE.search(url) or LEVER.search(url))


def board_of(url):
    for kind, pattern in (("greenhouse", GREENHOUSE_BOARD), ("lever", LEVER_BOARD)):
        m = pattern.search(url)
        if m and m.group(1).lower() not in NOT_BOARDS:
            return kind, m.group(1)
    return None


def company_from_url(url):
    m = GREENHOUSE.search(url) or LEVER.search(url)
    if m:
        return m.group(1)
    host = urlparse(url).netloc.lower().removeprefix("www.")
    parts = host.split(".")
    return parts[-2] if len(parts) >= 2 else host


def split_title(text):
    text = re.sub(r"^job application for\s+", "", text, flags=re.I)
    for sep in TITLE_SEPARATORS:
        role, found, company = text.rpartition(sep)
        if found and role and company:
            return role.strip(), company.strip()
    return text.strip(), ""


def save_job(conn, criteria, url, title, company="", description=None):
    if not url or not allowed(url) or LISTING_TITLE.search(title) or not find.title_matches(title, criteria):
        return None
    role, from_title = split_title(title)
    job_id = tracker.add_job(conn, url, company or from_title or company_from_url(url), role, description)
    if job_id and not (is_ats_job_url(url) and tracker.source_site(url) in find.enabled_sources(criteria)):
        tracker.set_status(conn, job_id, "manual")
    return job_id


def cards_from_markdown(markdown):
    seen, out = set(), []
    for text, url in MD_LINK.findall(markdown or ""):
        if url in seen:
            continue
        seen.add(url)
        lines = [ln.strip().lstrip("#").strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            continue
        company = lines[2] if len(lines) > 2 and AGO.search(lines[1]) else ""
        details = " ".join(lines[1:])
        years = YEARS.search(details)
        out.append({"title": lines[0], "company": company, "url": url, "details": details,
                    "years": int(years.group(1)) if years else None})
    return out
