import re
from collections import Counter, defaultdict

from core import tracker
from jobs import find

ORDER = ("new", "scored", "manual", "ready", "pending_approval", "needs_answers", "external", "applied", "skipped", "failed")


def funnel(conn):
    table = defaultdict(Counter)
    for row in conn.execute("SELECT url, status FROM jobs"):
        table[tracker.source_site(row["url"])][row["status"]] += 1
    return table


def per_day(conn, days=14):
    return conn.execute("SELECT substr(applied_at, 1, 10) day, COUNT(*) n FROM jobs WHERE status='applied' AND applied_at IS NOT NULL "
                        "GROUP BY day ORDER BY day DESC LIMIT ?", (days,)).fetchall()


def reposts(conn, minimum=3):
    seen = defaultdict(set)
    for row in conn.execute("SELECT url, company, title FROM jobs"):
        key = (re.sub(r"\W+", " ", row["company"].lower()).strip(), re.sub(r"\W+", " ", row["title"].lower()).strip())
        seen[key].add(row["url"])
    return sorted(((len(urls), key) for key, urls in seen.items() if len(urls) >= minimum), reverse=True)


def report(conn=None):
    conn = conn or tracker.connect()
    lines = ["Funnel by source (status counts):"]
    for site, counts in sorted(funnel(conn).items(), key=lambda kv: -sum(kv[1].values())):
        total = sum(counts.values())
        parts = ", ".join(f"{s} {counts[s]}" for s in ORDER if counts[s])
        rate = f"{counts['applied'] * 100 // total}% applied" if total else ""
        lines.append(f"  {site:<18} {total:>4} jobs | {parts} | {rate}")
    lines.append("")
    lines.append("Applied per day (latest first):")
    lines += [f"  {r['day']}  {r['n']}" for r in per_day(conn)] or ["  none yet"]
    dupes = reposts(conn)
    if dupes:
        lines.append("")
        lines.append("Likely reposts / roles that never fill (same company and title, several postings):")
        lines += [f"  {n}x  {company} | {title}" for n, (company, title) in dupes[:10]]
    return "\n".join(lines)


if __name__ == "__main__":
    print(report())
