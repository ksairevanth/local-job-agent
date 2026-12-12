from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
DATA = ROOT / "data"
DB_PATH = DATA / "jobs.db"
BROWSER_PROFILE = DATA / "browser-profile"
SCREENSHOTS = DATA / "screenshots"
RESUMES = DATA / "resumes"
STOP_FILE = DATA / "STOP"
GMAIL_CREDENTIALS =DATA / "gmail_credentials.json"
GMAIL_TOKEN = DATA / "gmail_token.json"
APPROVE_ALL_TRIGGER = DATA / "approve_all.trigger"
DISCOVERY_LAST_RUN = DATA / "discovery_last_run.txt"
DISCOVERED_BOARDS = DATA / "discovered_boards.json"
APIFY_SWITCH_NOTIFIED = DATA / "apify_switch_notified.txt"
LOG_FILE = ROOT / "logs" / "run.log"
XLSX_PATH = ROOT / "Applications.xlsx"
PROFILE_YAML = ROOT / "config" / "profile.yaml"
CRITERIA_YAML = ROOT / "config" / "criteria.yaml"
PYTHON = ROOT / "venv" / "Scripts" / "python.exe"

DATA.mkdir(exist_ok=True)
