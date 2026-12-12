import re
import sys
from pathlib import Path

import requests
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from jobs import find

GREENHOUSE = re.compile(r"(?:job-boards|boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)|boards-api\.greenhouse\.io/v1/boards/([A-Za-z0-9_-]+)")
LEVER = re.compile(r"jobs\.lever\.co/([A-Za-z0-9_-]+)|api\.lever\.co/v0/postings/([A-Za-z0-9_-]+)")
TIMEOUT = 15


def board_of(entry):
    text = " ".join(str(entry.get(k) or "") for k in ("careers_url", "api"))
    if "greenhouse.io" in text and ".eu." not in text:
        m = GREENHOUSE.search(text)
        if m:
            return "greenhouse", m.group(1) or m.group(2)
    m = LEVER.search(text)
    if m and "eu.lever" not in text:
        return "lever", m.group(1) or m.group(2)
    return None


def alive(kind, slug):
    url = (f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs" if kind == "greenhouse"
           else f"https://api.lever.co/v0/postings/{slug}?mode=json")
    try:
        return requests.get(url, timeout=TIMEOUT).ok
    except requests.RequestException:
        return False


def main(path):
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    known = find.discovered_boards()
    configured = find.load_criteria().get("companies") or {}
    added, dead, seen = [], [], set()
    for entry in data.get("tracked_companies") or []:
        board = board_of(entry) if isinstance(entry, dict) and entry.get("enabled", True) else None
        if not board or board in seen:
            continue
        seen.add(board)
        kind, slug = board
        if slug in known.get(kind, []) or slug in (configured.get(kind) or []):
            continue
        if alive(kind, slug):
            find.add_discovered_board(kind, slug)
            added.append(f"{kind}/{slug}")
        else:
            dead.append(f"{kind}/{slug}")
    print(f"{len(seen)} boards in the list; {len(added)} added, {len(dead)} not answering, rest already known")
    print("added:", ", ".join(added) or "-")
    if dead:
        print("not answering:", ", ".join(dead))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "templates/portals.example.yml")
