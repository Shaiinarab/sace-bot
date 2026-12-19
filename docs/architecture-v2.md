# Architecture v2 — two bots, one per messenger

Status (2026-12-19): the split is implemented and live as two Cloudflare
Workers (`sace-telegram-bot`, `sace-bale-bot`), each with its own KV, secrets
and one `*/10 * * * *` cron tick (digest runs at 06:00 UTC). Telegram is on a
Cloudflare Worker as a fallback because the tgcloud token is still missing;
move it to Telegram Serverless when that access arrives. Topics come from
sace-hub `internal/site/site.go` + `bootcamps.md` + sace-calendar proposals.
Still blocked: Google OAuth credentials (so Google Calendar sync and the admin
page's sync controls are not built yet), and tgcloud access. The old runtime
(`src/sacebot/` and `worker-bot/`) stays untouched until the new bots pass
their live checks.

## Decisions (2026-12-18)

| Question | Decision |
|---|---|
| Bot count | Two separate bots: one Telegram, one Bale. No shared runtime, no cross-bot call. |
| Telegram host | Telegram Serverless (`tgcloud`) — Telegram hosts handlers, database, tasks, schedules and Mini App. |
| Bale host | Separate Cloudflare Worker (Bale has no own hosting). |
| Plan source | Google Calendar events on the owner's Gmail account. |
| Owner control | Web admin page per bot, plus owner-only quick commands in the DM. |
| Google sync | Two-way: Google Calendar ↔ bot. |

## Lesson behind the split

The old `worker-bot` handled both messengers in one Worker with one KV
namespace. One bug or bad deploy could stop both. One token leak affected
both. Bale and Telegram also differ: Bale has no inline mode and its
`setMyCommands` has no per-user scope, so shared code carried workarounds for
each side.

Two bots remove that coupling. They meet only in Google Calendar, which is
the single shared source of truth for plans.

## Target layout

```
sace-bot/
├─ bots/
│  ├─ telegram/                  # Telegram Serverless project (tgcloud)
│  │  ├─ tgcloud/
│  │  │  ├─ schema.js            # events, subscribers, rsvps, reminders, snoozes, settings
│  │  │  ├─ handlers/            # message.js, callback_query.js
│  │  │  ├─ tasks/               # digest.js, reminders.js, planWatch.js, googleSync.js
│  │  │  ├─ endpoints/           # admin + Mini App calls (initData verified by platform)
│  │  │  └─ lib/                 # format, calendar, google, admin, state
│  │  ├─ web/                    # admin page + Mini App static files
│  │  ├─ tgcloud.jsonc           # schedules (UTC)
│  │  ├─ AGENTS.md               # tgcloud conventions
│  │  └─ package.json
│  └─ bale/                      # Cloudflare Worker (own token, own KV)
│     ├─ src/                    # index.js, admin.js, google.js, format.js, store.js
│     ├─ test/                   # behaviour tests with stubbed fetch/KV
│     ├─ wrangler.toml           # own KV namespace and vars
│     └─ README.md
├─ shared/                       # source of truth for equal behaviour
│  ├─ format.js                  # Persian digits, Jalali date, Tehran time
│  └─ calendar.js                # event normalisation, reminder windows, .ics
├─ scripts/
│  ├─ sync-shared.py             # copies shared/*.js into both bots (never edited there)
│  └─ google-auth.py             # one-time OAuth desktop flow, prints refresh token
├─ docs/
└─ _archive/                     # old runtime moved here after cutover, not deleted
```

Both bots run on JavaScript, so `shared/` is plain modules with no
dependencies. A small copy step keeps the two bots in step without an npm
package. A bot that cannot be deployed does not block the other.

## Telegram bot — Telegram Serverless

- Code lives in `tgcloud/`: `handlers/` react to updates, `tasks/` run in the
  background or on a cron, `schema.js` defines SQLite tables, `endpoints/`
  answer the admin page and Mini App, `lib/` holds shared code.
- Runtime gives us `api` (Bot API), `db` (SQLite), `kv`/`cache`, `fetch`
  (outbound HTTP), `tasks.enqueue`, and `ctx.initData` already verified for
  endpoints. No npm packages, no filesystem, no timers.
- The platform manages the webhook. Adding a handler then means
  `npx tgcloud push` and `npx tgcloud webhook sync`.
- The bot token has the form `app<id>:<secret>` and lives only in `.tgcloud/`
  (git-ignored) or `TGCLOUD_TOKEN` in CI.
- Access: Telegram Serverless is early access. The owner must open the bot in
  @BotFather → Serverless and switch it on. After that `npx tgcloud login`
  links the project.
- Schedules (UTC):
  - `*/30 * * * *` — Google Calendar pull/push.
  - `*/10 * * * *` — due reminders and plan watch.
  - `0 3 * * *` — daily digest at 06:30 Tehran.
- Limits to respect: tasks run at most once (no retry), `delay`/`at` up to 24 h
  ahead, schedules run one at a time, so long sends are split into batched
  tasks that enqueue the next batch.
- Mini App: the front-end is deployed with the bot and served at
  `https://app<app_id>.tgcloud.ai/`; endpoints get verified `ctx.initData`.

## Bale bot — Cloudflare Worker

- A new Worker with its own KV namespace, secrets and cron triggers:
  - `*/30 * * * *` — Google Calendar pull/push.
  - `*/10 * * * *` — reminders and plan watch.
  - `0 3 * * *` — daily digest.
- Webhook on `/webhook?secret=...` (Telegram uses `/webhook` plus
  `X-Telegram-Bot-Api-Secret-Token`), Bearer token on `/admin/api/*`, admin page at
  `/admin`. Same design as the current `worker-bot`, but only the Bale half.
- Bale quirks already known: `setMyCommands` has no scope or language, no
  inline mode, webhook ports 443/88 only, callback data max 64 bytes.
- Shares no KV, token, or cron with the Telegram bot.

## Google Calendar sync (two-way)

One-time setup, per bot:

1. Owner creates a Google Cloud OAuth "Desktop" client once for the project.
2. `scripts/google-auth.py` runs the sign-in locally for the Gmail account
   that holds the plans and prints a refresh token. Nothing is written to the
   repo; the token is entered into each bot's own secret store through its
   admin page.
3. Each bot stores: client id, client secret, refresh token, calendar id.
   Access tokens are requested on demand and cached until expiry.

Sync logic (same in both bots):

- **Pull:** list events on the chosen calendar (`singleEvents=true`, a window
  of past 30 days to next 180 days). Compare by Google event id. New and
  changed events become bot events; removed events become "cancelled".
- **Push:** an event created or edited in the admin page or by owner command
  is written to Google Calendar with `extendedProperties.private.saceBot`
  set to `telegram` or `bale` and a local id, so the next pull ignores the
  echo.
- **Conflict rule:** compare Google `updated` with the bot row's `updated_at`.
  The newer one wins; on a tie Google wins. Each conflict is logged in the
  sync table and shown on the admin page.
- **Shared between bots:** both bots write to the same Google Calendar. Neither
  calls the other. A plan added from Telegram appears in Bale after the next
  pull (up to 30 minutes).
- **No invention:** a proposed slot with no confirmed date stays a proposal,
  uses the existing wording, and is never pushed to Google as a confirmed
  event.
- **Fail closed:** missing tokens, a revoked refresh token or a Google error
  stops only the sync task, shows a red state on the admin page, and never
  deletes local data.

Google Calendar is used, not the Gmail API, because the plans are calendar
events. Gmail remains the account identity.

## Owner control

- **Admin page** (main control, per bot):
  - Telegram: static page on tgcloud + `endpoints/`; the platform verifies
    `initData`, and the endpoint accepts only the owner's user id. First
    setup claims ownership once with a one-time code, then the id is stored
    in `settings`.
  - Bale: Worker page at `/admin`; the existing password stays the same.
    The value lives only in each bot's secret store, never in code, docs,
    tests or chat.
  - Page actions: events (create, edit, cancel), subscribers, RSVP counts,
    broadcast, Google sync status and conflicts, manual "sync now".
- **Owner DM** (quick commands):
  - Only the owner id is accepted. Everyone else gets the normal student
    commands.
  - Owner commands mirror the admin page: add, edit, cancel a plan, run a
    sync, send a broadcast. Each change shows a confirm step before it is
    saved and pushed to Google.

## Data model (per bot)

`settings` (owner id, google config, admin hash, calendar id) ·
`events` (local id, google event id, fields, source, updated_at) ·
`subscribers` · `rsvps` · `reminders` · `snoozes` · `sync_state`
(last pull/push, last error, conflict log) · `runs`.

No table or key is shared between the two bots.

## Migration order

1. Scaffold `bots/telegram/` (tgcloud) and `bots/bale/` (Worker) with
   `shared/` copied in; port formatting and calendar rules from
   `worker-bot/src/format.js` and the Python `clock.py` with tests.
2. Add Google Calendar sync as pure modules with stubbed HTTP tests; then run
   the real OAuth flow with the owner's account.
3. Port commands, menus, RSVP, reminders, subscriptions and admin to each bot
   separately.
4. Build the Telegram admin page and Mini App on tgcloud endpoints; keep the
   Bale Worker admin page.
5. Verify live on Telegram Serverless (`npx tgcloud run`, then push) and on
   the Bale Worker; test a plan created in Telegram appearing in Bale and in
   Google Calendar.
6. Move `src/sacebot/`, `worker-bot/` and the old workflows to `_archive/`
   and update `README.md`. Keep `worker/` (sources) — the Mini App may still
   read `/programs`.

## What is blocked before build

- Telegram Serverless switched on in @BotFather for the Telegram bot, and
  the tgcloud login token (`app<id>:<secret>`).
- A Google Cloud OAuth desktop client (client id + secret) for the Gmail
  account.
- A valid Cloudflare API token and account id for the Bale Worker. The one
  in `.env` currently returns code 9109 ("User was deactivated").
