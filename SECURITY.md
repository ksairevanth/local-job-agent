# Security Policy

This agent handles personal data and credentials (Telegram token, mail access, form answers). Please report vulnerabilities privately.

## Reporting

Use GitHub's **Report a vulnerability** button under the repository's Security tab. Do not open a public issue for security problems.

Include what is affected, how to reproduce it and the impact. You should get a reply within a week.

## In scope

- Secrets or personal data leaking into logs, the Excel report, screenshots or commits
- The Telegram bot obeying users not listed in `TELEGRAM_ALLOWED_USERS`
- Applications submitted without approval, or `/stop` failing to halt a run
