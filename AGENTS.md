# AGENTS.md — sace-bot

## Scope

This folder is a **standalone bot project**. The file
`کوتاه و ساده (ELI5)(1).md` is the original research document — read it for intent,
never rewrite it. `README.md` is the implementation guide.

## Hard rules

1. **Standard library only.** No pip dependencies. PyPI is blocked on this host and
   the bot must also run in Termux. `requirements.txt` is intentionally empty.
2. **No secrets in files or logs.** Tokens come from `.env` / GitHub Secrets.
   Never print a token, a webhook URL including `secret`, or `initData` values.
3. **Persian-first, RTL, Jalali.** Event data is stored as ISO Gregorian + Tehran
   time; conversion to Persian digits/date happens only in the formatting layer.
4. **Fail closed.** Webhook refuses to start without `WEBHOOK_SECRET`; admin
   commands refuse when `ADMIN_IDS` is empty; Mini App data requires HMAC validation.
5. **One messenger = one adapter file.** Shared Telegram-shaped logic lives in
   `messaging/telegram_like.py`. Do not fork it per messenger.
6. **Never hard-delete.** Move obsolete files to an `_archive/` inside this folder.
7. **Verify before claiming live behaviour.** We have no real bot tokens in this
   workspace; tests use `MockAdapter`. Bale webhook reachability must be tested
   with real tokens before any claim that it works in production.

## Useful commands

```bash
PYTHONPATH=src python3 -m sacebot doctor
PYTHONPATH=src python3 -m unittest discover -s tests -v
DRY_RUN=true PYTHONPATH=src python3 -m sacebot once
PYTHONPATH=src python3 -m sacebot export-web
```

## Layout

`src/sacebot/` runtime · `config/events.json` event store · `web/` Mini App ·
`scripts/` installers for Mint/Termux/cloud · `deploy/` Docker ·
`.github/workflows/notify.yml` no-host cron · `tests/` unittest suite.
