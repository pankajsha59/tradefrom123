"""One-time helper to extend a short-lived Meta token and inspect Page + Instagram IDs."""

from __future__ import annotations

import argparse
import requests


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect and extend Meta Graph API tokens")
    parser.add_argument("--app-id", required=True, help="Meta App ID")
    parser.add_argument("--app-secret", required=True, help="Meta App Secret")
    parser.add_argument("--short-token", required=True, help="Short-lived User Token from Graph API Explorer")
    parser.add_argument("--graph-version", default="v26.0")
    args = parser.parse_args()

    base = f"https://graph.facebook.com/{args.graph_version}"
    ext = requests.get(
        f"{base}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": args.app_id,
            "client_secret": args.app_secret,
            "fb_exchange_token": args.short_token,
        },
        timeout=30,
    ).json()
    if "error" in ext:
        raise SystemExit(f"Token exchange failed: {ext}")

    long_user_token = ext["access_token"]
    pages = requests.get(
        f"{base}/me/accounts",
        params={
            "fields": "id,name,access_token,instagram_business_account",
            "access_token": long_user_token,
        },
        timeout=30,
    ).json()

    print("\n=== Long-Lived User Token (valid ~60 days) ===")
    print(f"META_ACCESS_TOKEN = {long_user_token}")
    print("\n=== Discovered Facebook Pages & Linked Instagram Accounts ===")
    for p in pages.get("data", []):
        ig_id = (p.get("instagram_business_account") or {}).get("id", "")
        print(f"- Page Name: {p.get('name')}")
        print(f"  META_PAGE_ID    = {p.get('id')}")
        print(f"  META_PAGE_TOKEN = {p.get('access_token')}  (does not expire unless password/role changes)")
        print(f"  META_IG_USER_ID = {ig_id or '(not linked yet)'}")


if __name__ == "__main__":
    main()
