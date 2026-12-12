import logging
from pathlib import Path


from jobs import find
from jobs import discover
from core import logsetup
from jobs import match
from bot import notify
from core import paths
from core import report
from jobs import scrape
from core import tracker

STOP_FILE = paths.STOP_FILE


def score_new(conn, threshold):
    hits = []
    for job, res in match.run(conn):
        logging.info("match: %s %s: %s", res["score"], job["company"], job["title"])
        if res["score"] >= threshold:
            hits.append(job)
    return hits


def main():
    logsetup.setup()
    logging.info("run started")
    if STOP_FILE.exists():
        logging.info("STOP file present, exiting")
        return
    conn = tracker.connect()
    criteria = find.load_criteria()
    new = find.run(criteria, conn)
    logging.info("find: %d new jobs", len(new))
    if find.UNREACHABLE:
        logging.warning("find: %d boards did not answer (is the network up?): %s", len(find.UNREACHABLE), ", ".join(find.UNREACHABLE[:5]))
    scrape.discover(conn, criteria)
    scrape.enrich(conn, criteria)
    if not match.llm_enabled():
        logging.info("no language model switched on (use_local_llm in criteria.yaml + LLM_* in .env); skipping scoring")
    else:
        threshold = criteria.get("min_score_to_notify", 70)
        hits = score_new(conn, threshold)
        if not hits:
            logging.info("no job scored >= %s; trying discovery (Apify credits, then free web search)", threshold)
            if discover.run(criteria, conn):
                scrape.enrich(conn, criteria)
                hits = score_new(conn, threshold)
        notify.alert_hits([tracker.get_job(conn, h["id"]) for h in hits])
    report.export(conn)
    logging.info("run finished")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.exception("run failed")
        raise
