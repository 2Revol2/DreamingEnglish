# dreaming-bot

A Telegram bot that monitors YouTube channels, creates video drafts, and adds approved videos to the DreamingEnglish website (the `"Video"` and `"VideoTranscript"` tables in the production database).

- One process: python-telegram-bot (long polling) plus JobQueue for scheduled syncs.
- Runs on a home PC as a systemd user service: YouTube provides subtitles to the home IP but blocks requests from cloud IPs.
- Two Neon databases: its own `dreaming_bot` database (channels and drafts) and the website's production database (only `SELECT, INSERT` on two tables; the production schema is not changed).

## How it works

1. `/addchannel` saves a channel and its uploads playlist.
2. A sync runs every `SYNC_INTERVAL_HOURS`, on startup if the last sync is overdue, or on `/sync`: the channel's latest 50 videos → exclude videos already known to the bot or present on the website → `videos.list` → filter out live streams and videos shorter than 60 seconds or longer than `MAX_DURATION_SECONDS` (at most 20 videos on a channel's first sync) → English subtitles (manual if available, otherwise automatic, up to 50,000 characters) → draft.
3. A draft arrives as a photo with buttons to set its level, ✅ Approve, ❌ Reject, 📄 download the transcript as a file, and 🔄 retry downloading subtitles. The level is inferred from the title (`super beginner`/`A0`/`pre-A1`, `beginner`/`elementary`/`A1`/`A2`, `intermediate`/`B1`/`B2`, `advanced`/`C1`/`C2`); otherwise, the channel's default level is used.
4. Approve inserts `"Video"` and `"VideoTranscript"` in one production transaction (the ID is cuid2; the URL has the form `https://www.youtube.com/watch?v=<id>`), then marks the draft `APPROVED`. The bot checks whether the video is already in production before inserting it, so approving it again does not create a duplicate.
5. If subtitles are unavailable, reply to the draft message with text or a `.txt` file.

### Subtitles and IP blocking

Each transcript takes about three requests to youtube.com. Frequent requests can cause YouTube to block the IP temporarily (`IpBlocked`, usually for minutes to several hours). To account for this:

- A random 10–20 second pause between subtitle requests (`TRANSCRIPT_PAUSE_MIN_SECONDS` / `TRANSCRIPT_PAUSE_MAX_SECONDS`) is shared by sync, `/add`, and the 🔄 button. Processing 50 new videos takes about 10–15 minutes; drafts arrive as they are ready, and a summary follows at the end. 🔄 and `/add` run in the background and report their results in a message.
- After the first IP block, the sync stops requesting subtitles for the rest of that run. It creates drafts marked ❌ and includes a warning in the summary.
- Each sync first retries up to five drafts marked ❌, starting with those that have gone the longest without a check, and updates their messages before processing new videos.
- During an IP block, the 🔄 button responds with “try again in an hour.”

If blocks keep occurring, set `TRANSCRIPT_PROXY_URL` to use a proxy for subtitles (YouTube usually blocks data center proxies immediately).

The bot responds only in the `ADMIN_CHAT_ID` chat and silently ignores everything else.

### Commands

| Command | Description |
| --- | --- |
| `/channels` | List channels; buttons to enable/disable, cycle the default level, or delete |
| `/addchannel <url \| @handle \| UC id>` | Add a channel |
| `/add <video URL>` | Add one video manually as a regular draft |
| `/pending` | Resend all drafts |
| `/sync` | Sync now (does not start another sync while one is running) |
| `/start`, `/help` | Show help |

## Setup

Run the following commands from the `bot/` directory unless specified otherwise.

### 1. Telegram bot

1. Message [@BotFather](https://t.me/BotFather), run `/newbot`, and put the token in `BOT_TOKEN`.
2. To find your chat ID, message [@userinfobot](https://t.me/userinfobot) and use its `Id` field. Alternatively, message your new bot and open `https://api.telegram.org/bot<TOKEN>/getUpdates`; use `message.chat.id` as `ADMIN_CHAT_ID`.
3. Enable Telegram two-step verification (a cloud password) if possible: anyone with access to your account can publish videos to the website.

### 2. Neon

Create the bot database in the Neon console or with SQL as the project owner:

```sql
CREATE DATABASE dreaming_bot;
```

Set its pooled connection string (host containing `-pooler`) as `BOT_DATABASE_URL`. The bot creates its tables on startup using `migrations/*.sql` and tracks applied migrations in `schema_version`.

Create a role for the website's production database (run as the owner in that database):

```sql
CREATE ROLE bot LOGIN PASSWORD '...';
GRANT USAGE ON SCHEMA public TO bot;
GRANT SELECT, INSERT ON "Video", "VideoTranscript" TO bot;
```

Set the production database's pooled connection string for the `bot` user as `PROD_DATABASE_URL`.

Neon suspends databases after inactivity. The bot keeps a pool without permanent connections, checks connections before use, and retries queries if a connection drops.

### 3. YouTube Data API key

In Google Cloud Console, create a project → *APIs & Services* → enable **YouTube Data API v3** → *Credentials* → *Create credentials → API key*. Under *API restrictions*, restrict the key to YouTube Data API v3 and set it as `YOUTUBE_API_KEY`.

The default quota is 10,000 units per day; syncing one channel costs about two units.

### 4. Run

Install [uv](https://docs.astral.sh/uv/) (`sudo dnf install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`).

```bash
cp .env.example .env   # Fill in the required values
uv sync
uv run python -m dreaming_bot
```

Environment variables:

| Variable | Required | Default |
| --- | --- | --- |
| `BOT_TOKEN` | Yes | |
| `ADMIN_CHAT_ID` | Yes | |
| `YOUTUBE_API_KEY` | Yes | |
| `BOT_DATABASE_URL` | Yes | |
| `PROD_DATABASE_URL` | Yes | |
| `SYNC_INTERVAL_HOURS` | No | `48` |
| `MAX_DURATION_SECONDS` | No | `7200` |
| `TRANSCRIPT_PAUSE_MIN_SECONDS` | No | `10` |
| `TRANSCRIPT_PAUSE_MAX_SECONDS` | No | `20` |
| `TRANSCRIPT_PROXY_URL` | No | — (subtitles only) |

The bot reads `.env` from the `bot/` directory; environment variables already set in the process take precedence.

### 5. systemd user service

```bash
mkdir -p ~/.config/systemd/user
cp deploy/dreaming-bot.service ~/.config/systemd/user/
# Adjust WorkingDirectory and the uv path if needed (command -v uv)
systemctl --user daemon-reload
systemctl --user enable --now dreaming-bot
journalctl --user -u dreaming-bot -f      # Logs
```

To start the bot when the PC boots without logging in, run `sudo loginctl enable-linger $USER`.

## Development

```bash
uv run pytest
uv run ruff check
uv run ruff format
```

Structure:

```text
dreaming_bot/
  __main__.py      Startup: migrations, polling, scheduled sync job
  config.py        Environment variables / .env
  bot_db.py        Bot database and migration runner
  prod_db.py       Production database: existing YouTube IDs, Video + VideoTranscript inserts
  db.py            Connection pool and Neon retries
  youtube.py       YouTube Data API v3 (httpx)
  transcripts.py   Subtitles (youtube-transcript-api 1.x, in a separate thread)
  levels.py        Infer level from title
  durations.py     ISO 8601 → seconds, formatting
  youtube_ids.py   Extract video ID from URL; parse channel URL/@handle/UC ID
  sync.py          Channel sync, /add, approve
  messages.py      Captions and keyboards
  services.py      Shared objects for handlers
  handlers/        candidates.py, channels.py, commands.py
migrations/        Bot database SQL migrations
deploy/            systemd unit
```

Add a migration as `migrations/NNN_name.sql`; it is applied automatically on startup.
