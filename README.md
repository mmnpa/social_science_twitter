# Social Science Tweet Curator

Finds popular and controversial English tweets on social science topics (between academic and
public), translates them into Persian with a short context note, and posts them on two X accounts:

- **Persian account:** quote-tweets the original with the translation (a short chain if it is long).
- **Personal/English account:** reposts the original.

It runs every 4 hours: **collect → classify → score → select → translate → post**. Phase 1 is fully
automatic. The design doc lives in the project files (`Social_Science_Tweet_Curator_App_Design_v2.docx`).

> **Risks you accepted.** Collecting uses twscrape with spare X accounts, which is against X's terms;
> those accounts can be locked. Posting drives a real browser, and X's automation rules forbid
> "scripting the X website" with possible permanent suspension, including for your personal account.
> Keep volume low (phase 1 cap: 4 a day) and never use the posting accounts for scraping.

## How it works

| Step | What happens | Where |
|---|---|---|
| Collect | 12 rotating topic searches (`min_faves:70`, English, no replies, last 24 h) plus curated accounts/Lists. Stored in SQLite for 7 days. | `curator/collect.py` |
| Classify | Claude Haiku, 40 tweets per request: on-topic?, discipline, register 1–5 (keep 2–4), stands alone?, abusive?, story slug. | `curator/classify.py` |
| Score | Popularity = engagement vs. audience + likes/hour + views. Controversy = replies & quotes vs. likes, plus an agree/disagree split of ~20 replies for the top 15 (50/50 = real debate). Both relative to the past week. | `curator/score.py` |
| Select | Only tweets above the week's 80th percentile. 2–10 a day (phase 1 cap 4), ≤2 per run, ≤1 per author, ≤2 per discipline, no repeated story, mix of popular and controversial. Last run of the day tops up to the daily minimum. | `curator/picker.py` |
| Translate | Claude Sonnet with `config/style_guide.md`. Context note `🔹 زمینه:` only when needed. Splits into a chain if too long. | `curator/translate.py` |
| Post | Playwright with saved logged-in browser profiles. Posts only 09:00–23:30 Tehran time, ≥45 min apart, with random delays. | `curator/post.py` |

Claude runs through the **Claude Code CLI on your Pro plan** (`claude -p`), so there is no API key
and no extra cost. Pro has usage limits; classification is batched to stay inside them.

## Setup on Windows (phase 1)

1. Install **Python 3.11+** (tick "Add to PATH") and **Git**.
2. Install **Claude Code** and log in once with your Pro account: open PowerShell and run `claude`.
3. Get the code and install:
   ```powershell
   git clone https://github.com/mmnpa/social_science_twitter.git
   cd social_science_twitter
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   playwright install chromium
   ```
4. **Secrets:** copy `.env.example` to `.env` and fill in 2–3 scraper accounts (cookies `auth_token` and
   `ct0` are easiest) and `X_PROXY` if your VPN needs it. `.env` is git-ignored: never commit it or
   paste it anywhere.
5. Register the scraper accounts: `python -m curator setup`
6. Log in to the posting accounts once (a browser window opens; log in, then close it):
   ```powershell
   python -m curator login persian
   python -m curator login english
   ```
7. In `config/config.yaml`, set `posting.accounts.persian` to the Persian account's handle (needed for chains).
   Check the `curated_accounts` handles: they were picked from memory and some may be inactive on X.
8. **Test without posting:**
   ```powershell
   python -m curator run --dry-run
   python -m curator status
   ```
   `status` shows the picks and their Persian posts. Repeat until the picks and translations look right.
9. Schedule it every 4 hours (01, 05, 09, 13, 17, 21):
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\windows\register_task.ps1
   ```
   The computer must be on, logged in, and connected (VPN) at those times.

## Commands

| Command | What it does |
|---|---|
| `python -m curator run` | One full run (`--dry-run` = no clicking Post; `--no-post` = stop after translating) |
| `python -m curator add <tweet link>` | Add a tweet by hand; it gets a ranking boost |
| `python -m curator status` | Recent picks, their translations, errors, last run stats |
| `python -m curator login persian\|english` | Log in to a posting account |
| `python -m curator setup` | Register scraper accounts from `.env` |

Logs: `data/curator.log`. Database: `data/curator.db`.

## Tuning

Everything is in `config/config.yaml`: topics and search queries, curated accounts, `min_likes` (70),
percentile threshold, daily min/max and phase 1 cap, posting window, Claude models. Voice and examples
for translation are in `config/style_guide.md`.

## Later: Ubuntu server

Same steps with `.venv/bin/python`, then copy `scripts/linux/curator.service` and `curator.timer` to
`~/.config/systemd/user/`, and run `systemctl --user enable --now curator.timer`. Log in to the posting
accounts on the server (`python -m curator login ...` needs a desktop or a copied profile folder) and set
`posting.headless: true`.

## Roadmap

1. **Phase 1 (this):** automatic pipeline on your Windows computer.
2. Phase 2: Telegram bot for adding tweets.
3. Phase 3: phone review app with a 4-hour approval window.
4. Phase 4: the same pipeline for Bluesky.
5. Phase 5: daily summary report.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```
