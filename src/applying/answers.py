import json
import logging
import os
import re
from datetime import date

import yaml
from dotenv import load_dotenv
from pypdf import PdfReader

from core import paths
from core import llm
from jobs import match

load_dotenv(paths.ENV_FILE)

HUMAN_ONLY = re.compile(
    r"certif|attest|background check|\bagree|visa|sponsor|authori[sz]|work permit|legal|salary|ctc|compensation|expected pay|"
    r"family|relative|disabilit|veteran|race|ethnic|gender|pronoun|signature|type your name|"
    r"if you answered|linkedin|github|website|portfolio|\burl\b|link to", re.I)
YEARS_Q = re.compile(r"how many years|(relevant|total|overall) experience in|years? of (exp|work)|\byears?\b.*\bexperience\b", re.I)
JD_CHARS = 2500
RESUME_CHARS = 9000
_resume_cache = {}


def is_human_only(label):
    return bool(HUMAN_ONLY.search(label))


def is_years_question(label):
    return bool(YEARS_Q.search(label))


def _months(role, today):
    sy, sm = (int(x) for x in str(role["start"]).split("-"))
    end = role.get("end")
    ey, em = (int(x) for x in str(end).split("-")) if end else (today.year, today.month)
    return max(0, (ey - sy) * 12 + (em - sm))


def _skillish(text):
    return re.sub(r"gen[- ]?ai|generative[- ]?ai", "genai", text.lower())


def _has_word(text, phrase):
    return re.search(rf"(?<![\w]){re.escape(phrase.lower())}s?(?![\w])", text) is not None


AI_TOPIC = re.compile(r"(?<![a-z])(genai|llms?|rag|ai|ml|ai/ml|aiml|nlp|machine learning|deep learning|vector|prompt|agents?|agentic|mlops|llmops|openai)(?![a-z])")


def ai_years(profile, today=None):
    since = str(profile.get("ai_experience_since") or "")
    m = re.fullmatch(r"([0-9]{4})-([0-9]{2})", since)
    if not m:
        return None
    today = today or date.today()
    return max(0, ((today.year - int(m[1])) * 12 + today.month - int(m[2])) // 12)


def years_answer(label, profile, today=None):
    today = today or date.today()
    low = _skillish(label)
    for skill, years in (profile.get("skill_years") or {}).items():
        if years not in (None, "", "TODO") and _has_word(low, skill):
            return str(years), f"profile skill_years: {skill}"
    parts, months = [], 0
    for role in profile.get("experience") or []:
        hit = [s for s in role.get("skills", []) if _has_word(low, s)]
        if hit:
            m = _months(role, today)
            months += m
            parts.append(f"{role['company']} {m / 12:.1f}y ({', '.join(hit)})")
    years = months // 12
    if AI_TOPIC.search(low):
        cap = ai_years(profile, today)
        if cap is not None and years > cap:
            years, parts = cap, parts + [f"capped at your AI experience since {profile.get('ai_experience_since')}"]
    if years < 1 and re.search(r"(with|in) (ai|aiml|ai ?[&/ ] ?ml|artificial intelligence|ai ?/ ?ml|machine learning|ml)\s*[?.]?\s*$", low.strip()):
        years, parts = ai_years(profile, today) or 0, [f"your AI experience since {profile.get('ai_experience_since')}"]
    return (str(years), "; ".join(parts)) if years >= 1 else None


EXPERIENCE_YN = re.compile(r"^\s*(do you|have you|are you)\b.*\b(experience|worked|familiar|exposure|proficien\w*|hands-on|knowledge|expertise|skilled|implemented|designed|deployed|built|developed)", re.I)


def resume_skill_names(profile):
    names = set()
    for line in profile.get("skills") or []:
        for part in re.split(r"[,;()]| / ", str(line)):
            part = part.strip().lower()
            if 1 < len(part) <= 40:
                names.add(part)
    return names


def yes_experience(label, options, profile):
    if not EXPERIENCE_YN.search(label) or (options and "yes" not in (o.lower() for o in options)):
        return None
    skills = set(profile.get("affirmed_skills") or []) | resume_skill_names(profile)
    for role in profile.get("experience") or []:
        skills.update(role.get("skills", []))
    hit = sorted(s for s in skills if _has_word(_skillish(label), s))
    return ("Yes" if not options else next(o for o in options if o.lower() == "yes"),
            "profile: " + ", ".join(hit)) if hit else None


def resume_text(profile):
    path = paths.ROOT / profile["resume_path"]
    if path not in _resume_cache:
        _resume_cache[path] = "\n".join(p.extract_text() or "" for p in PdfReader(path).pages)
    return _resume_cache[path]


def _in_resume(evidence, resume):
    words = [w for w in re.findall(r"[a-z][a-z0-9+/#.-]{3,}", evidence.lower())]
    if not words:
        return False
    have = set(re.findall(r"[a-z][a-z0-9+/#.-]{3,}", resume.lower()))
    return sum(w in have for w in words) / len(words) >= 0.8


def _covers_key_terms(label, evidence):
    acronyms = {a.lower() for a in re.findall(r"\b[A-Z]{2,6}\b", label)}
    return all(a in evidence.lower() for a in acronyms)


def _prompt(label, options, profile, resume, job):
    facts = {k: profile.get(k) for k in ("current_title", "current_company", "location", "notice_period",
                                         "years_experience", "willing_to_relocate", "availability")}
    employers = ", ".join(r["company"] for r in profile.get("experience") or [])
    lines = [
        "You fill ONE question of a job application for the candidate below.",
        "Use only the RESUME and PROFILE facts, and the JOB to judge relevance. Never invent employers, skills, "
        "numbers, links or personal facts. If the resume does not support an answer, set confidence to \"low\".",
        "Work-history yes/no questions: answer from the employer list only. Experience yes/no questions: answer Yes only "
        "if the resume shows it. Short free-text questions: one or two honest sentences tied to the job.",
        f"EMPLOYERS: {employers}",
        f"PROFILE: {json.dumps({k: v for k, v in facts.items() if v not in (None, 'TODO')})}",
        f"RESUME:\n{resume[:RESUME_CHARS]}",
        f"JOB:\n{(job.get('title') or '')} at {(job.get('company') or '')}\n{(job.get('description') or '')[:JD_CHARS]}",
        f"QUESTION: {label}",
    ]
    if options:
        lines.append("The answer MUST be exactly one of: " + json.dumps(options))
    lines.append('Reply with JSON only: {"answer": "...", "confidence": "high|medium|low", "evidence": "..."}. '
                 'The evidence MUST be a short phrase copied from the RESUME or PROFILE, never from the JOB. '
                 'The JOB only tells you what is being asked about.')
    return "\n\n".join(lines)


COMMON_WORDS = {"have", "has", "had", "describe", "what", "which", "please", "are", "does", "did", "can", "could", "would", "will",
                "why", "how", "tell", "explain", "provide", "mention", "share", "list", "years", "year", "experience", "when", "where",
                "who", "your", "you", "yes", "the", "any", "your", "this", "that", "with", "from", "currently", "previously"}


def named_terms_missing(label, source_text, extra=""):
    known = (source_text + " " + extra).lower()
    missing = []
    for word in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]*", label):
        if (word[0].isupper() or word.isupper()) and len(word) >= 3 and word.lower() not in COMMON_WORDS and not re.search(rf"(?<![a-z0-9]){re.escape(word.lower())}(?![a-z0-9])", known):
            missing.append(word)
    return missing


def _ask_model(prompt):
    reply = llm.chat([{"role": "user", "content": prompt}], json_mode=True, timeout=180)
    try:
        return json.loads(reply) if reply else None
    except ValueError as e:
        logging.warning("answers: model reply was not JSON (%s)", type(e).__name__)
        return None


def _facts_text(profile):
    keys = ("current_title", "current_company", "location", "notice_period", "availability", "years_experience",
            "willing_to_relocate", "education", "certifications", "skills")
    facts = "\n".join(f"{k}: {profile.get(k)}" for k in keys)
    roles = "\n".join(f"{r['company']} {r.get('title', '')} {r['start']} {r.get('end') or 'present'}"
                      for r in profile.get("experience") or [])
    return resume_text(profile) + "\n" + facts + "\n" + roles


def _evidenced_answer(prompt, source_text):
    for attempt in range(2):
        data = _ask_model(prompt)
        if not data or str(data.get("confidence", "")).lower() not in ("high", "medium"):
            return None
        if _in_resume(str(data.get("evidence", "")), source_text):
            return data
        prompt += ("\n\nYour evidence was not found in the RESUME or PROFILE. Answer again: copy a phrase that really "
                   "appears in the RESUME or PROFILE, or set confidence to \"low\" if there is none.")
    return None


PREFERENCE_Q = re.compile(r"interested in|are you interested|willing|comfortable|are you ok|r u |open to|prefer|"
                          r"available (for|to|on)|would you (like|accept)|contract|permanent|hybrid|remote|on-?site|relocat", re.I)


def ask(label, options, profile, job=None):
    if not match.llm_answers_enabled():
        return None
    if PREFERENCE_Q.search(label):
        return None
    unknown = named_terms_missing(label, _facts_text(profile), (job or {}).get("company", "") + " " + (job or {}).get("title", ""))
    if unknown:
        logging.info("answers: '%s' names %s, which is not in your resume; left for you", label[:50], ", ".join(unknown[:3]))
        return None
    data = _evidenced_answer(_prompt(label, options, profile, resume_text(profile), job or {}), _facts_text(profile))
    if not data:
        return None
    answer, evidence = str(data.get("answer", "")).strip(), str(data.get("evidence", "")).strip()
    if not answer or answer.lower() in ("unknown", "n/a", "none"):
        return None
    if options:
        match_opt = next((o for o in options if o.strip().lower() == answer.lower()), None)
        if not match_opt:
            return None
        answer = match_opt
    if answer.lower().startswith("yes") and not evidence:
        return None
    if not _covers_key_terms(label, evidence):
        logging.info("answers: rejected '%s' (evidence does not mention its key terms)", label[:60])
        return None
    return {"answer": answer, "evidence": evidence}


OTHER_COUNTRY = re.compile(
    r"\b(u\.?s\.?a?|united states|america|uk|u\.k\.|united kingdom|canada|europe|eu|germany|australia|singapore|"
    r"uae|dubai|japan|china|ireland|france|netherlands)\b", re.I)


def visa_answer(label, options, profile, job=None):
    low = label.lower()
    if not re.search(r"visa|sponsor|authori[sz]ed to work|right to work|work permit|legally", low):
        return None
    if OTHER_COUNTRY.search(label):
        return None
    if profile.get("work_authorization", {}).get("needs_sponsorship") is not False:
        return None
    if re.search(r"authori[sz]ed|right to work|legally|eligible", low) and "india" not in low:
        head = ((job or {}).get("page_head", "") + " " + (job or {}).get("title", "")).lower()
        if not ("india" in head and not OTHER_COUNTRY.search(head)):
            return None
    asks_ability = bool(re.search(r"without|able to work|authori[sz]ed|right to work|legally|eligible", low))
    want = "yes" if asks_ability else "no"
    if options:
        meaning = {"no": r"^no\b|^none\b|\bnot? (need|require)|do not|don't|\bnone needed\b",
                   "yes": r"^yes\b"}[want]
        pick = next((o for o in options if re.search(meaning, o.strip(), re.I)), None)
        if not pick:
            return None
        return {"answer": pick, "evidence": "profile: needs_sponsorship false"}
    return {"answer": want.capitalize(), "evidence": "profile: needs_sponsorship false"}


QUESTION_BANK = paths.ROOT / "config" / "question_bank.yaml"
BANK_HEADER = ("# Questions the agent met and could not answer. Fill in `answer:` for any of them (for a dropdown, use one of the\n"
               "# listed options). Filled answers are used from then on, for every job that asks the same question. Leave\n"
               "# `answer` empty to keep it for yourself. The agent adds new questions here automatically.\n")


def _bank_key(label):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", label.lower())).strip()[:200]


def _load_bank():
    if not QUESTION_BANK.exists():
        return {}
    with open(QUESTION_BANK, encoding="utf-8") as f:
        entries = (yaml.safe_load(f) or {}).get("questions") or []
    return {_bank_key(e.get("question", "")): e for e in entries if isinstance(e, dict)}


def bank_answer(label, options):
    entry = _load_bank().get(_bank_key(label))
    value = str((entry or {}).get("answer") or "").strip()
    if not value:
        return None
    if options:
        value = match_option(value, options)
        if not value:
            return None
    return {"answer": value, "evidence": "question_bank.yaml (your answer)"}


def remember_unknown(label, options, company=""):
    bank = _load_bank()
    key = _bank_key(label)
    if not key:
        return False
    entry = bank.setdefault(key, {"question": label.strip(), "options": list(options or []), "answer": "", "seen_at": []})
    new = not entry.get("seen_at")
    if company and company not in entry.setdefault("seen_at", []):
        entry["seen_at"].append(company)
    with open(QUESTION_BANK, "w", encoding="utf-8") as f:
        f.write(BANK_HEADER)
        yaml.safe_dump({"questions": list(bank.values())}, f, allow_unicode=True, sort_keys=False, width=110)
    return new


SOURCE_WORDS = re.compile(r"career|company.*(site|website)|website", re.I)


def _range_holds(option, number):
    o = option.lower().replace("to", "-")
    m = re.search(r"([0-9]+(?:[.][0-9]+)?)\s*-\s*([0-9]+(?:[.][0-9]+)?)", o)
    if m:
        return float(m[1]) <= number <= float(m[2]) and not (number == float(m[2]) and False)
    m = re.search(r"(?:<|less than|below|under)\s*([0-9]+(?:[.][0-9]+)?)", o)
    if m:
        return number < float(m[1])
    m = re.search(r"([0-9]+(?:[.][0-9]+)?)\s*\+|(?:more than|above|over)\s*([0-9]+(?:[.][0-9]+)?)", o)
    return bool(m) and number >= float(m[1] or m[2])


def match_option(value, options):
    low = value.lower().strip()
    if re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", low) and not any(o.strip() == low for o in options):
        hit = next((o for o in options if _range_holds(o, float(low))), None)
        if hit:
            return hit
    for test in (lambda o: o.lower().strip() == low,
                 lambda o: len(low) >= 4 and re.search(rf"(?<!\w){re.escape(low)}(?!\w)", o.lower()),
                 lambda o: low == "company website" and SOURCE_WORDS.search(o),
                 lambda o: low == "immediate" and re.search(r"15 days or less|less than 15|0 ?- ?15 days|within 15 days|up to 15 days|^15 days$", o.lower())):
        pick = next((o for o in options if test(o)), None)
        if pick:
            return pick
    return None


def prior_employer_answer(label, options, profile):
    if not re.search(r"(previously|formerly|ever|before) (been )?(employed|worked)|(previous|former) (employee|employer)|"
                     r"\bex[- ][a-z]+ (employee|employer)|are you an? (ex|former)[- ]", label, re.I):
        return None
    if re.search(r"famil|relative|friend|spouse", label, re.I):
        return None
    mine = [r["company"].split()[0].lower() for r in profile.get("experience") or [] if r.get("company")]
    want = "Yes" if any(re.search(rf"(?<!\w){re.escape(m)}(?!\w)", label.lower()) for m in mine) else "No"
    if options:
        pick = next((o for o in options if o.strip().lower() == want.lower()), None)
        if not pick:
            return None
        want = pick
    elif want == "No" and re.search(r"\bn/?a\b", label, re.I):
        want = "NA"
    return {"answer": want, "evidence": "profile: employers " + ", ".join(r["company"] for r in profile.get("experience") or [])}


WHY_Q = re.compile(r"why (do|would|are) you .*(want|interested|like|join|apply)|what (attracts|excites|interests) you|why .* (join|work (at|for|with))", re.I)


def why_answer(label, job, profile):
    template = (profile.get("answers") or {}).get("why_this_role")
    if not WHY_Q.search(label) or template in (None, "", "TODO"):
        return None
    m = re.search(r"(?:at|for|with|join) (.+?)\s*[?.]?\s*$", label.strip())
    company, title = (m.group(1).strip() if m else ""), ((job or {}).get("title") or "").strip()
    if not company or not title:
        return None
    return {"answer": template.format(company=company, title=title), "evidence": "profile: answers.why_this_role"}


def declaration_answer(label, options, profile, today=None):
    d = profile.get("declarations") or {}
    low = label.lower()
    pick = lambda want: next((o for o in options if o.strip().lower() == want.lower()), None) if options else want
    if d.get("family_at_company") is False:
        if re.search(r"name of the (employee|person|relative|family)|if you answered .?yes", low):
            return {"answer": "N/A", "evidence": "profile: declarations.family_at_company false"}
        if re.search(r"famil|relative", low) and re.search(r"work|employ", low):
            ans = pick("No")
            return {"answer": ans, "evidence": "profile: declarations.family_at_company false"} if ans else None
    if d.get("background_check_consent") is True and "background check" in low and re.search(r"understand|consent|authori[sz]e|agree|acknowledge", low):
        ans = pick("Yes")
        return {"answer": ans, "evidence": "profile: declarations.background_check_consent"} if ans else None
    name = d.get("signature_name")
    if d.get("certification_agree") is True and name and not options and re.search(r"certif|attest|agree", low) and re.search(r"type your (full )?name|name and (the )?date|signature", low):
        when = (today or date.today()).strftime("%d %b %Y")
        return {"answer": f"{name} {when}" if re.search(r"date", low) else name, "evidence": "profile: declarations.signature_name"}
    return None


def veteran_answer(label, options, profile):
    if not re.search(r"veteran", label, re.I) or re.search(r"relative|family|spouse|dependent|friend", label, re.I) \
            or profile.get("veteran") is not False:
        return None
    if not options:
        return {"answer": "No", "evidence": "profile: veteran false"}
    pick = next((o for o in options if re.search(r"\bnot\b.*veteran|^no\b", o.strip(), re.I)), None)
    return {"answer": pick, "evidence": "profile: veteran false"} if pick else None


CITIES = ("bengaluru", "bangalore", "chennai", "hyderabad", "pune", "mumbai", "delhi", "new delhi", "gurgaon", "gurugram",
          "noida", "kolkata", "ahmedabad", "kochi", "coimbatore", "jaipur", "chandigarh", "thiruvananthapuram", "indore",
          "nagpur", "lucknow", "bhubaneswar", "mysuru", "surat", "vadodara")
CITY_ALIASES = {"bangalore": "bengaluru", "banglore": "bengaluru", "bengaluru": "bengaluru", "gurgaon": "gurugram",
                "bombay": "mumbai"}


def _city(name):
    return CITY_ALIASES.get(name.lower(), name.lower())


def _job_in_city(job, city):
    text = " ".join(str((job or {}).get(k) or "") for k in ("url", "title", "location", "page_head")).lower()
    return bool(city) and bool(re.search(rf"\b{re.escape(city.lower())}\b", text))


def relocation_answer(label, options, criteria, job=None, home=""):
    low = label.lower()
    if not re.search(r"relocat|willing to (move|shift)|comfortable (moving|shifting|working from)", low):
        return None
    preferred = [p.replace("Remote", "").strip() for p in criteria.get("locations") or []]
    preferred = [p for p in dict.fromkeys(preferred) if p and p.lower() != "india"]
    wanted = {_city(p) for p in preferred}
    candidates = CITIES + tuple(wanted) + tuple(CITY_ALIASES)
    named = [c for c in candidates if re.search(rf"\b{re.escape(c)}\b", low)]
    if not named:
        if not _job_in_city(job, home):
            return None
        if options:
            pick = next((o for o in options if o.strip().lower().startswith("yes")), None) or \
                next((o for o in options if home.lower() in o.lower()), None)
            return {"answer": pick, "evidence": f"the job is in {home}, your home city"} if pick else None
        ask_where = re.search(r"\b(which|what|where)\b", low)
        return {"answer": home if ask_where else "Yes", "evidence": f"the job is in {home}, your home city"}
    ok = any(_city(c) in wanted for c in named)
    want = "yes" if ok else "no"
    if not options and re.search(r"\b(which|what|where)\b", low):
        mine = list(dict.fromkeys(_city(c).title() for c in named if _city(c) in wanted))
        return {"answer": ", ".join(mine), "evidence": f"your preferred locations ({', '.join(preferred)})"} if mine else None
    if options:
        pick = next((o for o in options if o.strip().lower().startswith(want)), None)
        if not pick:
            return None
        answer = pick
    else:
        answer = want.capitalize()
    why = (f"{named[0].title()} is in your preferred locations" if ok else f"{named[0].title()} is not in your preferred locations"
           ) + f" ({', '.join(preferred)})"
    return {"answer": answer, "evidence": why}


LOCATION_Q = re.compile(r"\blocations?\b|\bcity\b|where\b.*\byou\b.*\b(live|reside|stay|based|located)\b"
                        r"|\b(you|currently)( are)? (live|living|reside|residing|stay|staying|based|located)\b", re.I)
NOT_MY_LOCATION = re.compile(r"relocat|prefer|willing|comfortable|this role|the role|office|hybrid|on-?site|remote|commut|available|will you|are you able|attend|drive|interview", re.I)


def home_location(profile):
    loc = profile.get("location") or {}
    return ", ".join(str(loc[k]) for k in ("city", "state", "country") if loc.get(k) not in (None, "", "TODO"))


def location_answer(label, options, profile):
    if not LOCATION_Q.search(label) or NOT_MY_LOCATION.search(label):
        return None
    loc = profile.get("location") or {}
    city, country = str(loc.get("city") or ""), str(loc.get("country") or "")
    if not city or city == "TODO":
        return None
    if not options:
        return {"answer": home_location(profile), "evidence": "profile: location"}
    named = [o for o in options if re.search(rf"\b{re.escape(city)}\b", o, re.I)]
    pick = named[0] if named else next(
        (o for o in options if country and country.lower() in o.lower() and re.search(r"\bother\b|\banywhere\b|\belsewhere\b", o, re.I)), None)
    return {"answer": pick, "evidence": "profile: location"} if pick else None


def _date_of_birth(low):
    try:
        d = date.fromisoformat(os.environ.get("DATE_OF_BIRTH", "").strip())
    except ValueError:
        return None
    text = low.replace(" ", "")
    for hint, fmt in (("mm/dd/yyyy", "%m/%d/%Y"), ("yyyy-mm-dd", "%Y-%m-%d"), ("yyyy/mm/dd", "%Y/%m/%d"),
                      ("dd-mm-yyyy", "%d-%m-%Y"), ("dd.mm.yyyy", "%d.%m.%Y"), ("ddmmyyyy", "%d%m%Y")):
        if hint in text:
            return d.strftime(fmt)
    return d.strftime("%d/%m/%Y")


def facts_answer(label, options, profile, criteria):
    low = label.lower()
    if re.search(r"\bpan\b.{0,20}(number|no\b|card|details)|permanent account number", low) and not options:
        pan = os.environ.get("PAN_NUMBER", "").strip()
        return {"answer": pan, "evidence": "PAN_NUMBER in .env"} if re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", pan) else None
    if re.search(r"date of birth|\bdob\b|birth ?date|\bd\.?o\.?b\b", low) and not options:
        dob = _date_of_birth(low)
        if dob:
            return {"answer": dob, "evidence": "DATE_OF_BIRTH in .env"}
        return None
    if re.search(r"current(ly)? (organi[sz]ation|company|employer)|which is your current (organi[sz]ation|company)", low) and not options:
        company = profile.get("current_company")
        return {"answer": company, "evidence": "profile: current_company"} if company not in (None, "", "TODO") else None
    if re.search(r"(do you|have you|are you).*(certified|certification)|^\s*any certificat", low) and not re.search(r"read|understand|agree|above|attest", low):
        mine = " ".join(str(c) for c in profile.get("certifications") or []).lower()
        words = [w for w in re.findall(r"[a-z]{4,}", low) if w not in ("have", "certification", "certified", "that", "with", "your", "from")]
        want = "Yes" if any(w in mine for w in words) else "No"
        ans = next((o for o in options if o.strip().lower() == want.lower()), None) if options else want
        return {"answer": ans, "evidence": "profile: certifications"} if ans else None
    if re.search(r"last working (day|data|date)|\blwd\b|last day (of|at) (work|your)|notice (end|expir)|relieving date", low):
        notice = profile.get("notice_period")
        if notice not in (None, "", "TODO") and not options:
            return {"answer": str(notice), "evidence": "profile: notice_period"}
    if re.search(r"(preferred|expected|earliest) (start|joining) date|date of joining|available from|when can you (start|join)", low) and not options:
        notice = profile.get("notice_period")
        return {"answer": str(notice), "evidence": "profile: notice_period"} if notice not in (None, "", "TODO") else None
    if re.search(r"preferred .{0,20}location|location preference", low) and not options:
        loc = (profile.get("location") or {}).get("city")
        return {"answer": str(loc), "evidence": "profile: location"} if loc else None
    role = re.search(r"years? of experience (do you have )?(as|in) (an? )?(ai|ml|gen|data|software|llm)[a-z /&-]*engineer(ing)?" , low)
    if role and profile.get("years_experience") not in (None, "", "TODO"):
        ai = ai_years(profile) if AI_TOPIC.search(low) else None
        years = str(ai if ai is not None else int(float(profile["years_experience"])))
        pick = match_option(years, options) if options else years
        return {"answer": pick, "evidence": "profile: years_experience"} if pick else None
    named = [c for c in CITIES if re.search(rf"(?<![a-z]){c}(?![a-z])", low)]
    if named and re.search(r"(available|ok|willing|comfortable|fine) (for|to work|with|in)|work location", low) \
            and options and {o.strip().lower() for o in options} <= {"yes", "no"}:
        wanted = {_city(p.replace("Remote", "").strip()) for p in criteria.get("locations") or []}
        ok = any(_city(c) in wanted for c in named)
        ans = next((o for o in options if o.strip().lower() == ("yes" if ok else "no")), None)
        return {"answer": ans, "evidence": "preferred locations: " + ", ".join(sorted(wanted))} if ans else None
    cities = [o for o in options if o.strip().lower() not in ("yes", "no")] if options else []
    if cities and len(cities) == len(options) and re.search(r"reside|residing|located|relocat|city|location", low):
        here = str((profile.get("location") or {}).get("city") or "").lower()
        preferred = [_city(p.replace("Remote", "").strip()) for p in criteria.get("locations") or []]
        pick = next((o for o in cities if here and _city(here) in _city(o.strip()).replace(',', ' ').split()), None) if not re.search(r"relocat", low) or "resid" in low else None
        pick = pick or next((o for p in preferred for o in cities if p and _city(o.strip()) == p), None)
        return {"answer": pick, "evidence": "profile: location / preferred locations"} if pick else None
    return None


def answer_question(label, options, profile, job=None):
    mine = bank_answer(label, options)
    if mine:
        return mine
    visa = visa_answer(label, options, profile, job)
    if visa:
        return visa
    from jobs import find
    reloc = relocation_answer(label, options, find.load_criteria(), job, str((profile.get("location") or {}).get("city") or ""))
    if reloc:
        return reloc
    vet = veteran_answer(label, options, profile) or prior_employer_answer(label, options, profile) or why_answer(label, job, profile) or declaration_answer(label, options, profile)
    if vet:
        return vet
    from jobs import find as _find
    known = facts_answer(label, options, profile, _find.load_criteria())
    if known:
        return known
    here = location_answer(label, options, profile)
    if here:
        return here
    if is_human_only(label) or re.search(r"relocat|negotiat", label, re.I):
        return None
    if is_years_question(label):
        found = years_answer(label, profile)
        if not found:
            return None
        pick = match_option(found[0], options) if options else found[0]
        return {"answer": pick, "evidence": found[1]} if pick else None
    yes = yes_experience(label, options, profile)
    if yes:
        return {"answer": yes[0], "evidence": yes[1]}
    return ask(label, options, profile, job)
