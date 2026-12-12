import html
import json
import os
import re
from pathlib import Path

import requests
import yaml
from dotenv import load_dotenv

from core import llm
from core import paths
from core import tracker

load_dotenv(paths.ENV_FILE)
PROFILE_PATH = paths.PROFILE_YAML
MAX_JOB_CHARS = 8000
TIMEOUT = 180

PROMPT = """You are screening a job for a candidate. Use ONLY the facts in the candidate profile; never assume skills or experience that are not listed.

Candidate profile:
{profile}

Job: {title} at {company}
{description}

Return ONLY JSON: {{"score": <integer 0-100 fit>, "reasons": [<short strings>], "red_flags": [<short strings: seniority mismatch, missing required skills, location, visa, etc.>]}}"""


def load_profile(path=PROFILE_PATH):
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    keep = ("current_title", "years_experience", "location", "skills", "education", "certifications")
    return yaml.safe_dump({k: data[k] for k in keep if k in data}, sort_keys=False)


def _strip_html(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(text)))).strip()


def fetch_description(url):
    gh = re.search(r"greenhouse\.io/([^/]+)/jobs/(\d+)", url)
    lv = re.search(r"jobs\.lever\.co/([^/]+)/([0-9a-f-]+)", url)
    try:
        if gh:
            r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{gh[1]}/jobs/{gh[2]}", timeout=20)
            r.raise_for_status()
            return _strip_html(r.json().get("content", ""))
        if lv:
            r = requests.get(f"https://api.lever.co/v0/postings/{lv[1]}/{lv[2]}", timeout=20)
            r.raise_for_status()
            return _strip_html(r.json().get("descriptionPlain") or r.json().get("description", ""))
    except requests.RequestException:
        pass
    return ""


def _parse(raw):
    data = json.loads(raw)
    score = max(0, min(100, int(data["score"])))
    return {
        "score": score,
        "reasons": [str(x) for x in data.get("reasons", [])],
        "red_flags": [str(x) for x in data.get("red_flags", [])],
    }


def llm_enabled():
    with open(paths.CRITERIA_YAML, encoding="utf-8") as f:
        return (yaml.safe_load(f) or {}).get("use_local_llm", False) is True and llm.configured()


def llm_answers_enabled():
    with open(paths.CRITERIA_YAML, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    return cfg.get("use_local_llm_for_answers", cfg.get("use_local_llm", False)) is True and llm.configured()


def score_job(title, company, description, profile=None):
    prompt = PROMPT.format(
        profile=profile or load_profile(), title=title, company=company,
        description=description[:MAX_JOB_CHARS],
    )
    for _ in range(2):
        reply = llm.chat([{"role": "user", "content": prompt}], json_mode=True, timeout=TIMEOUT)
        try:
            return _parse(reply)
        except (ValueError, KeyError, TypeError):
            continue
    raise ValueError("model did not return valid JSON")


def run(conn=None, limit=None):
    conn = conn or tracker.connect()
    results = []
    unscored_manual = [j for j in tracker.get_by_status(conn, "manual") if j["score"] is None and j["description"]]
    for job in (tracker.get_by_status(conn, "new") + unscored_manual)[:limit]:
        description = job["description"] or fetch_description(job["url"])
        if not description:
            print(f"[match] no description for {job['url']}, skipped")
            continue
        result = score_job(job["title"], job["company"], description)
        tracker.set_description(conn, job["id"], description)
        tracker.set_score(conn, job["id"], result["score"], _reasons_text(result))
        results.append((job, result))
    return results


def _reasons_text(result):
    text = "; ".join(result["reasons"])
    if result["red_flags"]:
        text += "  |  Red flags: " + "; ".join(result["red_flags"])
    return text


if __name__ == "__main__":
    for job, res in run():
        print(f"{res['score']:>3}  {job['company']}: {job['title']}")
        print(f"     + {res['reasons']}\n     ! {res['red_flags']}")
