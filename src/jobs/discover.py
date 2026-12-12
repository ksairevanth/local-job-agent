import logging
from datetime import date

from bot import notify
from core import paths
from core import tracker
from jobs import find
from jobs import find_apify
from jobs import search_web


def _already_ran_today():
    f = paths.DISCOVERY_LAST_RUN
    return f.exists() and f.read_text().strip() == date.today().isoformat()


def _tell_once_per_month(reason):
    marker, month = paths.APIFY_SWITCH_NOTIFIED, date.today().strftime("%Y-%m")
    if marker.exists() and marker.read_text().strip() == month:
        return
    marker.write_text(month)
    notify.send(f"Apify is no longer used ({reason}). Job discovery now runs on the free open-source web search.")


def run(criteria=None, conn=None, force=False):
    criteria = criteria or find.load_criteria()
    conn = conn or tracker.connect()
    if not force and _already_ran_today():
        logging.info("discover: already ran today, skipping")
        return []
    paths.DISCOVERY_LAST_RUN.write_text(date.today().isoformat())
    usable, reason = find_apify.available(criteria)
    if usable:
        try:
            added = find_apify.run(criteria, conn)
            logging.info("discover: %d jobs from Apify", len(added))
            return added
        except find_apify.ApifyExhausted as e:
            reason = f"credits used up: {e}"
    elif find_apify.configured(criteria):
        pass
    else:
        logging.info("discover: Apify not set up (%s); using the free search", reason)
    if find_apify.configured(criteria):
        logging.warning("discover: switching to open-source search (%s)", reason)
        _tell_once_per_month(reason)
    return search_web.run(criteria, conn)


if __name__ == "__main__":
    from core import logsetup
    logsetup.setup(console=True)
    print(f"[discover] {len(run(force=True))} new jobs")
