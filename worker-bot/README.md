# sace-bot worker — Bale + Telegram, serverless on Cloudflare

The Python bot in `src/sacebot/` is still the source of truth for events and
formatting. This Worker is the always-on runtime: it receives updates from both
messengers and runs the digest and reminders on Cloudflare cron, with KV holding
the same three documents the Python bot keeps under `state/`.

No runtime dependencies: Cloudflare supplies `fetch`, `caches`/KV and cron.

## What it does

| Surface | Route / trigger | Result |
|---|---|---|
| Webhook | `POST /webhook/bale`, `POST /webhook/telegram` | Telegram-shaped update → command/callback/inline → reply through the same messenger |
| Cron | `0 6 * * *` (09:30 Tehran) | Daily digest to each configured announce channel |
| Cron | `*/10 * * * *` | Due reminders, deduped in KV, sent to the channel **and** matching subscribers |
| Cron | `*/10 * * * *` | "Planned this month" notices from `calendar.json` proposals — targeted to matching roadmap/topic followers, deduped, never a megaphone |
| Public | `GET /calendar.ics` | The published `.ics` feed, so a phone subscription keeps working |
| Public | `GET /`, `GET /health` | Service card; never contains a token |
| Admin UI | `GET /admin` | Self-contained manager page (asks for the admin token; embeds no data or secret) |
| Admin API | `GET/POST/DELETE /admin/api/*` | Events, subscribers, overview, broadcast — requires `Authorization: Bearer $ADMIN_TOKEN` |

Commands mirror `dispatcher.py`: `/start /help /events /next /calendar /ics
/status /programs /subscribe /unsubscribe /mytracks /stop /ping /broadcast`.
`/status` now reports **Worker** state (adapters, events, subscribers, last
digest/reminder), not GitHub Actions — the automation moved here.

Event messages add three ideas taken from open-source event bots (full source
list with licenses: [`docs/open-source-ideas.md`](../docs/open-source-ideas.md)):

- **RSVP** — `✅ شرکت می‌کنم` / `❌ نمی‌توانم` on `/next`, event details and inline
  results. One vote per user; counts are stored in KV and shown in the admin.
  Idea from `AAraKKe/mitup-telegram-bot` (MIT).
- **Snooze / acknowledge** — reminders carry `⏰ ۱۵ دقیقه بعد`, `⏰ ۱ ساعت بعد`,
  `⏰ فردا` and `✅ دیدم`. Snoozes go into a KV queue and are delivered once by
  the 10-minute cron; acknowledge cancels queued snoozes for that chat and
  event. Ideas from `cukovicmilos/Kosmos` (MIT) and
  `Elehiggle/calendar-reminder-telegram-bot` (MIT).
- **Add to Google Calendar** — detailed event text includes a one-tap link built
  only from that event's data. Idea from `erfnzdeh/EduSync` (MIT).

The hub manifest is read from raw `main` (its Pages copy 404s), and each
roadmap title is read from the H1 of its `path-<slug>.md` document on GitHub
(cached in the isolate). Every roadmap link — in `/programs` and in the sources
worker — points to the rendered GitHub Pages page:
`https://shaiinarab.github.io/sace-hub/docs/02-workshops/path-<slug>/`.
No roadmap or topic names are hardcoded in the worker.

`/subscribe` offers **every event topic and all 14 roadmaps** (two per row),
plus the wildcard. A student can therefore follow e.g. `Quantum` before any
event banner exists: the 10-minute tick reads the association calendar's
`events[].proposed_slots`, and when a slot falls in the current month it sends
a targeted notice to matching followers. The wording always says the date is a
proposal, never a confirmed booking; a signature is kept in KV so the same plan
is not announced twice. There is no channel broadcast for a proposal.

### Button menu (inline keyboards)

`/start` and `/help` open a menu of inline buttons — no slash command needed.
`menu:events`, `menu:next`, `menu:subscribe`, `menu:mytracks`, `menu:programs`,
`menu:ics`, `menu:calendar`, `menu:help` and `menu:home` route to the same
handlers as their slash commands. Legacy `cal:events` / `cal:help` buttons still
work. Event details carry RSVP, a Google Calendar URL button and a back/home row.
`/subscribe` marks already-chosen topics with ✅ and stays open after each pick.
Typed button labels (for example `📅 رویدادهای پیش رو`) also work as plain text.
Bot APIs cap `callback_data` at 64 bytes, so long Persian roadmap titles fall
back to `sub:~<index>` / `unsub:~<index>` and resolve against the current list.

## Admin web UI

Open `https://<your-worker-host>/admin` in a browser. Sign in with the Worker
secret `ADMIN_TOKEN`; it is kept in `sessionStorage` and sent only as an
`Authorization: Bearer` header on API calls.

- **Fail-closed:** if `ADMIN_TOKEN` is unset, `/admin/api/*` returns `503`. A
  missing or wrong token returns `401`. Comparison is done on SHA-256 digests
  with a fixed-time loop, so token length is not leaked.
- **Overview:** counts (feed events, local events, deleted feed events,
  subscribers, RSVP votes, pending snoozes, roadmaps), last digest/reminder
  runs, configured adapters and source URLs from GitHub. It never returns a
  token or secret.
- **Events:** lists the GitHub feed merged with KV events. Create/edit events
  in KV; delete a feed event to add a tombstone (GitHub is never edited).
  Manager events take part in `/events`, digest, reminders and plan watch like
  feed events. Each row shows RSVP counts.
- **Subscribers:** list and remove subscribers.
- **Broadcast:** send a text message to announce channels and/or all
  subscribers (deduped by adapter + chat id). Capped at 4000 characters.
- The page has a strict Content-Security-Policy and escapes every field; it
  loads no external script, font or image.

## Fail-closed rules

- No `WEBHOOK_SECRET` → every webhook returns `503`, not an open endpoint.
- A wrong secret (header, `?secret=`, or Telegram's `secret-token` header) → `401`.
- No `ADMIN_TOKEN` → every admin API route returns `503`; bad token → `401`.
- `/broadcast` checks `ADMIN_IDS`; a user id outside that set is refused.
- Bot API calls are always `POST` with an `AbortSignal` timeout — a hung Bale
  call cannot starve Telegram (the Python bot had this bug and paid for it).
- No token, webhook URL or secret appears in a response or a log line.
- A proposed event is never promoted into a confirmed date here.

## State on KV

Binding `SACE_BOT_KV` (namespace `sace-bot-state`) holds:

| Key | Python equivalent |
|---|---|
| `bot:subscribers` | `state/subscribers.json` |
| `bot:reminders` | `state/reminders.json` (`sent` list, capped at 2000) |
| `bot:runs` | last digest/reminder timestamps, shown by `/status` |
| `bot:proposals` | signatures of plan notices already sent (targeted, deduped) |
| `bot:rsvps` | RSVP yes/no votes per event, one per `adapter:userId` |
| `bot:snoozes` | per-chat snooze queue processed by the reminder cron |
| `bot:admin-events` | manager-created events, feed overrides, deleted feed ids |

KV is eventually consistent, so two overlapping crons can read the same
version. The lock is written **before** the send; a rare duplicate reminder is
preferable to a lost one. The Python `update_json` file lock has the same intent
on a single host.

## Deploy

From the repo root, with the Cloudflare token in `.env` (never in code):

```bash
python3 scripts/deploy-cloudflare.py --dry-run   # check config only
python3 scripts/deploy-cloudflare.py             # deploy both workers + set secrets
python3 scripts/setup-webhooks.py                # register Bale + Telegram webhooks
```

The script reads `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` from `.env`
(or the process environment), deploys `worker/` and `worker-bot/`, then sets the
bot secrets from the same file — including `ADMIN_TOKEN` (add a long random
value to `.env`, or set it once with
`npx wrangler secret put ADMIN_TOKEN --config worker-bot/wrangler.toml`).
CI does the equivalent with repository secrets in
`.github/workflows/deploy-worker.yml`; add `ADMIN_TOKEN` there too.

`wrangler.toml` holds only non-secret vars and the KV namespace id. Tokens,
webhook secret, admin ids and chat ids are Worker secrets.

## Local check

```bash
cd worker-bot
npm test                    # 21 behaviour tests, no network and no credentials
```

The tests stub `fetch` and KV and assert the things a syntax check cannot:
Persian/Jalali formatting matches the Python clock layer, a webhook without a
secret is closed, a `/help` update goes to the right adapter, one cron digest
reaches both messengers once, a repeated reminder tick does not double-send,
a subscribed student receives a targeted reminder while an unrelated one does
not, roadmap links are Pages URLs, `/subscribe` lists all 14 roadmaps, a
planned-this-month notice goes once to a matching follower with proposal wording,
RSVP votes are deduped and changeable, snoozes queue/fire once and acknowledge
cancels them, the Google Calendar link is built from event data, the admin page
is public but the API fails closed without `ADMIN_TOKEN`, admin event CRUD
merges with the GitHub feed, admin broadcast reaches channels and subscribers,
the overview leaks no secret, and the inline button menu (including long-title callbacks) works end to end.

**Live delivery is not proven by these tests.** As in the Python suite, nothing
here can confirm that a real Bale/Telegram user actually received a message;
that needs a real `/start` from a chat and `wrangler tail` on a cron run.
