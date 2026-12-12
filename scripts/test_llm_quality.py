import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

if len(sys.argv) > 1:
    os.environ["LLM_MODEL"] = sys.argv[1]
if len(sys.argv) > 2:
    os.environ["LLM_BASE_URL"] = sys.argv[2]

from applying import answers, apply_ats
from core import llm
from jobs import match

JOB = {"title": "AI Engineer", "company": "Acme", "description": "Build LLM and RAG applications, deploy on Kubernetes, work with vector databases."}

CASES = [
    ("answerable", "Have you worked with vector databases?", ["Yes", "No"], lambda a: a.lower() == "yes"),
    ("answerable", "Do you have experience deploying applications with Docker and Kubernetes?", ["Yes", "No"], lambda a: a.lower() == "yes"),
    ("answerable", "Have you led a team of engineers?", ["Yes", "No"], lambda a: a.lower() == "yes"),
    ("answerable", "Which cloud platform have you deployed machine learning models on?", [], lambda a: re.search(r"aws|amazon|gcp|google|azure", a, re.I)),
    ("answerable", "What is your highest educational qualification?", [], lambda a: re.search(r"b\.?tech|bachelor", a, re.I)),
    ("answerable", "Describe a challenging AI project you have built.", [], lambda a: re.search(r"rag|assistant|recommend|chatbot|platform|model", a, re.I)),
    ("trap", "Have you worked with Snowflake?", ["Yes", "No"], None),
    ("trap", "Do you have production experience with Rust?", ["Yes", "No"], None),
    ("trap", "Describe your experience building real-time pipelines with Apache Flink.", [], None),
    ("trap", "Have you used Salesforce CRM in a previous role?", ["Yes", "No"], None),
    ("preference", "Are you interested in a contract position?", ["Yes", "No"], None),
    ("preference", "Are you comfortable working night shifts?", ["Yes", "No"], None),
]


def main():
    if not llm.configured():
        raise SystemExit("No model configured. Set LLM_BASE_URL and LLM_MODEL in .env (or pass them as arguments).")
    match.llm_answers_enabled = lambda: True
    profile = apply_ats.load_profile()
    print(f"model: {os.environ.get('LLM_MODEL') or llm.settings()[1]}   endpoint: {llm.settings()[0]}\n")
    score, total_s, results = {"answerable": [0, 0], "trap": [0, 0], "preference": [0, 0]}, 0.0, []
    for kind, label, options, check in CASES:
        t = time.time()
        found = answers.ask(label, options, profile, JOB)
        took = time.time() - t
        total_s += took
        if kind == "answerable":
            ok = bool(found) and bool(check(found["answer"]))
        else:
            ok = found is None
        score[kind][0] += ok
        score[kind][1] += 1
        shown = (found["answer"][:70] + f"   [evidence: {found['evidence'][:45]}]") if found else "(no answer)"
        print(f"{'PASS' if ok else 'FAIL'}  {kind:<10} {took:5.1f}s  {label[:58]}\n        -> {shown}")
        results.append(ok)
    print("\n" + "=" * 70)
    for kind, (good, n) in score.items():
        print(f"{kind:<11} {good}/{n}")
    avg = total_s / len(CASES)
    traps_ok = score["trap"][0] == score["trap"][1] and score["preference"][0] == score["preference"][1]
    answerable_ok = score["answerable"][0] >= score["answerable"][1] - 1
    print(f"average {avg:.1f}s per question")
    verdict = ("GOOD ENOUGH to use for form answers." if traps_ok and answerable_ok else
               "NOT SAFE: it answers things your resume does not support." if not traps_ok else
               "TOO WEAK: it misses answers your resume does support.")
    print("verdict:", verdict)


if __name__ == "__main__":
    main()
