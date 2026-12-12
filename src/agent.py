USAGE = """python src\\agent.py <command> [args]

  run              full pipeline once (find, scrape, score, report)      -> run.py
  find             fetch jobs from the platforms enabled in sources        -> jobs/find.py
  scrape           careers pages + job descriptions (free, Playwright)     -> jobs/scrape.py
  match            score new jobs with the local model                     -> jobs/match.py
  discover         Apify while free credits last, then free web search     -> jobs/discover.py
  search           free open-source web search only (DuckDuckGo)           -> jobs/search_web.py
  apify            Apify search only                                       -> jobs/find_apify.py
  apply <url>      fill an application form, stop before Submit            -> applying/apply_ats.py
  bot              Telegram bot (keep running)                             -> bot/notify.py
  stats            funnel per source, applications per day, reposts         -> core/stats.py
  gmail-login      one-time read-only Gmail sign-in for emailed codes      -> core/gmail_login.py
  approve-all      ask the running bot to fill every ready job              -> bot/notify.py
  status | report  refresh Applications.xlsx and show counts               -> core/tracker.py
  applied <id>     record a job as applied (after you submitted it)        -> core/tracker.py
  skip <id>        mark a job skipped                                      -> core/tracker.py
"""
import runpy
import sys

MODULES = {"run": "run", "find": "jobs.find", "scrape": "jobs.scrape", "match": "jobs.match",
           "apify": "jobs.find_apify", "discover": "jobs.discover", "search": "jobs.search_web", "apply": "applying.apply_ats", "bot": "bot.notify",
           "gmail-login": "core.gmail_login", "stats": "core.stats"}
TRACKER_COMMANDS ={"status", "report", "applied", "skip"}


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return
    cmd, rest = argv[0], argv[1:]
    if cmd == "approve-all":
        from core import paths
        paths.APPROVE_ALL_TRIGGER.touch()
        print("Requested. The running bot (task JobAgentBot) opens the forms one at a time and messages you on Telegram.")
        return
    if cmd in TRACKER_COMMANDS:
        module, args = "core.tracker", [cmd] + rest
    elif cmd in MODULES:
        module, args = MODULES[cmd], rest
    else:
        raise SystemExit(f"Unknown command '{cmd}'. Run: python src\\agent.py help")
    sys.argv = [module] + args
    runpy.run_module(module, run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main(sys.argv[1:])
