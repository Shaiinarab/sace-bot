# Testing the live bot with CLI clients

Two CLIs are installed on this box so an agent can message the live bot
(`@zandcebot` on Bale and Telegram) and press its inline buttons without a
phone:

| Messenger | Command | Install | Session |
|---|---|---|---|
| Telegram | `telegram` (better-tg-cli 0.41.2) | `npm i -g better-tg-cli` | OS secret service / `telegram check` |
| Bale | `bale` (aliir74/bale-cli 0.4.0) | `uv tool install --python 3.12 git+https://github.com/aliir74/bale-cli` | `~/.bale/session.bale` (mode 600, override with `BALE_HOME`) |

The user does the interactive logins themselves; never ask for an OTP or
password in chat and never print session files.

## Telegram login + test

```bash
# Local login page (prints a URL as a JSON event; open it and log in)
telegram onboard --no-open --json --timeout 60

telegram check
telegram send @zandcebot /start
telegram read @zandcebot
telegram buttons @zandcebot <messageId>      # list inline buttons
telegram click @zandcebot <messageId> <idx|label>
```

## Bale login + test

```bash
bale auth send-code --phone <number>
bale auth verify --code <code>               # 2FA: set BALE_2FA_PASSWORD first
bale auth status
bale chats list                              # find the bot chat id / target
bale send text --to b:<botId> "/start"
bale messages list --chat <target>
```

## What to check in a live run

- `/start` shows the inline menu (رویدادها، نزدیک‌ترین رویداد، اشتراک، موضوع‌های
  من، مسیرها، تقویم گوشی، راهنما).
- Tapping هر button answers via callback and produces the same reply as its
  slash command (events list, event detail with RSVP + Google Calendar URL +
  back/home row).
- `/subscribe` marks picked topics with ✅ and still subscribes long titles via
  `sub:~<index>` callbacks.

The deployed Worker must include the current `worker-bot/` code first; check
`GET /admin` returns 200 (old deploy returns 404) and `GET /health` reports the
expected adapters.

## MCP fleet: `telegram-user` + `bale-user` (2026-12-17)

Both personal accounts are exposed as MCP servers in
`harnesses/skillset/mcp-fleet`:

- `telegram-user` — port 8862, wrapper `user-mcp/chat-mcp.cjs telegram` around
  `better-tg-cli` (`telegram check/chats/inbox/read/search/buttons/click/send`).
- `bale-user` — port 8863, wrapper `user-mcp/chat-mcp.cjs bale` around
  `bale-cli` (`auth status`, `chats list/search/read`, `messages list`,
  `send text`).
- Categories `social`, `proxy: 'false'`, enabled in `mcp-fleet.yaml`; mounts in
  `docker-compose.yml` bind the host CLIs read-only and the session copies at
  `/home/mcp/state/{telegram,bale}-home`.
- Refresh sessions after re-login:
  `cd harnesses/skillset/mcp-fleet && bash scripts/sync-user-sessions.sh && docker compose restart`.
  `data/` is gitignored; copied files are mode 600 and never printed. The
  script grants the fleet container's `mcp` uid (10001) access with a POSIX ACL,
  because the supervisor drops privileges to that uid — without the ACL the CLI
  fails with `PermissionError: .../session.bale`.
- Live probes: `curl -s http://127.0.0.1:8862/healthz` → `ok`; POST `/mcp`
  `initialize` on 8862/8863 returns `telegram-user` / `bale-user`. Direct
  stdio `tools/list` returns 8 Telegram tools and 6 Bale tools; a `bale_status`
  + `bale_chats` call inside the container returned `Logged in as id=…` and the
  chat list.
- Clients are wired with `bash wire-all-clients.sh` (both names added to the
  curated `CORE` set).

Note: the Telegram user CLI needs outbound access to Telegram. On this host
that needs the local proxy (`pxon` → `127.0.0.1:10808`); when the proxy is off,
the Telegram tools return a connection error while the MCP server stays up.
Bale is reachable directly from this host.
