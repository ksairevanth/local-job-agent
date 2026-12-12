import logging
import os

import requests
from apify_client import ApifyClient
from apify_client.errors import ApifyApiError
from dotenv import load_dotenv

from core import paths
from core import tracker
from jobs import find
from jobs import parse

load_dotenv(paths.ENV_FILE)

LIMITS_URL = "https://api.apify.com/v2/users/me/limits"
DEFAULT_MIN_CREDIT_USD = 0.05
PAGE_TEXT_CHARS = 6000


class ApifyExhausted(Exception):
    pass


def credits_left(token):
    try:
        r = requests.get(LIMITS_URL, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        r.raise_for_status()
        data = r.json()["data"]
        return float(data["limits"]["maxMonthlyUsageUsd"]) - float(data["current"]["monthlyUsageUsd"])
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return None


def configured(criteria):
    cfg = criteria.get("apify") or {}
    return bool(os.getenv("APIFY_TOKEN")) and bool(cfg.get("actor")) and cfg["actor"] != "TODO"


def available(criteria):
    if not os.getenv("APIFY_TOKEN"):
        return False, "APIFY_TOKEN is empty in .env"
    if not configured(criteria):
        return False, "apify.actor in criteria.yaml is still TODO"
    left = credits_left(os.environ["APIFY_TOKEN"])
    minimum = (criteria.get("apify") or {}).get("min_credit_usd", DEFAULT_MIN_CREDIT_USD)
    if left is not None and left < minimum:
        return False, f"only ${left:.2f} of Apify credit left this month"
    return True, "ok"


def _fill(template, **values):
    if isinstance(template, str):
        return template.format(**values)
    if isinstance(template, list):
        return [_fill(x, **values) for x in template]
    if isinstance(template, dict):
        return {k: _fill(v, **values) for k, v in template.items()}
    return template


def _is_billing_error(error):
    text = f"{getattr(error, 'type', '')} {error}".lower()
    if error.status_code == 429 or "rate" in text:
        return False
    return error.status_code == 402 or any(w in text for w in ("usage", "credit", "limit", "payment"))


def fetch(client, cfg, query):
    try:
        run = client.actor(cfg["actor"]).call(run_input=_fill(cfg["run_input"], query=query), logger=None)
        dataset_id = getattr(run, "default_dataset_id", None) or run["defaultDatasetId"]
        return list(client.dataset(dataset_id).iterate_items(limit=cfg.get("max_items", 10)))
    except ApifyApiError as e:
        if _is_billing_error(e):
            raise ApifyExhausted(str(e)[:120]) from e
        logging.warning("apify: run for %r failed (%s)", query[:50], type(e).__name__)
        return []


def jobs_from_item(item, conn, criteria):
    found = item.get("searchResult") or {}
    meta = item.get("metadata") or {}
    page_url = found.get("url") or meta.get("url") or (item.get("crawl") or {}).get("loadedUrl") or ""
    page_title = found.get("title") or meta.get("title") or ""
    markdown = item.get("markdown") or ""
    ids = []
    if parse.is_ats_job_url(page_url):
        ids.append(parse.save_job(conn, criteria, page_url, page_title, description=markdown[:PAGE_TEXT_CHARS] or None))
    max_years = criteria.get("max_years_required", 7)
    for card in parse.cards_from_markdown(markdown):
        if card["years"] and card["years"] > max_years:
            continue
        if not find.location_matches(f"{card['title']} {card['details']}", criteria):
            continue
        ids.append(parse.save_job(conn, criteria, card["url"], card["title"], company=card["company"]))
    return [i for i in ids if i]


def run(criteria=None, conn=None):
    criteria = criteria or find.load_criteria()
    ok, reason = available(criteria)
    if not ok:
        logging.warning("apify: not used (%s)", reason)
        return []
    cfg, conn = criteria["apify"], conn or tracker.connect()
    client = ApifyClient(os.environ["APIFY_TOKEN"])
    added = []
    for query in cfg.get("queries") or []:
        for item in fetch(client, cfg, query):
            added += jobs_from_item(item, conn, criteria)
    logging.info("apify: %d new jobs", len(added))
    return added


if __name__ == "__main__":
    from core import logsetup
    logsetup.setup(console=True)
    print(f"[apify] {len(run())} new jobs")
