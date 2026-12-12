import base64
import email
import imaplib
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from dotenv import load_dotenv

from core import paths

load_dotenv(paths.ENV_FILE)
SENDERS = ("greenhouse",)
AFTER_COLON = re.compile(r"(?:code|application)\s*:\s*([A-Za-z0-9]{8})(?![A-Za-z0-9])", re.I)
CODE = re.compile(r"code[^A-Za-z0-9]{0,60}?((?=[A-Za-z0-9]{0,7}\d)[A-Za-z0-9]{8})(?![A-Za-z0-9])", re.I | re.S)
STANDALONE = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9]*\d)([A-Za-z0-9]{8})(?![A-Za-z0-9])")


def configured():
    return paths.GMAIL_TOKEN.exists() or bool(os.getenv("GMAIL_APP_PASSWORD", "").strip())


def _text(msg):
    parts = [msg] if not msg.is_multipart() else list(msg.walk())
    chunks = []
    for part in parts:
        if part.get_content_type() in ("text/plain", "text/html"):
            payload = part.get_payload(decode=True) or b""
            chunks.append(re.sub(r"<[^>]+>", " ", payload.decode(part.get_content_charset() or "utf-8", "replace")))
    return " ".join(chunks)


def find_code(text):
    m = AFTER_COLON.search(text) or CODE.search(text) or STANDALONE.search(text)
    return m.group(1) if m else None


def _api_text(payload):
    chunks = []
    if payload.get("mimeType") in ("text/plain", "text/html") and payload.get("body", {}).get("data"):
        raw = base64.urlsafe_b64decode(payload["body"]["data"] + "==").decode("utf-8", "replace")
        chunks.append(re.sub(r"<[^>]+>", " ", raw))
    for part in payload.get("parts") or []:
        chunks.append(_api_text(part))
    return " ".join(chunks)


def _latest_code_api(since):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(str(paths.GMAIL_TOKEN))
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        paths.GMAIL_TOKEN.write_text(creds.to_json(), encoding="utf-8")
    mail = build("gmail", "v1", credentials=creds, cache_discovery=False).users().messages()
    listed = mail.list(userId="me", q="from:greenhouse newer_than:1d", maxResults=10, includeSpamTrash=True).execute()
    for item in listed.get("messages", []):
        msg = mail.get(userId="me", id=item["id"], format="full").execute()
        if int(msg["internalDate"]) / 1000 < since.timestamp():
            continue
        code = find_code(_api_text(msg["payload"]))
        if code:
            return code
    return None


def _latest_code(since):
    if paths.GMAIL_TOKEN.exists():
        return _latest_code_api(since)
    return _latest_code_imap(since)


def _latest_code_imap(since):
    host = os.getenv("MAIL_IMAP_HOST", "imap.gmail.com")
    user = os.getenv("MAIL_USER") or os.getenv("APPLY_EMAIL") or ""
    with imaplib.IMAP4_SSL(host) as box:
        box.login(user, os.environ["GMAIL_APP_PASSWORD"].replace(" ", ""))
        box.select(os.getenv("MAIL_FOLDER", "INBOX"), readonly=True)
        day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
        _, ids = box.search(None, "SINCE", day)
        for num in reversed(ids[0].split()[-40:]):
            _, data = box.fetch(num, "(BODY.PEEK[])")
            msg = email.message_from_bytes(data[0][1])
            sent = parsedate_to_datetime(msg["Date"]) if msg["Date"] else None
            if sent and sent < since:
                continue
            if any(s in (msg["From"] or "").lower() for s in SENDERS):
                code = find_code(_text(msg))
                if code:
                    return code
    return None


def wait_for_code(since=None, timeout=120, every=5):
    since = since or datetime.now(timezone.utc) - timedelta(minutes=1)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            code = _latest_code(since)
        except Exception as exc:
            logging.warning("mailcode: could not read the mailbox (%s)", type(exc).__name__)
            return None
        if code:
            return code
        time.sleep(every)
    return None
