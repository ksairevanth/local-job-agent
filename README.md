# Local Job Agent

A job-hunting agent that runs on your own PC. It finds jobs on the job platforms, careers pages and searches you choose, filters them against your profile with plain rules, fills in application forms from your profile and resume, and submits only after you approve over Telegram.

No language model is needed. Everything runs on rules, your profile and your resume. An optional OpenAI-compatible model can be switched on for job scoring and generic form questions.

## Safety rules

- **Approval first.** Nothing is submitted without `/approve <id>`, or `/approve_all` followed by a confirmation. Set `auto_submit: false` to have the agent fill forms and leave Submit to you.
- **Kill switch.** `/stop` in Telegram, or creating the file `data/STOP`, halts every run.
- **No invented answers.** Answers come only from `config/profile.yaml`, your resume and `config/question_bank.yaml`. A question it cannot answer stops that application and is saved to the question bank for you to answer once.
- **Honest results.** A job counts as applied only when the site shows a confirmation. The agent never submits a form the site rejects and never solves CAPTCHAs.
- **Sites it never automates.** Jobs from LinkedIn, Indeed, Naukri and Glassdoor are never scraped or automated.

## How it works

```
find -> scrape -> score (optional) -> alert on Telegram -> /approve -> fill and submit -> log to Applications.xlsx
```

| Folder | What is in it |
|---|---|
| `src/agent.py` | Single entry point for every command |
| `src/run.py` | Scheduled pipeline: find, scrape, score, discover, report |
| `src/core/` | Paths, SQLite tracker, Excel report, logging, optional LLM client, email verification codes, stats |
| `src/jobs/` | Job platform sources, careers-page scraping, scoring, web discovery, liveness checks |
| `src/applying/` | Application form filling and the rule-based answer engine |
| `src/bot/` | Telegram bot: alerts, commands, plain-text chat |
| `scripts/` | Windows Task Scheduler setup, board importer, resume builder, LLM answer-quality test |
| `config/` | Your profile, search criteria and question bank (sample John Doe data) |

The agent writes everything it creates (`data/`, `logs/`, `Applications.xlsx`) inside the project folder. All of it is gitignored.

## Setup

Requires Python 3.11 or newer. The commands below are for Windows; on macOS or Linux use `venv/bin/python`.

```powershell
git clone https://github.com/ksairevanth/local-job-agent.git
cd local-job-agent
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
copy .env.example .env
```

1. Replace the John Doe sample data in `config/profile.yaml` with your own details and fill in every `TODO`.
2. Edit `config/criteria.yaml`: target roles, keywords, locations, excluded companies and whether to skip contract roles (`skip_contract_roles`). **You choose which recruitment sites to use.** The repo ships with none, and nothing is searched until you add some:
   - `sources`: job platforms to read, and `companies`: the company boards on each. Supported platforms are listed below.
   - `scrape.career_pages`: careers pages to read.
   - `search.sites`: domains for web search.
   - `apify.queries`: Apify searches.

   The commented lines in the file show the format.
3. Put your resume PDF in `data/resumes/` and point `resume_path` in `profile.yaml` at it.
4. Fill in `.env` (see below).

Your real profile is personal data. Before contributing, keep your edits out of commits:

```powershell
git update-index --skip-worktree config/profile.yaml config/criteria.yaml config/question_bank.yaml
```

### Environment variables (`.env`)

| Variable | Needed for |
|---|---|
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS` | The Telegram bot. Only the listed user IDs are obeyed |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | Optional model (any OpenAI-compatible endpoint, local or hosted) |
| `APIFY_TOKEN` | Optional Apify discovery |
| `APPLY_EMAIL`, `GMAIL_APP_PASSWORD`, `MAIL_USER`, `MAIL_IMAP_HOST`, `MAIL_FOLDER` | Optional: read emailed verification codes over IMAP, read-only |
| `DATE_OF_BIRTH` (YYYY-MM-DD), `PAN_NUMBER` | Optional: answer forms that require them. Kept only in `.env` |

To read verification codes through the Gmail API instead of IMAP, put an OAuth desktop client at `data/gmail_credentials.json` and run `agent.py gmail-login` once.

## Usage

```powershell
venv\Scripts\python.exe src\agent.py help
```

| Command | What it does |
|---|---|
| `run` | Full pipeline once |
| `find` | Fetch jobs from the platforms and companies you configured |
| `scrape` | Read careers pages and fetch job descriptions |
| `match` | Score new jobs (needs a model) |
| `discover`, `search`, `apify` | Find new companies through web search or Apify |
| `apply <url>` | Fill one application form |
| `bot` | Start the Telegram bot |
| `approve-all` | Ask the running bot to work through every ready job |
| `status`, `stats` | Refresh `Applications.xlsx`, show counts and the funnel per source |
| `applied <id>`, `skip <id>` | Update a job by hand |

**Telegram commands:** `/status`, `/jobs`, `/top`, `/job <id>`, `/find`, `/scrape`, `/approve <id>`, `/approve_all`, `/skip <id>`, `/applied <id>`, `/applied_list`, `/otp <code>`, `/stop`, `/resume`, `/help`. Plain-text messages work too.

**Scheduling (Windows):** `powershell -File scripts\schedule.ps1` runs the pipeline at 09:00, 14:00 and 19:00. `powershell -File scripts\schedule_bot.ps1` starts the bot at login.

## Job platforms

Platforms are optional sources that you switch on in `sources`:

| Platform | Read jobs | Fill application forms |
|---|---|---|
| `greenhouse` | Yes | Yes |
| `lever` | Yes | Not yet |

To add a platform, write a fetch function in `src/jobs/find.py` that returns `url`, `company`, `title` and `location` for each job, and register it in `FETCHERS`. Form filling for a new platform goes in `src/applying/` and its name in `FORM_PLATFORMS`.

## Optional language model

Set `LLM_BASE_URL` and `LLM_MODEL` in `.env`, then in `criteria.yaml` turn on `use_local_llm_for_answers` (generic form questions) and/or `use_local_llm` (job scoring and free-text chat). Before trusting a model with form answers, run `python scripts/test_llm_quality.py`. It checks that the model answers what your resume supports and refuses everything else.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem, see [SECURITY.md](SECURITY.md).

## Disclaimer

You are responsible for how you use this tool. Respect each job site's terms of service, apply only to roles you actually want, and review what the agent submits on your behalf.

## License

[MIT](LICENSE)
