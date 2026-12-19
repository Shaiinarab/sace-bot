# Open-source ideas used in sace-bot

Six open-source Telegram bots with goals close to SACE bot (association events,
reminders, calendar sharing, student deadlines) were reviewed. Licenses were
read from each repository's GitHub API metadata on 2026-12-16.

No third-party code was copied. Only ideas and interaction patterns were
reused, so the license of this repository is not changed. The GPL-3.0 project
is listed for feature inspiration only; no code from it was taken.

| # | Project | License | Goal | Idea taken | Where in this repo |
|---|---------|---------|------|------------|--------------------|
| 1 | [gelin/calendar-bot](https://github.com/gelin/calendar-bot) | GPL-3.0 | Reads public iCal calendars and posts event notifications to a Telegram channel and subscribers | Keep the last good calendar copy when an upstream fetch fails (a stale event list is better than silence); show source health to the operator | `worker-bot/src/index.js` (`eventCache` stale fallback), admin **Overview → Sources** |
| 2 | [EDeev/y.calendarkin](https://github.com/EDeev/y.calendarkin) | MIT | Calendar event notifications: daily digest, several reminders, change notices, recurring events | Daily digest plus multiple reminder leads (24 h and 1 h), deduped in storage, with last-run timestamps visible to the admin | `worker-bot/src/index.js` (`runDigest`, `runReminders`), `worker-bot/src/store.js` (`runs`), admin **Overview** |
| 3 | [AAraKKe/mitup-telegram-bot](https://github.com/AAraKKe/mitup-telegram-bot) | MIT | Event/meetup bot with RSVPs, attendee lists and reminders | Inline **RSVP buttons** (yes / no) on event messages, one vote per user, counts in KV and in the admin events table | `worker-bot/src/index.js` (`rsvpKeyboard`, `rsvp:*` callback), `store.js` (`recordRsvp`, `rsvpCounts`), admin **Events → RSVP** |
| 4 | [Elehiggle/calendar-reminder-telegram-bot](https://github.com/Elehiggle/calendar-reminder-telegram-bot) | MIT | ICS reminder bot with repeat-until-acknowledged behaviour | **Acknowledge** button (`✅ دیدم`) on reminders; cancels queued snoozes for that chat and event | `worker-bot/src/index.js` (`snoozeKeyboard`, `ack:*` callback) |
| 5 | [cukovicmilos/Kosmos](https://github.com/cukovicmilos/Kosmos) | MIT | Reminder bot with quick postpone actions | **Snooze** buttons under reminders: 15 minutes, 1 hour, tomorrow; stored in a KV queue and delivered by the 10-minute cron once | `worker-bot/src/index.js` (`snz:*` callback, `runReminders` snooze loop), `worker-bot/src/features.js`, `store.js` (`snoozes`) |
| 6 | [erfnzdeh/EduSync](https://github.com/erfnzdeh/EduSync) | MIT | Student assignment deadlines synced to Google Calendar | One-tap **Add to Google Calendar** link built from the event's own title/date/time/location/description (nothing hardcoded) | `worker-bot/src/features.js` (`googleCalendarUrl`), `worker-bot/src/index.js` (`detailedEventText`) |

## What was not done with these projects

- **No code copy or vendoring.** The bots use different stacks (aiogram, SQL,
  etc.); this repo is stdlib-only Python plus dependency-free Workers.
- **No binary reverse engineering (REA).** Every project above is public source,
  so the source and README were enough. REA is for shipped artifacts.
- **No hardcoded data.** All project-specific data still loads from GitHub
  (`web/events.json`, `sace-hub` manifest and path docs, `sace-calendar`
  `calendar.json`). Manager edits are stored in Cloudflare KV as overrides,
  not in the source tree.

## Still open (ideas from the same scan)

- Event-change alerts when a feed event is added, moved or removed (from
  `y.calendarkin` / `gelin/calendar-bot`).
- Per-user timezone for reminders (from `mitup` / `reminder_tg_bot`).
- Quiet hours for notifications (from `timoffmax/reminder_tg_bot`).

## Deep scan 2026-12-17 — UX patterns, menus, RSVP and schedule bots

Second pass over mature Telegram/Bale bots and framework guides. No code was
copied; licenses were not audited for every repo below, so treat this as an
idea list and check a repo's LICENSE before reusing code.

| Project / guide | What it does well | What we took or could take |
|---|---|---|
| GramIO "UX patterns" guide (gramio.dev/guides/ux-patterns) | Button-first `/start` (at most ~4 rows above the fold), edit the existing message on navigation instead of sending a new one, keep one persistent "back home" row | Applied: callback navigation (`menu:*`, `cal:*`, `ev:`, `sub:`, `unsub:`) now calls `editMessageText` and falls back to `sendMessage` only when the edit is refused; the main menu keeps a home row |
| grammY `@grammyjs/menu` + `EdJoPaTo/grammy-inline-menu` | Menu state, pagination and persistent inline menus without hand-rolling callback ids | Not adopted (no build step in the Worker); the pattern of short, stable callback data is already in use |
| `mevellea/telegram_menu` (Python) | Copy-to-clipboard buttons for links/commands, tree-shaped menus | Applied: `/ics` adds a `copy_text` button (Bale CopyTextButton and Telegram are both 1–256 chars) next to the URL button |
| `ehsan0921/Telegram-event-management` (XEvents) | RSVP vocabulary: Accept / Reject / Maybe / Respond later; tickets and QR check-in | Taken: success/danger button colours on yes/no; "Maybe / later" and QR check-in stay open ideas |
| `MaciejZiel/plan-bot` | Student timetable bot with ICS export, change alerts, `/today` `/tomorrow` `/week`, free-text question matcher | ICS sharing is already covered; change alerts and short `/today`-style views remain open |
| `theycallmedern/ZJU-Schedule-Bot` | Runs on Cloudflare Workers + D1, per-user reminder lead choices, mute, morning digest, favourites | Confirms the Workers + KV choice; reminder-lead preference and mute are good next KV fields |
| `LiteObject/calendar-reminder-bot` | Done / Snooze / Ignore inline actions and digest summary | Snooze/ack per reminder is a candidate for a later iteration |
| `JJWren/CalCrony` | Waitlist and capacity limits, RSVP close time | Out of scope for an announcement bot, noted for future event registration |

### Platform/API updates applied in this pass

- **Edit in place** (`editMessageText`, with `message is not modified` treated
  as success) for all menu callbacks; a refused edit falls back to a fresh
  message. News/reminders still arrive as new messages.
- **Button `style`** (`primary` / `success` / `danger`) on key actions —
  supported by Telegram Bot API 10.3+ and Bale. Used on the main menu,
  RSVP yes/no and the calendar button.
- **`copy_text` buttons** on `/ics` for the feed URL.
- **Deep links** `/start <payload>`: `events`, `next`, `subscribe`,
  `unsubscribe`, `mytracks`, `programs`, `ics`, `calendar`, `help`, `status`,
  and `ev_<event-id>` open the matching screen directly.
- **Bale bot setup**: `setMyCommands` (commands only — Bale has no scope or
  `language_code`) and `setMySettings` (`can_join_groups`,
  `has_topics_enabled`, `allows_users_to_create_topics`). Both non-fatal in
  `scripts/setup-webhooks.py` and `sacebot setup-bot`.
- **Telegram 10.5**: `setMySettings` (`supports_inline_queries`,
  `can_join_groups`) registered alongside the existing command menu.
- **Webhook secret** compare is now timing-safe (`SHA-256` + constant-time
  loop) for both adapters.
- `wrangler.toml` compatibility date bumped to `2026-12-01`.
