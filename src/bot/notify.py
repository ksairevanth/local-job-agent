import asyncio
import logging
import os
import queue
import sys
import threading
import time
from types import SimpleNamespace as NS

import requests
from dotenv import load_dotenv

from bot import chat
from jobs import find
from core import logsetup
from core import paths
from core import report
from jobs import match
from jobs import scrape
from core import tracker

load_dotenv(paths.ENV_FILE)
STOP_FILE = paths.STOP_FILE
API = "https://api.telegram.org/bot{token}/{method}"
HOLD_SECONDS = 30 * 60

_form_lock = threading.Lock()
_release = {}
_codes = {}


def token():
    return os.getenv("TELEGRAM_BOT_TOKEN", "").strip()


def allowed_users():
    raw = os.getenv("TELEGRAM_ALLOWED_USERS", "")
    return {int(x) for x in raw.replace(" ", "").split(",") if x.isdigit()}


def configured():
    return bool(token() and allowed_users())


def format_job(job):
    lines = [f"#{job['id']}  {job['company']}: {job['title']}",
             f"Score {job['score']}  |  {tracker.source_site(job['url'])}"]
    if job["reasons"]:
        lines.append(job["reasons"][:500])
    lines += [job["url"], f"/approve {job['id']}   /skip {job['id']}"]
    return "\n".join(lines)


def send(text, photo=None):
    if not configured():
        logging.info("notify: Telegram not configured, not sending")
        return False
    ok = True
    for chat_id in allowed_users():
        try:
            if photo:
                with open(photo, "rb") as f:
                    r = requests.post(API.format(token=token(), method="sendPhoto"),
                                      data={"chat_id": chat_id, "caption": text[:1000]},
                                      files={"photo": f}, timeout=30)
            else:
                r = requests.post(API.format(token=token(), method="sendMessage"),
                                  data={"chat_id": chat_id, "text": text[:4000]}, timeout=30)
            r.raise_for_status()
        except (requests.RequestException, OSError) as e:
            logging.error("notify: send failed (%s)", type(e).__name__)
            ok = False
    return ok


def alert_hits(hits):
    for job in hits:
        send(format_job(job))


def status_text(conn):
    counts = conn.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status").fetchall()
    lines = [f"{r['status']}: {r['n']}" for r in counts] or ["no jobs yet"]
    state = "STOPPED (kill switch on)" if STOP_FILE.exists() else "running"
    return f"Agent {state}\nApplied today: {tracker.count_applied_today(conn)}\n" + "\n".join(lines)


def _arg(context):
    return context.args[0] if context.args else None


def authorized(update):
    user = update.effective_user
    return user is not None and user.id in allowed_users()


def guarded(handler):
    async def wrapper(update, context):
        if not authorized(update):
            logging.warning("notify: ignored message from unauthorised user")
            return
        await handler(update, context)
    return wrapper


async def cmd_status(update, context):
    await update.message.reply_text(status_text(tracker.connect()))


async def cmd_stop(update, context):
    STOP_FILE.touch()
    for event in _release.values():
        event.set()
    logging.info("notify: /stop received, kill switch on")
    await update.message.reply_text("Stopped. Scheduled runs will do nothing until /resume.")


async def cmd_resume(update, context):
    STOP_FILE.unlink(missing_ok=True)
    logging.info("notify: /resume received")
    await update.message.reply_text("Resumed.")


async def cmd_skip(update, context):
    ref = _arg(context)
    conn = tracker.connect()
    ok = bool(ref) and tracker.set_status(conn, ref, "skipped")
    report.export(conn)
    if ok and ref.isdigit() and int(ref) in _release:
        _release[int(ref)].set()
    await update.message.reply_text("Skipped." if ok else "Usage: /skip <job id>")


async def cmd_applied(update, context):
    ref = _arg(context)
    conn = tracker.connect()
    ok = bool(ref) and tracker.mark_applied(conn, ref)
    report.export(conn)
    if ok and ref.isdigit() and int(ref) in _release:
        _release[int(ref)].set()
    logging.info("notify: /applied %s -> %s", ref, ok)
    await update.message.reply_text("Recorded as applied." if ok else "Usage: /applied <job id> (after you submitted it)")


async def cmd_otp(update, context):
    code = _arg(context)
    if not code:
        return await update.message.reply_text("Usage: /otp <code>   (or just: otp 123456)")
    if not _codes:
        return await update.message.reply_text("No form is open right now. Send /approve <id> first.")
    job_id = max(_codes)
    _codes[job_id].put(code)
    logging.info("notify: OTP received for job %s", job_id)
    await update.message.reply_text(f"Typing the code into the form for job #{job_id}...")


async def cmd_find(update, context):
    await update.message.reply_text("Running find + match...")
    import run
    await asyncio.to_thread(run.main)
    await update.message.reply_text(status_text(tracker.connect()))


def refusal(conn, job):
    if STOP_FILE.exists():
        return "Agent is stopped. /resume first."
    if job["status"] == "applied":
        return f"#{job['id']} {job['company']} is already applied; not applying twice."
    cap = find.load_criteria().get("max_applications_per_day", 15)
    if tracker.count_applied_today(conn) >= cap:
        return f"Daily cap of {cap} applications reached."
    if not find.can_fill(job["url"], find.load_criteria()):
        return (f"I can only fill forms on the platforms in `sources` that support it ({', '.join(find.FORM_PLATFORMS)}). "
                f"Apply by hand: {job['url']}\nThen send /applied {job['id']}")
    return None


def auto_submit():
    return find.load_criteria().get("auto_submit", False) is True


def start_form(update, job):
    loop = asyncio.get_running_loop()
    done, finished = threading.Event(), loop.create_future()
    _release[job["id"]] = done

    def on_ready(shot, missing, ai_filled=()):
        if auto_submit():
            caption = "Form filled. Submitting it now - I'll report what the site says."
        else:
            caption = ("Form filled, NOT submitted. Review it on your PC and submit it yourself. If the site emails you a "
                       "verification code (OTP) after Submit, send it here as: otp 123456 - I type it into this form (you press "
                       "Submit again). I never read your email. Keep the window open until you see the confirmation, "
                       "then send /applied " + str(job["id"]))
        details = []
        if ai_filled:
            details.append("Filled from your resume by the local model - please verify:\n" + "\n".join(
                f"- {label[:70]} -> {value[:60]}  [{evidence[:70]}]" for label, value, evidence in ai_filled))
        if missing:
            details.append("You need to answer (also saved in config/question_bank.yaml: fill the answer there once and "
                           "I reuse it):\n- " + "\n- ".join(m[:80] for m in missing))
        asyncio.run_coroutine_threadsafe(_reply_photo(update, shot, caption), loop)
        if details:
            asyncio.run_coroutine_threadsafe(_reply(update, "\n\n".join(details)), loop)

    codes = _codes[job["id"]] = queue.Queue()

    def on_result(state, detail, shot):
        label = f"#{job['id']} {job['company']}: {job['title']}"
        text = {"submitted": f"APPLIED - {label}. The site confirmed it ({detail}).",
                "code": f"{label}: the site wants an emailed code. Send: otp 123456 (then press Submit in the browser).",
                "blocked": f"NOT submitted - {label}. The site needs: {detail[:300]}. The form stays open for you; "
                           f"finish it, submit, then /applied {job['id']} (or /skip {job['id']}).",
                "closed": f"SKIPPED - {label}: the posting is closed ({detail}). Nothing was filled or sent.",
                "unknown": f"{label}: no confirmation appeared, so I did not mark it applied. Check the browser, then "
                           f"/applied {job['id']} or /skip {job['id']}."}[state]
        asyncio.run_coroutine_threadsafe(_reply_photo(update, shot, text), loop)

    def work():
        from applying import apply_ats

        def hold(page):
            deadline = time.time() + HOLD_SECONDS
            while not done.is_set() and time.time() < deadline:
                try:
                    code = codes.get(timeout=1)
                except queue.Empty:
                    continue
                try:
                    ok, message = apply_ats.enter_code(page, code)
                    if ok and auto_submit():
                        state, detail = apply_ats.submit(page, code_entered=True)
                        if state == "submitted":
                            tracker.mark_applied(tracker.connect(), job["url"])
                            report.export(tracker.connect())
                            done.set()
                        message = {"submitted": f"APPLIED - #{job['id']} {job['company']}. The site confirmed it ({detail}).",
                                   "blocked": f"The site rejected it: {detail[:200]}. Check the code and send it again.",
                                   }.get(state, f"Code entered, but no confirmation appeared ({detail}). Check the browser.")
                except Exception as exc:
                    logging.warning("notify: OTP entry failed for job %s (%s)", job["id"], type(exc).__name__)
                    message = "Couldn't type the code (is the browser window still open?). Type it yourself."
                asyncio.run_coroutine_threadsafe(_reply(update, message), loop)

        try:
            apply_ats.prepare(job["url"], on_ready=on_ready, hold=hold, do_submit=auto_submit(), on_result=on_result)
        except Exception as exc:
            if type(exc).__name__ == "TargetClosedError":
                logging.warning("notify: browser window closed during job %s", job["id"])
                asyncio.run_coroutine_threadsafe(update.message.reply_text(
                    f"The browser window for #{job['id']} was closed before I finished; nothing was submitted."), loop)
            else:
                logging.exception("notify: form fill failed for job %s", job["id"])
                asyncio.run_coroutine_threadsafe(update.message.reply_text("Form fill failed; see logs\\run.log."), loop)
        finally:
            _codes.pop(job["id"], None)
            _release.pop(job["id"], None)
            _form_lock.release()
            loop.call_soon_threadsafe(finished.set_result, None)

    threading.Thread(target=work, daemon=True).start()
    return finished


async def cmd_approve(update, context):
    ref = _arg(context)
    conn = tracker.connect()
    job = tracker.get_job(conn, ref) if ref else None
    if not job:
        return await update.message.reply_text("Usage: /approve <job id>")
    reason = refusal(conn, job)
    if reason:
        return await update.message.reply_text(reason)
    if not _form_lock.acquire(blocking=False):
        return await update.message.reply_text("Another form is already open. Finish it first.")
    await update.message.reply_text("Opening the form on your PC (visible browser)...")
    start_form(update, job)


MAX_BATCH = 10
_tasks = set()
_watchers = set()


def eligible_jobs(conn):
    criteria = find.load_criteria()
    threshold = criteria.get("min_score_to_notify", 70)
    llm = match.llm_enabled()
    rows = tracker.list_jobs(conn, ["scored", "new", "manual", "pending_approval"], limit=200,
                             order="score", scored_only=llm)
    strong = [r for r in rows if r["score"] is None or r["score"] >= threshold] if not llm else [r for r in rows if r["score"] >= threshold]
    fillable = [r for r in strong if find.can_fill(r["url"], criteria) and not find.is_excluded(r["company"], r["title"], criteria)[0]]
    by_hand = [r for r in strong if r not in fillable]
    room = max(0, criteria.get("max_applications_per_day", 15) - tracker.count_applied_today(conn))
    return fillable[:min(MAX_BATCH, room)], by_hand


async def cmd_approve_all(update, context):
    conn = tracker.connect()
    if STOP_FILE.exists():
        return await update.message.reply_text("Agent is stopped. /resume first.")
    fillable, by_hand = eligible_jobs(conn)
    if not fillable:
        extra = f" {len(by_hand)} strong matches are on other sites: see /jobs manual." if by_hand else ""
        return await update.message.reply_text("No jobs are ready to fill (on a form platform enabled in sources, score at/above "
                                               "the threshold, within today's cap)." + extra)
    lines = "\n".join(chat._line(j) for j in fillable)
    _pending[update.effective_user.id] = ("approve_all_go", ",".join(str(j["id"]) for j in fillable),
                                          time.time() + CONFIRM_SECONDS)
    note = f"\n({len(by_hand)} more strong matches are on other sites; apply to those by hand.)" if by_hand else ""
    await update.message.reply_text(
        f"I will open these {len(fillable)} forms ONE AT A TIME on your PC and fill them. "
        + ("Then I will SUBMIT each one (a form with a required question I can't answer is refused by the site and stays "
           "open for you). Replying yes is your approval to submit them.\n\n" if auto_submit() else
           "I will NOT submit any. For each one, review it, submit it yourself, then send /applied <id> (or /skip <id>).\n\n")
        + f"{lines}{note}\n\nReply yes to start or no to cancel.")


async def cmd_approve_all_go(update, context):
    ids = [int(x) for x in (_arg(context) or "").split(",") if x.isdigit()]
    task = asyncio.create_task(_approve_queue(update, ids))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


class ChatUpdate:
    def __init__(self, bot, chat_id):
        async def reply_text(text, **_):
            await bot.send_message(chat_id, text)

        async def reply_photo(photo, caption=None, **_):
            await bot.send_photo(chat_id, photo, caption=caption)

        self.message = NS(reply_text=reply_text, reply_photo=reply_photo)
        self.effective_user = NS(id=chat_id)


async def run_triggered_queue(bot):
    update = ChatUpdate(bot, min(allowed_users()))
    conn = tracker.connect()
    if STOP_FILE.exists():
        return await update.message.reply_text("approve-all was requested from the PC, but the agent is stopped. /resume first.")
    fillable, by_hand = eligible_jobs(conn)
    if not fillable:
        return await update.message.reply_text(f"approve-all requested from the PC: no jobs are ready to fill "
                                               f"({len(by_hand)} strong matches are on other sites; see /jobs manual).")
    lines = "\n".join(chat._line(j) for j in fillable)
    await update.message.reply_text(f"approve-all requested from the PC. Opening {len(fillable)} forms one at a time; "
                                    f"none will be submitted. After each: submit it yourself, then /applied <id> or /skip <id>."
                                    f"\n\n{lines}")
    await _approve_queue(update, [j["id"] for j in fillable])


async def watch_trigger(bot):
    while True:
        await asyncio.sleep(5)
        if paths.APPROVE_ALL_TRIGGER.exists() and not any(not t.done() for t in _tasks):
            paths.APPROVE_ALL_TRIGGER.unlink(missing_ok=True)
            logging.info("notify: approve-all requested from the command line")
            task = asyncio.create_task(run_triggered_queue(bot))
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)


async def post_init(app):
    _watchers.add(asyncio.create_task(watch_trigger(app.bot)))


async def _approve_queue(update, ids):
    opened = 0
    for n, job_id in enumerate(ids, start=1):
        conn = tracker.connect()
        job = tracker.get_job(conn, job_id)
        reason = refusal(conn, job) if job else "job missing"
        if reason:
            await update.message.reply_text(f"Stopping the queue: {reason.splitlines()[0]}")
            break
        while not _form_lock.acquire(blocking=False):
            await asyncio.sleep(2)
        await update.message.reply_text(f"Form {n}/{len(ids)}: {chat._line(job)}")
        opened += 1
        await start_form(update, job)
    logging.info("notify: approve-all queue finished (%d opened)", opened)
    conn = tracker.connect()
    await update.message.reply_text(f"Queue finished: {opened} forms opened.\n" + status_text(conn))


async def _reply_photo(update, shot, caption):
    with open(shot, "rb") as f:
        await update.message.reply_photo(f, caption=caption[:1000])


async def _reply(update, text):
    for i in range(0, len(text), 3800):
        await update.message.reply_text(text[i:i + 3800])


async def cmd_applied_list(update, context):
    await _reply(update, chat.applied_list_text(tracker.connect()))


async def cmd_jobs(update, context):
    status = chat.STATUS_WORDS.get((_arg(context) or "scored").lower(), (_arg(context) or "scored").lower())
    await _reply(update, chat.jobs_text(tracker.connect(), status))


async def cmd_top(update, context):
    await _reply(update, chat.top_text(tracker.connect()))


async def cmd_job(update, context):
    ref = _arg(context)
    await _reply(update, chat.job_text(tracker.connect(), ref) if ref else "Usage: /job <id>")


async def cmd_help(update, context):
    await _reply(update, chat.HELP)


async def cmd_scrape(update, context):
    await update.message.reply_text("Scraping careers pages and fetching job descriptions...")

    def work():
        conn, criteria = tracker.connect(), find.load_criteria()
        return scrape.discover(conn, criteria), scrape.enrich(conn, criteria)

    added, fetched = await asyncio.to_thread(work)
    await update.message.reply_text(f"Done: {added} new jobs found, {fetched} descriptions fetched. Send /find to score them.")


CONFIRM_SECONDS = 120
_pending = {}
_INTENT_HANDLERS = {
    "status": cmd_status, "stop": cmd_stop, "resume": cmd_resume, "find": cmd_find, "scrape": cmd_scrape,
    "approve": cmd_approve, "applied": cmd_applied, "skip": cmd_skip, "applied_list": cmd_applied_list,
    "top": cmd_top, "job": cmd_job, "jobs": cmd_jobs, "help": cmd_help,
    "approve_all": cmd_approve_all, "approve_all_go": cmd_approve_all_go, "otp": cmd_otp,
}
_ACTION_TEXT = {
    "find": "run the full search now (find, scrape, score)",
    "scrape": "scrape careers pages and fetch descriptions",
    "approve": "open the application form for {job} on your PC (it will NOT be submitted)",
    "applied": "record {job} as applied (you submitted it yourself)",
    "skip": "skip {job}",
}


async def _run_intent(update, intent, arg):
    await _INTENT_HANDLERS[intent](update, NS(args=[arg] if arg else []))


async def on_text(update, context):
    uid, text = update.effective_user.id, update.message.text or ""
    intent, arg = chat.parse_intent(text)
    if intent == "yes":
        pending = _pending.pop(uid, None)
        if not pending or pending[2] < time.time():
            return await update.message.reply_text("Nothing is waiting for confirmation.")
        logging.info("notify: confirmed %s %s", pending[0], pending[1])
        return await _run_intent(update, pending[0], pending[1])
    if intent == "no":
        _pending.pop(uid, None)
        return await update.message.reply_text("Cancelled.")
    if intent is None:
        answer = await asyncio.to_thread(lambda: chat.ask_llm(text, tracker.connect()))
        return await _reply(update, answer or chat.HELP)
    if intent in chat.NEEDS_CONFIRM:
        job = tracker.get_job(tracker.connect(), arg) if arg else None
        if arg and not job:
            return await update.message.reply_text(f"No job with id {arg}.")
        label = f"#{job['id']} {job['company']}: {job['title']}" if job else ""
        _pending[uid] = (intent, arg, time.time() + CONFIRM_SECONDS)
        what = _ACTION_TEXT[intent].format(job=label)
        return await update.message.reply_text(f"Do you want me to {what}? Reply yes or no.")
    await _run_intent(update, intent, arg)


async def on_error(update, context):
    kind = type(context.error).__name__
    from telegram.error import NetworkError
    if isinstance(context.error, NetworkError):
        logging.warning("notify: network problem talking to Telegram (%s); retrying", kind)
    else:
        logging.error("notify: handler error (%s)", kind)


def build_app():
    from telegram.ext import Application, CommandHandler, MessageHandler, filters
    app = Application.builder().token(token()).post_init(post_init).build()
    app.add_error_handler(on_error)
    for name, fn in (("status", cmd_status), ("stop", cmd_stop), ("resume", cmd_resume), ("skip", cmd_skip),
                     ("applied", cmd_applied), ("find", cmd_find), ("approve", cmd_approve),
                     ("approve_all", cmd_approve_all), ("approveall", cmd_approve_all),
                     ("applied_list", cmd_applied_list), ("jobs", cmd_jobs), ("top", cmd_top),
                     ("job", cmd_job), ("otp", cmd_otp), ("scrape", cmd_scrape), ("help", cmd_help), ("start", cmd_help)):
        app.add_handler(CommandHandler(name, guarded(fn)))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, guarded(on_text)))
    return app


if __name__ == "__main__":
    logsetup.setup(console=sys.stderr is not None)
    if not configured():
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_USERS in the .env file in the project folder first.")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.info("notify: bot started")
    build_app().run_polling(bootstrap_retries=-1)
