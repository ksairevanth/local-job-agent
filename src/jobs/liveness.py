import re

CLOSED_PATTERNS = [
    r"job (is )?no longer available",
    r"job.{0,40}no longer open",
    r"\b(?:job|jobs|position|role|posting|opening|vacancy|requisition|listing)\b[\s\S]{0,60}?(?<!\bapplication\s)(?<!\bform\s)has been filled\b(?!\s+out)",
    r"this job has expired",
    r"job posting has expired",
    r"no longer accepting applications",
    r"this (position|role|job) (is )?no longer",
    r"this (?:job|role|position)(?: listing)? is closed\b(?!-)",
    r"job (listing )?not found",
    r"sorry,? this job was removed",
    r"can't view this job because it's not available",
    r"the page you are looking for doesn.t exist",
    r"the job you(?:'re| are) (?:looking|searching) for (?:may |might |could )?(?:have |has )?closed",
    r"applications?\s+(?:(?:have|are|is)\s+)?closed",
    r"the position you are (?:trying to apply for|looking for) (?:is|has been) (?:no longer|closed|filled)",
]
_CLOSED = [re.compile(p, re.I) for p in CLOSED_PATTERNS]


def normalize(text):
    text = (text or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text)


def closed_reason(text):
    body = normalize(text)
    for pattern in _CLOSED:
        m = pattern.search(body)
        if m:
            return m.group(0)[:90]
    return None
