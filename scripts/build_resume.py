import html
import sys
from pathlib import Path

import yaml
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "resumes" / "John_Doe_Resume.pdf"

HEADLINE = "AI Engineer | GenAI, LLM and RAG Systems"

SUMMARY = ("AI Engineer with 5 years of experience, 3 of them in GenAI. Builds production LLM and RAG applications, "
           "FastAPI backends and cloud-native MLOps.")

HIGHLIGHTS = [
    "Shipped a retrieval-augmented support assistant used by 2,000 agents.",
    "Cut model inference cost by 30% through batching and quantisation.",
    "AWS Certified Machine Learning - Specialty.",
]

SKILLS = [
    ("GenAI", "LLMs, RAG, AI agents, LangChain, prompt engineering, fine-tuning"),
    ("Languages and Frameworks", "Python (FastAPI, Flask), SQL, PyTorch, Scikit-learn, Pandas"),
    ("Data", "PostgreSQL, Redis, Pinecone"),
    ("Cloud and MLOps", "AWS, Docker, Kubernetes, GitHub Actions, CI/CD"),
]

JOBS = [
    {
        "title": "AI Engineer", "company": "Example Corp", "place": "Bengaluru", "dates": "Jun 2022 - Present",
        "note": "",
        "groups": [(None, [
            "Built a RAG assistant over internal documentation with FastAPI, Pinecone and an LLM API.",
            "Deployed services on Kubernetes with GitHub Actions CI/CD and production monitoring.",
        ])],
    },
    {
        "title": "Software Engineer", "company": "Acme Analytics", "place": "", "dates": "Jul 2019 - May 2022", "note": "",
        "groups": [(None, [
            "Developed recommendation models with Scikit-learn and served them through REST APIs.",
            "Built data pipelines on PostgreSQL and Redis.",
        ])],
    },
]

EDUCATION = [
    ("B.Tech, Computer Science", "Example Institute of Technology", "2015 - 2019", "CGPA 8.0"),
]
CERTS = ["AWS Certified Machine Learning - Specialty"]
ACHIEVEMENTS = []

CSS = """
@page { size: A4; margin: 11mm 14mm 10mm 14mm; }
* { box-sizing: border-box; }
body { font-family: Arial, Helvetica, sans-serif; font-size: 9.2pt; line-height: 1.27; color: #111; margin: 0; }
h1 { font-size: 20pt; margin: 0 0 2px 0; letter-spacing: 0.3px; text-align: center; }
.contact { font-size: 9.4pt; margin: 0 0 3px 0; text-align: center; }
.contact a { color: #111; text-decoration: none; }
.headline { font-size: 10.4pt; font-weight: bold; margin: 0 0 2px 0; text-align: center; }

h2 { font-size: 10.4pt; text-transform: uppercase; letter-spacing: 0.6px; border-bottom: 1px solid #222; padding-bottom: 1px; margin: 6px 0 3px 0; }
p { margin: 0 0 3px 0; }
.job { margin-bottom: 5px; page-break-inside: auto; }
.head { display: flex; justify-content: space-between; font-weight: bold; }
.sub { font-style: italic; margin: 0 0 2px 0; }
.proj { font-weight: bold; margin: 3px 0 1px 0; }
ul { margin: 1px 0 2px 0; padding-left: 16px; }
li { margin: 0 0 1.5px 0; }
.skill b { font-weight: bold; }
.edu { display: flex; justify-content: space-between; }
"""


def esc(text):
    return html.escape(text, quote=False)


def build_html(profile):
    email, phone = profile["contact"]["email"], profile["contact"]["phone"]
    digits = "".join(ch for ch in phone if ch.isdigit() or ch == "+")
    shown_phone = phone.replace("+91 ", "+91 ", 1)
    linkedin = str(profile["links"].get("linkedin"))
    parts = [esc(f"{profile['location']['city']}, {profile['location']['state']}"),
             f"<a href='mailto:{esc(email)}'><b>{esc(email)}</b></a>",
             f"<a href='tel:{digits}'><b>{esc(shown_phone)}</b></a>"]
    if linkedin != "TODO":
        parts.append(f"<a href='{esc(linkedin)}'>{esc(linkedin.replace('https://www.', '').rstrip('/'))}</a>")
    contact = " | ".join(parts)
    name = f"{profile['name']['first']} {profile['name']['last']}"
    out = [f"<h1>{esc(name)}</h1>", f"<p class='headline'>{esc(HEADLINE)}</p>", f"<p class='contact'>{contact}</p>",
           "<h2>Professional Summary</h2>", f"<p>{esc(SUMMARY)}</p>",
           "<ul>" + "".join(f"<li>{esc(h)}</li>" for h in HIGHLIGHTS) + "</ul>", "<h2>Technical Skills</h2>"]
    out += [f"<p class='skill'><b>{esc(k)}:</b> {esc(v)}</p>" for k, v in SKILLS]
    out.append("<h2>Professional Experience</h2>")
    for job in JOBS:
        place = f", {esc(job['place'])}" if job["place"] else ""
        out.append("<div class='job'>")
        out.append(f"<div class='head'><span>{esc(job['title'])} - {esc(job['company'])}{place}</span><span>{esc(job['dates'])}</span></div>")
        if job["note"]:
            out.append(f"<p class='sub'>{esc(job['note'])}</p>")
        for heading, bullets in job["groups"]:
            if heading:
                out.append(f"<p class='proj'>{esc(heading)}</p>")
            out.append("<ul>" + "".join(f"<li>{esc(b)}</li>" for b in bullets) + "</ul>")
        out.append("</div>")
    out.append("<h2>Education</h2>")
    out += [f"<div class='edu'><span><b>{esc(d)}</b> - {esc(s)} | {esc(g)}</span><span>{esc(y)}</span></div>" for d, s, y, g in EDUCATION]
    out.append("<h2>Certifications and Achievements</h2>")
    out.append("<ul>" + "".join(f"<li>{esc(c)}</li>" for c in CERTS + ACHIEVEMENTS) + "</ul>")
    return f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{esc(name)} - Resume</title><style>{CSS}</style></head><body>" \
           + "".join(out) + "</body></html>"


def main(out=OUT):
    profile = yaml.safe_load((ROOT / "config" / "profile.yaml").read_text(encoding="utf-8"))
    page_html = build_html(profile)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".html").write_text(page_html, encoding="utf-8")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(page_html, wait_until="load")
        page.pdf(path=str(out), format="A4", print_background=False, prefer_css_page_size=True)
        browser.close()
    print(f"wrote {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)
