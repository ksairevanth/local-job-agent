import logging
import time
from datetime import date

from ddgs import DDGS

from jobs import find
from jobs import parse
from core import tracker

DEFAULT_MAX_QUERIES = 12
DEFAULT_RESULTS = 10
PAUSE_SECONDS = 3


def build_queries(criteria, today=None):
    roles = criteria.get("roles") or ["AI Engineer"]
    places = [p.replace("Remote", "").strip() or "India" for p in (criteria.get("locations") or ["India"])]
    cfg = criteria.get("search") or {}
    sites = [f"site:{s}" if s else "" for s in cfg.get("sites") or []]
    if not sites:
        return []
    combos = [f'{site} "{role}" {place}'.strip() for role in roles for place in places for site in sites]
    limit = cfg.get("max_queries", DEFAULT_MAX_QUERIES)
    start = (today or date.today()).toordinal() % len(combos)
    return [combos[(start + i) % len(combos)] for i in range(min(limit, len(combos)))]


def search(query, max_results):
    try:
        return list(DDGS().text(query, max_results=max_results))
    except Exception as e:
        logging.warning("search: '%s' failed (%s)", query[:50], type(e).__name__)
        return []


def remember_board(url, criteria):
    board = parse.board_of(url)
    if not board or board[0] not in find.enabled_sources(criteria) or board[1] in find.discovered_boards().get(board[0], []):
        return False
    fetch = find.FETCHERS[board[0]]
    try:
        fetch(board[1])
    except Exception:
        return False
    return find.add_discovered_board(*board)


def run(criteria=None, conn=None):
    criteria = criteria or find.load_criteria()
    conn = conn or tracker.connect()
    results = (criteria.get("search") or {}).get("max_results", DEFAULT_RESULTS)
    added, boards = [], 0
    for i, query in enumerate(build_queries(criteria)):
        if i:
            time.sleep(PAUSE_SECONDS)
        for hit in search(query, results):
            boards += remember_board(hit.get("href", ""), criteria)
            text = f"{hit.get('title', '')} {hit.get('body', '')}"
            if not find.location_matches(text, criteria):
                continue
            job_id = parse.save_job(conn, criteria, hit.get("href", ""), hit.get("title", ""))
            if job_id:
                added.append(job_id)
    logging.info("search: %d new jobs and %d new company boards from open-source web search", len(added), boards)
    return added


if __name__ == "__main__":
    from core import logsetup
    logsetup.setup(console=True)
    print(f"[search] {len(run())} new jobs")
