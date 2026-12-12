# Contributing

Thanks for helping. Bug fixes, new job platforms (see "Job platforms" in the README), new form-question rules and documentation improvements are all welcome.

## Getting started

1. Fork the repo and create a branch: `git checkout -b feature/short-name`.
2. Set it up as described in the [README](README.md).
3. Keep your personal data out of commits:
   `git update-index --skip-worktree config/profile.yaml config/criteria.yaml config/question_bank.yaml`

## Ground rules

These keep the agent safe for everyone who runs it. Pull requests that break them will not be merged.

- **No submitting without approval.** Every submit path goes through `/approve` or the `approve_all` confirmation, and respects `auto_submit: false`.
- **No invented answers.** Form answers come only from the profile, the resume or the question bank. If none of them covers a question, the job stops and the question goes to the user.
- **No CAPTCHA solving** and no automation of sites whose terms forbid it (LinkedIn, Indeed, Naukri, Glassdoor stay on the blocked lists).
- **No secrets outside `.env`.** Never log tokens or URLs that contain them.
- **No hard-coded paths.** Every location comes from `src/core/paths.py`.
- **`/stop` must always work.** Long loops check the stop file.

## Code style

- Keep functions small, with one job each.
- Put new modules in the matching package (`core`, `jobs`, `applying`, `bot`) and import by package, e.g. `from core import tracker`.
- Write readable names instead of comments; the codebase carries no comments or docstrings.
- Make sure the code compiles: `python -m compileall -q src scripts`.

## Pull requests

- One topic per pull request, with a clear description of what changed and why.
- Say how you tested it (command run, site and form type).
- Never include real personal data, resumes, `.env` files, databases or screenshots of real applications.

## Reporting bugs

Open an issue with the command you ran, what you expected and what happened. Paste relevant lines from `logs/run.log` after removing anything personal.
