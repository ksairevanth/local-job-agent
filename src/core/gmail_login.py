from google_auth_oauthlib.flow import InstalledAppFlow

from core import paths

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def main():
    if not paths.GMAIL_CREDENTIALS.exists():
        raise SystemExit(f"Put the OAuth client file you downloaded from Google Cloud at: {paths.GMAIL_CREDENTIALS}")
    flow = InstalledAppFlow.from_client_secrets_file(str(paths.GMAIL_CREDENTIALS), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    paths.GMAIL_TOKEN.write_text(creds.to_json(), encoding="utf-8")
    print("Signed in. Read-only access saved; the agent can now read verification codes from your Gmail.")


if __name__ == "__main__":
    main()
