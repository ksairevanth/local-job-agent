import logging
import os

import requests
from dotenv import load_dotenv

from core import paths

load_dotenv(paths.ENV_FILE)


def settings():
    return (os.getenv("LLM_BASE_URL", "").strip().rstrip("/"), os.getenv("LLM_MODEL", "").strip(),
            os.getenv("LLM_API_KEY", "").strip())


def configured():
    base, model, _ = settings()
    return bool(base and model)


def chat(messages, json_mode=False, timeout=120):
    base, model, key = settings()
    if not (base and model):
        return None
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {"model": model, "messages": messages, "temperature": 0}
    try:
        for attempt in ((True, False) if json_mode else (False,)):
            payload = dict(body, **({"response_format": {"type": "json_object"}} if attempt else {}))
            r = requests.post(f"{base}/chat/completions", json=payload, headers=headers, timeout=timeout)
            if r.status_code == 400 and attempt:
                continue
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
    except (requests.RequestException, KeyError, IndexError, ValueError) as exc:
        logging.warning("llm: call failed (%s)", type(exc).__name__)
    return None
