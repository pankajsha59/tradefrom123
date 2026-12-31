"""One-time helper to generate a Google OAuth2 refresh token for Drive + YouTube + Sheets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Google OAuth refresh token")
    parser.add_argument(
        "--client-secrets",
        default="client_secret.json",
        help="Path to OAuth Desktop client JSON downloaded from Google Cloud Console",
    )
    parser.add_argument(
        "--manual",
        action="store_true",
        help="Manual redirect copy/paste flow using http://localhost (for headless shells)",
    )
    args = parser.parse_args()

    secrets_path = Path(args.client_secrets)
    if not secrets_path.exists():
        raise FileNotFoundError(
            f"{secrets_path} not found. Download your Desktop OAuth client JSON from Google Cloud Console."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(secrets_path), scopes=SCOPES)
    if args.manual:
        flow.redirect_uri = "http://localhost:8080/"
        auth_url, _ = flow.authorization_url(
            access_type="offline",
            prompt="consent",
            include_granted_scopes="true",
        )
        print("\n1. Open this URL in your browser and approve access:")
        print(f"\n{auth_url}\n")
        print(
            "2. After approving, your browser will redirect to http://localhost:8080/?code=... "
            "(the page may show 'site can't be reached' — that is normal)."
        )
        redirected = input("3. Paste the FULL URL from your browser address bar here: ").strip()
        if redirected.startswith("http"):
            qs = parse_qs(urlparse(redirected).query)
            code = (qs.get("code") or [""])[0]
        else:
            code = redirected
        if not code:
            raise SystemExit("No authorization code found in pasted URL.")
        flow.fetch_token(code=code)
        creds = flow.credentials
    else:
        creds = flow.run_local_server(
            port=8080,
            access_type="offline",
            prompt="consent",
            include_granted_scopes="true",
        )

    client_info = json.loads(secrets_path.read_text(encoding="utf-8"))
    cfg = client_info.get("installed") or client_info.get("web") or {}

    print("\n=== Save these 3 values as GitHub Repository Secrets ===")
    print(f"GOOGLE_CLIENT_ID     = {cfg.get('client_id', '')}")
    print(f"GOOGLE_CLIENT_SECRET = {cfg.get('client_secret', '')}")
    print(f"GOOGLE_REFRESH_TOKEN = {creds.refresh_token}")


if __name__ == "__main__":
    main()
