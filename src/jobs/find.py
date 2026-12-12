import json
import re

import requests
import yaml

from core import paths
from core import tracker

CRITERIA_PATH = paths.CRITERIA_YAML
TIMEOUT = 20


def load_criteria(path=CRITERIA_PATH):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def fetch_greenhouse(slug):
    r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", timeout=TIMEOUT)
    r.raise_for_status()
    return [
        {"url": j["absolute_url"], "company": slug, "title": j["title"],
         "location": (j.get("location") or {}).get("name", "")}
        for j in r.json().get("jobs", [])
    ]


def fetch_lever(slug):
    r = requests.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"}, timeout=TIMEOUT)
    r.raise_for_status()
    return [
        {"url": j["hostedUrl"], "company": slug, "title": j["text"],
         "location": (j.get("categories") or {}).get("location") or ""}
        for j in r.json()
    ]


def _has_word(text, phrase):
    return re.search(rf"\b{re.escape(phrase)}\b", text, re.IGNORECASE) is not None


def title_matches(title, criteria):
    if any(_has_word(title, x) for x in criteria.get("keywords_exclude", [])):
        return False
    wanted = list(criteria.get("roles", [])) + list(criteria.get("keywords_include", []))
    return any(_has_word(title, x) for x in wanted) or is_management_title(title, criteria)


def is_management_title(title, criteria):
    return (any(_has_word(title, x) for x in criteria.get("management_roles") or [])
            and any(_has_word(title, x) for x in criteria.get("management_fields") or []))


def location_matches(location, criteria):
    places = criteria.get("locations") or []
    if not places or not location:
        return True
    wanted = [p.replace("Remote", "").strip() or p for p in places]
    return any(_has_word(location, p) for p in wanted)


def discovered_boards():
    try:
        return json.loads(paths.DISCOVERED_BOARDS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def add_discovered_board(kind, slug):
    boards = discovered_boards()
    known = boards.setdefault(kind, [])
    if slug in known:
        return False
    known.append(slug)
    paths.DISCOVERED_BOARDS.write_text(json.dumps(boards, indent=1), encoding="utf-8")
    return True


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever}
FORM_PLATFORMS = ("greenhouse",)


def enabled_sources(criteria):
    return [s for s in criteria.get("sources") or [] if s in FETCHERS]


def can_fill(url, criteria):
    site = tracker.source_site(url)
    return site in FORM_PLATFORMS and site in enabled_sources(criteria)


def all_boards(criteria):
    configured, found = criteria.get("companies") or {}, discovered_boards()
    return {kind: list(dict.fromkeys((configured.get(kind) or []) + found.get(kind, [])))
            for kind in enabled_sources(criteria)}


CONTRACT = re.compile(r"\b(contract|contractual|c2h|contract[- ]to[- ]hire|freelance|freelancer|temporary|temp)\b", re.I)


def is_excluded(company, title, criteria=None):
    criteria = criteria or load_criteria()
    names = [str(c) for c in criteria.get("excluded_companies") or []]
    text = f"{company or ''} {title or ''}".lower()
    for name in names:
        if re.search(rf"(?<![a-z0-9]){re.escape(name.lower())}(?![a-z0-9])", text):
            return True, f"you do not want jobs from {name}"
    if criteria.get("skip_contract_roles") and CONTRACT.search(title or ""):
        return True, "contract role (skip_contract_roles is on)"
    return False, ""


UNREACHABLE = []


def collect(criteria):
    boards = all_boards(criteria)
    excluded = {c.lower() for c in criteria.get("excluded_companies", [])}
    for source, slugs in boards.items():
        fetch = FETCHERS[source]
        for slug in slugs:
            if slug.lower() in excluded:
                continue
            try:
                jobs = fetch(slug)
            except requests.RequestException as e:
                print(f"[find] {source}/{slug} failed: {e}")
                UNREACHABLE.append(f"{source}/{slug}")
                continue
            for job in jobs:
                if title_matches(job["title"], criteria) and location_matches(job["location"], criteria) and not is_excluded(slug, job["title"], criteria)[0]:
                    yield job


def run(criteria=None, conn=None):
    criteria = criteria or load_criteria()
    conn = conn or tracker.connect()
    UNREACHABLE.clear()
    new = []
    for job in collect(criteria):
        job_id = tracker.add_job(conn, job["url"], job["company"], job["title"])
        if job_id:
            new.append({**job, "id": job_id})
    return new


if __name__ == "__main__":
    added = run()
    print(f"[find] {len(added)} new jobs")
    for j in added:
        print(f"  {j['company']}: {j['title']} ({j['location']}) {j['url']}")
