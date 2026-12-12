import logging
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from applying import answers
from core import mailcode
from jobs import liveness
from core import logsetup
from core import paths
from core import report
from core import tracker

PROFILE_PATH = paths.PROFILE_YAML
BROWSER_PROFILE = str(paths.BROWSER_PROFILE)
SCREENSHOTS = paths.SCREENSHOTS
MAX_OPTIONS = 40


def load_profile(path=PROFILE_PATH):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _known(value):
    return value not in (None, "", "TODO")


def answer_for(label, p):
    found = _answer_from_profile(label, p)
    return None if found is not None and str(found).strip().upper() in ("TODO", "") else found


def _answer_from_profile(label, p):
    if answers.is_human_only(label) and not re.search(r"linkedin|website|portfolio|ctc|compensation|salary|pay", label, re.I):
        return None
    low = label.lower()
    if "negotiat" in low:
        return None
    if "notice period" in low or re.search(r"how soon .*join|when can you join|joining (time|date)", low):
        return p.get("notice_period")
    pay = re.search(r"ctc|compensation|salary|\bpay\b", low)
    if pay and "current" in low and "expect" in low:
        cur, exp = p.get("current_ctc"), p.get("expected_ctc")
        return f"{cur} / {exp}" if _known(cur) and _known(exp) else None
    if pay and "expect" in low:
        return p.get("expected_ctc")
    if pay and "current" in low:
        return p.get("current_ctc")
    if re.search(r"(overall|total) .*years|years of (overall|total|professional|work) experience|(total|overall) (it |relevant |work )?experience", low) and "in " not in low.split("experience")[-1][:4]:
        return str(p["years_experience"]) if _known(p.get("years_experience")) else None
    if "relocat" in low:
        return p.get("willing_to_relocate")
    if "linkedin" in low:
        return p["links"].get("linkedin")
    if "website" in low or "portfolio" in low:
        return p["links"].get("portfolio") or p["links"].get("github")
    if "hear about" in low:
        return p["answers"].get("how_did_you_hear")
    return None


def _clean_label(text):
    return re.sub(r"\s+", " ", text).replace("*", "").strip()


def _label_of(page, field):
    lab = page.locator(f"label[for='{field.get_attribute('id')}']")
    return _clean_label(lab.first.inner_text()) if lab.count() else ""


def _menu_options(page):
    for selector in ("[class*='select__option']:visible", "[role=option]:visible"):
        loc = page.locator(selector)
        if loc.count():
            return loc
    return page.locator("[class*='select__option']:visible")


def _set(page, field, value):
    if field.get_attribute("role") == "combobox":
        field.click()
        field.fill(str(value))
        exact = re.compile(rf"^\s*{re.escape(str(value))}(\s*\+\d+)?\s*$", re.I)
        option = _menu_options(page).filter(has_text=exact).first
        if option.count() == 0:
            field.fill("")
            page.keyboard.press("Escape")
            return False
        option.click()
        return True
    field.fill(str(value))
    return True


def fill_standard(page, p):
    fields = {
        "first_name": p["name"]["first"], "last_name": p["name"]["last"],
        "email": p["contact"]["email"],
    }
    for fid, value in fields.items():
        page.locator(f"#{fid}").fill(value)
    country = page.locator("#country")
    has_picker = country.count() > 0 and _set(page, country, p["location"]["country"])
    phone = p["contact"]["phone"]
    page.locator("#phone").fill(re.sub(r"^\+\d{1,3}\s*", "", phone) if has_picker else phone)
    page.locator("#resume").set_input_files(str(paths.ROOT / p["resume_path"]))
    fill_location(page, p)
    fill_veteran(page, p)


def fill_veteran(page, p):
    field = page.locator("#veteran_status")
    if field.count() == 0 or p.get("veteran") is not False:
        return False
    found = answers.veteran_answer("Veteran Status", _options(page, field), p)
    return bool(found) and _set(page, field, found["answer"])


def fill_location(page, p):
    field = page.locator("#candidate-location")
    full = answers.home_location(p)
    if field.count() == 0 or not full:
        return False
    field.click()
    field.fill(p["location"]["city"])
    exact = re.compile(r"^\s*" + r",\s*".join(re.escape(part) for part in full.split(", ")) + r"\s*$", re.I)
    option = _menu_options(page).filter(has_text=exact).first
    try:
        option.wait_for(timeout=5000)
    except Exception:
        field.fill("")
        page.keyboard.press("Escape")
        logging.warning("apply: no location suggestion matched %r", full)
        return False
    option.click()
    return True


def _options(page, field):
    if field.get_attribute("role") != "combobox":
        return []
    field.click()
    page.wait_for_timeout(300)
    texts = [t.strip() for t in _menu_options(page).all_inner_texts() if t.strip()]
    page.keyboard.press("Escape")
    return texts if len(texts) <= MAX_OPTIONS else []


def fill_questions(page, p, job=None):
    needs_human, ai_filled = [], []
    for field in page.locator("input[id^='question_'], textarea[id^='question_']").all():
        label = _label_of(page, field)
        if not label or field.get_attribute("type") in ("checkbox", "file"):
            continue
        options = _options(page, field)
        value, evidence = answer_for(label, p), None
        if options and _known(value):
            value = answers.match_option(value, options)
        if not _known(value):
            found = answers.answer_question(label, options, p, job)
            value, evidence = (found["answer"], found["evidence"]) if found else (None, None)
        if not _known(value) or not _set(page, field, value):
            needs_human.append(label)
            answers.remember_unknown(label, options, (job or {}).get('company', ''))
        elif evidence is not None:
            ai_filled.append((label, value, evidence))
    return needs_human, ai_filled


SUBMIT_BUTTON = re.compile(r"^\s*submit( application)?\s*$", re.I)
CONFIRMED = re.compile(r"thank you for applying|application (has been )?(submitted|received)|successfully submitted", re.I)


def submit(page, wait_seconds=30, code_entered=False):
    button = page.get_by_role("button", name=SUBMIT_BUTTON).first
    if button.count() == 0:
        return "blocked", "no Submit button found"
    button.click()
    for _ in range(wait_seconds):
        page.wait_for_timeout(1000)
        body = page.locator("body").inner_text()
        if CONFIRMED.search(body):
            return "submitted", CONFIRMED.search(body).group(0)
        if not code_entered and page.locator("input[id^='security-input']:visible").count():
            return "code", "the site asked for an emailed verification code"
        bad = [_label_of(page, f) or (f.get_attribute("id") or "?") for f in page.locator("[aria-invalid='true']").all()]
        if bad:
            return "blocked", "; ".join(dict.fromkeys(bad))
    return "unknown", "no confirmation and no error appeared"


def submit_with_mailed_code(page, since):
    code = mailcode.wait_for_code(since=since)
    if not code:
        return "code", "the site wants an emailed code and I could not read one from your inbox in 2 minutes"
    ok, message = enter_code(page, code)
    if not ok:
        return "code", message
    return submit(page, code_entered=True)


def prepare(url, p=None, hold=None, on_ready=None, do_submit=False, on_result=None):
    p = p or load_profile()
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    shot = SCREENSHOTS / f"apply_{int(time.time())}.png"
    conn = tracker.connect()
    row = conn.execute("SELECT title, company, description FROM jobs WHERE url = ?", (url,)).fetchone()
    job = dict(row) if row else {}
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(BROWSER_PROFILE, headless=False, slow_mo=250)
        page = ctx.new_page()
        page.goto(url, wait_until="networkidle")
        page_title = page.title()
        closed = liveness.closed_reason(page.locator("body").inner_text())
        if closed:
            page.screenshot(path=str(shot), full_page=True)
            ensure_tracked(conn, url, page_title)
            tracker.set_status(conn, url, "skipped")
            logging.info("apply: %s is closed (%s); skipped", url, closed)
            if on_result:
                on_result("closed", closed, shot)
            ctx.close()
            return shot, []
        fill_standard(page, p)
        job["page_head"] = page.locator("body").inner_text()[:900]
        needs_human, ai_filled = fill_questions(page, p, job)
        page.screenshot(path=str(shot), full_page=True)
        ensure_tracked(conn, url, page_title)
        already = conn.execute("SELECT status FROM jobs WHERE url = ?", (url,)).fetchone()
        if not already or already["status"] != "applied":
            tracker.set_status(conn, url, "pending_approval")
        tracker.set_screenshot(conn, url, shot)
        report.export(conn)
        logging.info("apply: prepared %s (%d filled by the local model, %d need you), screenshot %s",
                     url, len(ai_filled), len(needs_human), shot)
        if on_ready:
            on_ready(shot, needs_human, ai_filled)
        state = None
        if do_submit:
            clicked = datetime.now(timezone.utc)
            state, detail = submit(page)
            if state == "code" and mailcode.configured():
                state, detail = submit_with_mailed_code(page, clicked)
            page.screenshot(path=str(shot), full_page=True)
            if state == "submitted":
                tracker.mark_applied(conn, url)
                report.export(conn)
            logging.info("apply: submit %s -> %s (%s)", url, state, detail[:100])
            if on_result:
                on_result(state, detail, shot)
        if hold and state != "submitted":
            hold(page)
        try:
            ctx.close()
        except PlaywrightError:
            pass
    return shot, needs_human


def enter_code(page, code):
    code = re.sub(r"\s+", "", code)
    boxes = page.locator("input[id^='security-input']:visible")
    if boxes.count() == 0:
        boxes = page.locator("input[autocomplete='one-time-code']:visible, input[name*='code' i]:visible, input[id*='otp' i]:visible")
    n = boxes.count()
    if n == 0:
        return False, "I can't see a code box in the form. Press Submit in the browser first so the site asks for the code."
    page.bring_to_front()
    if n == 1:
        boxes.first.fill(code)
    elif len(code) == n:
        for i, ch in enumerate(code):
            boxes.nth(i).fill(ch)
    else:
        return False, f"The form has {n} code boxes but the code you sent has {len(code)} characters. Check it and send it again."
    return True, "Code typed into the form. Check it, then press Submit yourself."


def ensure_tracked(conn, url, page_title):
    m = re.match(r"Job Application for (.+) at (.+)$", page_title)
    role, company = (m[1], m[2]) if m else (page_title, "")
    tracker.add_job(conn, url, company, role)


def ask_submitted(url):
    if input("Did you submit this application yourself? (y/n): ").strip().lower() != "y":
        return False
    conn = tracker.connect()
    tracker.mark_applied(conn, url)
    report.export(conn)
    logging.info("apply: marked applied %s", url)
    return True


if __name__ == "__main__":
    logsetup.setup(console=False)
    def show(shot, missing, ai_filled):
        print(f"screenshot: {shot}")
        if ai_filled:
            print("filled by the local model from your resume (please verify):")
            for label, value, evidence in ai_filled:
                print(f"  - {label[:70]} -> {value}   [{evidence[:80]}]")
        print("needs your answer:" if missing else "all questions answered")
        for q in missing:
            print(f"  - {q}")

    prepare(sys.argv[1], on_ready=show, hold=lambda page: input(
        "Form filled (NOT submitted). Review/finish in the browser, then press Enter to close..."))
    print("recorded as applied in Applications.xlsx" if ask_submitted(sys.argv[1])
          else "left as 'Ready to submit'; run: python src\\agent.py applied <id|url> once you submit")
