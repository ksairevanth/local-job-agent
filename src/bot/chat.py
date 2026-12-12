import logging
import re
from datetime import datetime


from core import llm
from jobs import match
from core import tracker

NEEDS_CONFIRM = {"find", "scrape", "approve", "applied", "skip"}
STATUS_WORDS = {"manual": "manual", "scored": "scored", "new": "new", "skipped": "skipped",
                "pending": "pending_approval", "ready": "pending_approval", "failed": "failed"}


def _norm(text):
    t = re.sub(r"[^\w#\s]", " ", text.lower())
    return re.sub(r"\s+", " ", t).strip()


def parse_intent(text):
    code = re.fullmatch(r"\s*/?(?:otp|(?:verification|security) code|code)\s*(?:is|:|-)?\s*([A-Za-z0-9]{4,10})\s*", text, re.I)
    if code:
        return "otp", code.group(1)
    t = _norm(text)
    m = re.search(r"#?\b(\d+)\b", t)
    jid = m.group(1) if m else None
    if re.fullmatch(r"(yes|y|yep|yeah|ok|okay|confirm|sure|do it|go ahead)", t):
        return "yes", None
    if re.fullmatch(r"(no|n|nope|cancel|never mind|nevermind|dont|don t)", t):
        return "no", None
    if re.search(r"\b(stop|pause|halt|kill switch)\b", t):
        return "stop", None
    if re.search(r"\b(resume|unpause|start again|turn on)\b", t):
        return "resume", None
    if re.search(r"\b(approve|apply)\b.*\ball\b|\ball\b.*\b(approve|apply)\b", t) and not jid:
        return "approve_all", None
    if jid:
        if re.search(r"\b(submitted|applied|done applying)\b", t):
            return "applied", jid
        if re.search(r"\b(apply|approve|fill)\b", t):
            return "approve", jid
        if re.search(r"\bskip\b", t):
            return "skip", jid
        return "job", jid
    if re.search(r"\b(apply|applied|applications?|submitted)\b", t):
        return "applied_list", None
    if re.search(r"\b(top|best|good|strong)\b.*\b(jobs?|matches|roles?)\b|\bany good\b|\bbest matches\b", t):
        return "top", None
    if re.search(r"\b(scrape|scraping|crawl)\b", t):
        return "scrape", None
    if re.search(r"\b(find|search|fetch|look for|check for|run|start)\b.*\b(jobs?|new|now|flow|agent|search)\b", t):
        return "find", None
    status = next((v for k, v in STATUS_WORDS.items() if re.search(rf"\b{k}\b", t)), None)
    if status and re.search(r"\b(jobs?|list|show|queue)\b", t):
        return "jobs", status
    if re.search(r"\b(status|how many|summary|overview|stats|progress)\b", t):
        return "status", None
    if re.search(r"\b(help|commands|what can you do)\b", t):
        return "help", None
    return None, None


def _date(iso):
    return datetime.fromisoformat(iso).astimezone().strftime("%d %b") if iso else "?"


def _line(j):
    score = f" ({j['score']})" if j["score"] is not None else ""
    return f"#{j['id']} {j['company']}: {j['title']}{score}"


def applied_list_text(conn):
    rows = tracker.list_jobs(conn, ["applied"], limit=30)
    if not rows:
        return "No applications recorded yet. (A job counts as applied after you submit it and send /applied <id>.)"
    return f"Applied ({len(rows)}):\n" + "\n".join(f"{_date(r['applied_at'])}  {_line(r)}" for r in rows)


def jobs_text(conn, status="scored"):
    rows = tracker.list_jobs(conn, [status], limit=15)
    if not rows:
        return f"No jobs with status '{status}'."
    return f"{status} jobs (latest {len(rows)}):\n" + "\n".join(_line(r) for r in rows)


def top_text(conn):
    rows = tracker.list_jobs(conn, ["scored", "manual", "pending_approval", "approved"],
                             limit=10, order="score", scored_only=True)
    if not rows:
        return "No scored jobs yet. Try /find."
    return "Top matches not yet applied:\n" + "\n".join(f"{_line(r)}  [{r['status']}]" for r in rows)


def job_text(conn, ref):
    j = tracker.get_job(conn, ref)
    if not j:
        return f"No job with id {ref}."
    parts = [_line(j), f"Status: {j['status']}  |  {tracker.source_site(j['url'])}", j["url"]]
    if j["reasons"]:
        parts.append("Why: " + j["reasons"][:500])
    if j["description"]:
        parts.append("About: " + re.sub(r"\s+", " ", j["description"])[:400] + " ...")
    return "\n".join(parts)


HELP = ("I understand plain messages or commands:\n"
        "status / how many  -> /status\n"
        "what did I apply to -> /applied_list\n"
        "best jobs -> /top\n"
        "show manual jobs -> /jobs manual   (also: scored, new, skipped, pending)\n"
        "job 12 -> /job 12\n"
        "find jobs / search now -> /find   (asks to confirm)\n"
        "scrape -> /scrape   (asks to confirm)\n"
        "apply 12 -> /approve 12   (asks to confirm; fills the form, never submits)\n"
        "approve all / apply all -> /approve_all   (lists the jobs, asks to confirm, opens forms one at a time, never submits)\n"
        "otp 123456 -> /otp 123456   (types the emailed verification code into the open form; you press Submit)\n"
        "I submitted 12 -> /applied 12\n"
        "skip 12 -> /skip 12\n"
        "stop / resume -> kill switch")


LLM_RULES = ("You answer questions about a person's job applications using ONLY the data below. "
             "If the answer is not in the data, reply exactly: That's not in my records. "
             "Be brief (under 100 words). Do not make anything up and do not suggest actions you cannot do.")


def build_context(conn):
    counts = conn.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status").fetchall()
    ctx = ["Counts: " + ", ".join(f"{r['status']}={r['n']}" for r in counts)]
    ctx.append("Applied:\n" + "\n".join(f"{_date(r['applied_at'])} {_line(r)}" for r in tracker.list_jobs(conn, ["applied"], 30)))
    ctx.append("Top scored:\n" + "\n".join(_line(r) for r in tracker.list_jobs(
        conn, ["scored", "manual", "pending_approval"], 15, "score", True)))
    return "\n\n".join(ctx)[:6000]


def ask_llm(question, conn):
    if not match.llm_enabled():
        return None
    reply = llm.chat([{"role": "system", "content": LLM_RULES + "\n\nDATA:\n" + build_context(conn)},
                      {"role": "user", "content": question[:500]}], timeout=120)
    return reply.strip() if reply else None
