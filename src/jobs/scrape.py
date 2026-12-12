import logging
import random
import re
import time
from urllib.parse import urljoin, urlparse

import trafilatura
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from jobs import find
from core import tracker

BLOCKED = ("linkedin.", "indeed.", "naukri.", "glassdoor.")
MIN_TEXT_CHARS = 200
NAV_TIMEOUT_MS = 30000
DEFAULT_MAX_PAGES = 15
JUNK_LINK = re.compile(r"^(#|mailto:|tel:|javascript:)", re.I)


def allowed(url):
    host = urlparse(url).netloc.lower()
    return not any(b in host for b in BLOCKED)


def _pause():
    time.sleep(random.uniform(2, 4))


def extract_text(html):
    text = trafilatura.extract(html, include_comments=False, include_tables=False) or ""
    return text.strip()


def render(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except PlaywrightError:
        pass
    return page.content()


def page_text(page, url):
    if not allowed(url):
        return ""
    try:
        text = extract_text(render(page, url))
    except PlaywrightError as e:
        logging.warning("scrape: %s failed (%s)", urlparse(url).netloc, type(e).__name__)
        return ""
    return text if len(text) >= MIN_TEXT_CHARS else ""


def _scrape_cfg(criteria):
    return (criteria or {}).get("scrape") or {}


def enrich(conn, criteria=None, limit=None):
    limit = limit or _scrape_cfg(criteria).get("max_pages_per_run", DEFAULT_MAX_PAGES)
    rows = conn.execute(
        "SELECT * FROM jobs WHERE (description IS NULL OR description = '') "
        "AND status IN ('manual', 'new') AND url NOT LIKE '%greenhouse.io%' AND url NOT LIKE '%lever.co%' "
        "ORDER BY id").fetchall()
    rows = [r for r in rows if allowed(r["url"])][:limit]
    done = 0
    if not rows:
        return done
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        for i, job in enumerate(rows):
            if i:
                _pause()
            text = page_text(page, job["url"])
            if text:
                tracker.set_description(conn, job["id"], text)
                done += 1
        browser.close()
    logging.info("scrape: fetched %d/%d descriptions", done, len(rows))
    return done


def job_links(page, base_url, criteria):
    seen, out = set(), []
    for a in page.locator("a[href]").all():
        href = a.get_attribute("href") or ""
        lines = [ln.strip() for ln in a.inner_text().splitlines() if ln.strip()]
        text = lines[0] if lines else ""
        if not text or JUNK_LINK.match(href) or len(text) > 140:
            continue
        url = urljoin(base_url, href)
        if url not in seen and allowed(url) and find.title_matches(text, criteria):
            seen.add(url)
            out.append((text, url))
    return out


def discover(conn, criteria=None):
    criteria = criteria or find.load_criteria()
    pages = _scrape_cfg(criteria).get("career_pages") or []
    pages = [p for p in pages if allowed(p)]
    added = 0
    if not pages:
        return added
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        for i, url in enumerate(pages):
            if i:
                _pause()
            try:
                render(page, url)
                links = job_links(page, url, criteria)
            except PlaywrightError as e:
                logging.warning("scrape: careers page %s failed (%s)", urlparse(url).netloc, type(e).__name__)
                continue
            company = urlparse(url).netloc.split(".")[-2] if "." in urlparse(url).netloc else url
            for title, link in links:
                job_id = tracker.add_job(conn, link, company, title)
                if job_id:
                    tracker.set_status(conn, job_id, "manual")
                    added += 1
        browser.close()
    logging.info("scrape: discovered %d new jobs from %d careers pages", added, len(pages))
    return added


if __name__ == "__main__":
    from core import logsetup
    logsetup.setup(console=True)
    conn = tracker.connect()
    crit = find.load_criteria()
    print(f"[scrape] discovered {discover(conn, crit)} new jobs, fetched {enrich(conn, crit)} descriptions")
