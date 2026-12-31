# TRADE FROM 123 (`@tradefrom123`) — Free Social Video Auto-Publisher

100% free (`$0`) automated video pipeline powered by **Google Drive + GitHub Actions + FFmpeg + Gemini API**.  
Upload a raw video to Google Drive once, set a schedule time (IST), and automatically generate:
- SEO Title, Platform Captions & Descriptions
- Relevant Hashtags
- SEBI-compliant Educational Disclaimer (matching `index.html`)
- Location Metadata (`India` by default, or extracted/overridden)
- Automatic formatting & publishing to **YouTube**, **Facebook Page (Reels & Videos)**, and **Instagram Reels**.

> **Privacy Note:** Because this repository is public (and hosts [`pankajsha59.github.io/tradefrom123`](https://pankajsha59.github.io/tradefrom123/)), **zero tokens, videos, schedules, or logs are ever committed to Git**. All secrets live in **GitHub Repository Secrets**, and all video queues/receipts live privately in your **Google Drive** folder `TradeFrom123_AutoPost/`.

---

## How to Use (Day-to-Day)

### Option 1: Drop in Google Drive (Hands-Free)
1. Upload your raw video (`.mp4`, `.mov`, `.mkv`, etc.) into Google Drive → `TradeFrom123_AutoPost/To_Post/`.
2. Name the file with the **IST (`Asia/Kolkata`) posting time**, for example:
   - `2026-12-31_19-30__IPO_Allotment_Strategy.mp4` → posts on **31 Dec 2026 at 7:30 PM IST**.
   - `my_video.mp4` (no timestamp) → posts immediately on the next cron run.
3. *(Optional)* Drop a `.txt` or `.json` file with the exact same name (e.g., `my_video.txt`):
   ```text
   time: 2026-12-31 19:30
   topic: 5 Small Cap IPOs to Watch
   location: Mumbai, India
   platforms: youtube, facebook, instagram
   ```
4. **How scheduling works:**
   - **YouTube** uploads immediately and schedules natively with `publishAt`.
   - **Instagram Reels** and **Facebook Reels** publish automatically via the 15-minute GitHub Actions schedule when your target time arrives.
   - Once all platforms finish, the video moves automatically from `To_Post/` to `Posted/`.

### Option 2: Manual / On-Demand Run
Open **Actions → Auto Publish Videos → Run workflow** on GitHub and pass:
- `drive_file_id` (or filename in `To_Post/`)
- `scheduled_time` (e.g. `2026-12-31 19:30` or `now`)
- Optional `topic_hint`, `location`, `platforms`, `dry_run`

---

## One-Time Free (`$0`) Setup

### Step 1: Merge This Setup & Prepare Accounts
1. Merge the pull request into `main` so GitHub Actions (`schedule`) activates.
2. **Facebook Page:** Create a free Facebook Page for `TRADE FROM 123` (Meta's API only posts to Pages, not personal profiles).
3. **Instagram:** Ensure `@tradefrom123` is switched to **Creator** or **Business** and **linked to your Facebook Page** (*Facebook Page Settings → Linked accounts → Instagram*).

### Step 2: Google Cloud (`YouTube + Google Drive`) — `$0`, No Credit Card
1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a project (e.g. `tradefrom123-publisher`).
2. Under **APIs & Services → Library**, enable:
   - **YouTube Data API v3**
   - **Google Drive API**
   - *(Optional)* **Google Sheets API**
3. Under **Google Auth platform → Audience**, set User Type to **External**, fill in app name/email, and click **Publish App** (keeps your own personal refresh token from expiring every 7 days).
4. Under **Clients → Create Client → Desktop app**, download the JSON as `client_secret.json`.
5. Run the helper script once (locally or in free [Google Cloud Shell](https://shell.cloud.google.com/)):
   ```bash
   pip install google-auth-oauthlib
   python scripts/get_google_refresh_token.py --client-secrets client_secret.json --manual
   ```
   Copy `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REFRESH_TOKEN`.

### Step 3: Meta Developer App (`Facebook Page + Instagram Reels`) — `$0`
1. Open [Meta for Developers](https://developers.facebook.com/) → **My Apps → Create App → Other → Business**.
2. In **App Settings → Basic**, note your **App ID** and **App Secret**, and use these already-live compliance URLs:
   - Privacy Policy URL: `https://pankajsha59.github.io/tradefrom123/privacy-policy.html`
   - Terms of Service URL: `https://pankajsha59.github.io/tradefrom123/terms.html`
   - Data Deletion URL: `https://pankajsha59.github.io/tradefrom123/data-deletion.html`
3. Add **Facebook Login for Business** and **Instagram**.
4. Open [Graph API Explorer](https://developers.facebook.com/tools/explorer/), choose your app, add permissions:
   `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`
   and generate a User Access Token (approving your Page & `@tradefrom123` IG).
5. Run the token helper script to get your permanent Page Token & IDs:
   ```bash
   pip install requests
   python scripts/get_meta_tokens.py --app-id YOUR_APP_ID --app-secret YOUR_APP_SECRET --short-token YOUR_TOKEN
   ```
   Copy `META_ACCESS_TOKEN`, `META_PAGE_TOKEN`, `META_PAGE_ID`, and `META_IG_USER_ID`.

### Step 4: Free Gemini API Key (`$0`)
1. Open [Google AI Studio](https://aistudio.google.com/) → **Get API key → Create API key**.
2. Copy `GEMINI_API_KEY`.

### Step 5: Add GitHub Repository Secrets
Go to **GitHub Repo → Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret Name | Required? | Purpose |
|---|---|---|
| `GOOGLE_CLIENT_ID` | Yes | Google OAuth Client ID |
| `GOOGLE_CLIENT_SECRET` | Yes | Google OAuth Client Secret |
| `GOOGLE_REFRESH_TOKEN` | Yes | Long-lived Drive + YouTube refresh token |
| `GEMINI_API_KEY` | Recommended | Free AI video analysis for titles/captions/hashtags |
| `META_ACCESS_TOKEN` | Yes (IG/FB) | Long-lived User or System User token |
| `META_PAGE_TOKEN` | Recommended | Non-expiring Facebook Page token |
| `META_PAGE_ID` | Optional | Auto-discovered if omitted |
| `META_IG_USER_ID` | Optional | Auto-discovered from linked Page if omitted |

### Step 6: Initialize Drive Folders & Test
1. Run **Actions → Auto Publish Videos → Run workflow** with `setup_drive_only: true` — this creates `TradeFrom123_AutoPost/To_Post/`, `Posted/`, and `Failed/` in your Google Drive.
2. Upload a test clip into `To_Post/` and run once with `dry_run: true` to inspect the generated title, description, hashtags, and disclaimer in the Actions log!
