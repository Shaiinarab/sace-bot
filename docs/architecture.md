# Architecture

## Layers

```
cli.py ──► config.py (env/.env) ──► build_adapters()
                 │                     │
                 │                     ├─ bale.py     (Bale Bot API)
                 │                     ├─ telegram.py (Telegram Bot API)
                 │                     ├─ eitaa.py    (one-way channel only)
                 │                     └─ mock.py     (offline / tests)
                 ▼
          events.py  (JSON event store, Jalali + Tehran)
                 ▼
          dispatcher.py (commands, callbacks, Mini App data, reminders)
                 ▲
        poller.py  |  webhook.py (stdlib http.server)
                 ▼
          state.py (offsets.json, reminders.json — atomic + locked)
```

`telegram_like.py` holds the shared `getUpdates / sendMessage / answerCallbackQuery /
setWebhook` code. Bale and Telegram are thin subclasses whose only difference is
the API base URL. That is the "adapter layer": adding a messenger is one module.

## Data flow

1. **Interactive (Mint/Termux/local cloud)**: `poller` calls `getUpdates` with a
   persisted `offset`, normalises each update into `IncomingMessage`, and the
   `Dispatcher` replies through the same adapter.
2. **Scheduled**: `sacebot once` (cron / GitHub Actions) sends a digest to the
   configured announce chats and fires due reminders. A locked ledger in
   `state/reminders.json` prevents duplicate sends when cron and the poller race.
3. **Webhook (cloud)**: `webhook.py` accepts POSTs at `/webhook/<adapter>` after a
   constant-time secret check, dispatches, and serves the Mini App at `/`.

## Time & calendar

- All event times are parsed in `Asia/Tehran` (`clock.TEHRAN`), with a fixed
  +03:30 fallback if `zoneinfo` has no database.
- Dates are stored in ISO Gregorian form; `clock.gregorian_to_jalali()` converts
  for display and reminders. Persian digits are applied in the formatting layer,
  never in the stored data.

## Security boundaries

| Boundary | Mechanism |
|---|---|
| Tokens | `.env` / GitHub Secrets only; never in source or logs |
| Webhook | `WEBHOOK_SECRET`, fail-closed, constant-time compare |
| Mini App input | `initData` HMAC-SHA256 with key `HMAC(token, "WebAppData")` |
| Admin commands | `ADMIN_IDS` user-id allowlist |
| Shared state | `fcntl` lock + atomic `os.replace` |

## Deployment stages

- **Mint** — foreground script or `systemd --user` unit (`scripts/setup-mint.sh`).
- **Termux** — `pkg install python tmux`, wake lock, tmux session
  (`scripts/setup-termux.sh`). No pip; no compiled wheels.
- **Cloud** — `python:3.13-slim` image, compose with `state/` volume; either
  poller or webhook. Bale webhook ports: 443 / 88 only.

## No-host alternative

`.github/workflows/notify.yml` runs `sacebot once` on a daily cron. Events live in
`config/events.json` and tokens in GitHub Secrets. No server is required for
one-way announcements; interactive commands need the webhook/mini-app stage.
