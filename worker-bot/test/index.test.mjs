/**
 * Behaviour tests for the Cloudflare bot worker — no network, no dependency.
 * Platform primitives (fetch, KV) are stubbed with plain objects, the same way
 * the Python suite stubs adapters: what matters here is what we send.
 */
import test from "node:test";
import assert from "node:assert/strict";

import {
  faNumber, gregorianToJalali, formatJalali, formatClock,
  loadEvents, upcoming, dueReminders, parseLocal, topicOf,
} from "../src/format.js";
import { Store } from "../src/store.js";
import { googleCalendarUrl } from "../src/features.js";
import worker, {
  configOf, eventsFor, handleUpdate, roadmapList, runDigest, runPlanWatch, runReminders,
} from "../src/index.js";

const EVENTS = {
  events: [{
    id: "git-workshop",
    title: "کارگاه گیت و گیت هاب",
    date: "2026-12-20",
    time: "18:00",
    kind: "کارگاه",
    track: "مهندسی نرمافزار",
    status: "confirmed",
    location: "سالن سمینار",
    description: "آشنایی عملی با گیت.",
  }],
};

function fakeKv() {
  const map = new Map();
  return {
    map,
    get: async (key) => map.get(key) ?? null,
    put: async (key, value) => { map.set(key, value); },
  };
}

function installFetch(calls, events = EVENTS) {
  globalThis.fetch = async (input, init = {}) => {
    const url = String(typeof input === "string" ? input : input.url);
    if (url.includes("events.json")) {
      return new Response(JSON.stringify(events), { status: 200 });
    }
    if (url.includes("tapi.bale.ai") || url.includes("api.telegram.org")) {
      calls.push({ url, body: JSON.parse(init.body || "{}") });
      return new Response(JSON.stringify({ ok: true, result: { message_id: 1 } }), { status: 200 });
    }
    if (url.endsWith(".ics")) {
      return new Response("BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", { status: 200 });
    }
    if (url.includes("manifest")) {
      return new Response(JSON.stringify({
        files: [
          "02-workshops/path-ai.md", "02-workshops/path-ctf.md",
          "02-workshops/path-quantum.md",
        ],
      }), { status: 200 });
    }
    if (url.includes("calendar.json")) {
      return new Response(JSON.stringify({
        events: [{
          id: "quantum-plan",
          title: "Quantum roadmap workshop",
          kind: "کارگاه",
          proposed_slots: [{
            gregorian: "2026-12-18", jalali: "۲۸ آذر ۱۴۰۵",
            start_local: "18:00", note: "پیشنهادی — سالن نامشخص",
          }],
        }],
      }), { status: 200 });
    }
    return new Response("{}", { status: 200 });
  };
}

function envFor(overrides = {}) {
  return {
    BALE_TOKEN: "bale-test-token",
    TELEGRAM_TOKEN: "telegram-test-token",
    ANNOUNCE_CHAT_ID: "@sace_channel",
    WEBHOOK_SECRET: "test-secret",
    ADMIN_IDS: "42",
    EVENTS_URL: "https://example.test/events.json",
    CALENDAR_ICS_URL: "https://example.test/calendar.ics",
    HUB_SOURCE: "https://example.test/manifest.json",
    SACE_BOT_KV: fakeKv(),
    ...overrides,
  };
}

test("Persian formatting matches the Python clock layer", () => {
  assert.equal(faNumber(1405), "۱۴۰۵");
  assert.deepEqual(gregorianToJalali(2026, 12, 20), [1405, 9, 29]);
  const start = parseLocal("2026-12-20", "18:00");
  assert.equal(formatJalali(start), "۲۹ آذر ۱۴۰۵");
  assert.equal(formatJalali(start, { withWeekday: true }), "یکشنبه ۲۹ آذر ۱۴۰۵");
  assert.equal(formatClock(start), "۱۸:۰۰");
});

test("event selection and reminder dedupe keys are stable", () => {
  const events = loadEvents(EVENTS);
  assert.equal(events.length, 1);
  const start = events[0].start;
  assert.equal(upcoming(events, { now: start - 86400000, days: 7 }).length, 1);
  assert.equal(upcoming(events, { now: start + 86400000, days: 7 }).length, 0);
  const due = dueReminders(events, { now: start - 1440 * 60 * 1000 + 60000 });
  assert.equal(due.length, 1);
  assert.equal(due[0].lead, 1440);
});

test("webhook is closed without a secret and rejects a wrong secret", async () => {
  const calls = [];
  installFetch(calls);
  const open = await worker.fetch(new Request("https://x/webhook/bale", {
    method: "POST", headers: { "content-type": "application/json" }, body: "{}",
  }), envFor({ WEBHOOK_SECRET: "" }), null);
  assert.equal(open.status, 503);

  const bad = await worker.fetch(new Request("https://x/webhook/bale", {
    method: "POST",
    headers: { "content-type": "application/json", "x-bot-secret": "wrong" },
    body: "{}",
  }), envFor(), null);
  assert.equal(bad.status, 401);
});

test("a real update sends a command reply through the right adapter", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const result = await handleUpdate({
    update_id: 1,
    message: { text: "/help", chat: { id: 777 }, from: { id: 42 } },
  }, "bale", env, new Store(env.SACE_BOT_KV));
  assert.deepEqual(result, { ok: true });
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /tapi\.bale\.ai/);
  assert.equal(calls[0].body.chat_id, "777");
  assert.match(calls[0].body.text, /دستورها:/);
});

test("cron digest reaches Bale and Telegram exactly once each", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const now = parseLocal("2026-12-20", "18:00") - 86400000;
  const result = await runDigest(env, new Store(env.SACE_BOT_KV), now);
  assert.equal(result.events, 1);
  assert.equal(result.sent, 2);
  assert.deepEqual(calls.map((c) => c.body.chat_id), ["@sace_channel", "@sace_channel"]);
  assert.ok(calls.some((c) => c.url.includes("tapi.bale.ai")));
  assert.ok(calls.some((c) => c.url.includes("api.telegram.org")));
  assert.match(calls[0].body.text, /تقویم انجمن/);
  assert.match(calls[0].body.text, /۲۹ آذر ۱۴۰۵/);
});

test("reminders fire once even when the cron repeats in the same window", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  const now = parseLocal("2026-12-20", "18:00") - 1440 * 60 * 1000 + 60000;
  const first = await runReminders(env, store, now);
  const second = await runReminders(env, store, now + 60000);
  assert.equal(first.fresh, 1);
  assert.equal(second.fresh, 0);
  assert.equal(first.sent, 2); // announce channel + targeted subscribers (none yet)
  assert.equal(second.sent, 0);
  assert.ok(calls[0].body.text.startsWith("⏰ یادآوری (فردا)"));
});

test("subscribers receive targeted reminders, not only the channel", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  await store.saveSubscribers({
    "bale:555": {
      adapter: "bale", chat_id: "555", tracks: [topicOf(loadEvents(EVENTS)[0])],
      events: [], name: "", joined: "",
    },
    "bale:999": {
      adapter: "bale", chat_id: "999", tracks: ["چیز دیگر"],
      events: [], name: "", joined: "",
    },
  });
  const now = parseLocal("2026-12-20", "18:00") - 1440 * 60 * 1000 + 60000;
  await runReminders(env, store, now);
  const chats = calls.map((c) => c.body.chat_id);
  assert.ok(chats.includes("555"), "subscribed student gets the reminder");
  assert.ok(!chats.includes("999"), "unrelated student is not woken");
});

test("calendar feed is public and the service card hides secrets", async () => {
  installFetch([]);
  const env = envFor();
  const ics = await worker.fetch(new Request("https://x/calendar.ics"), env, null);
  assert.equal(ics.status, 200);
  assert.match(ics.headers.get("content-type"), /text\/calendar/);
  const root = await worker.fetch(new Request("https://x/"), env, null);
  const body = await root.json();
  assert.equal(body.webhook, "configured");
  assert.deepEqual(body.adapters, ["bale", "telegram"]);
  assert.ok(!JSON.stringify(body).includes("test-token"));
  assert.deepEqual(configOf(env).adminIds.has(42), true);
});

test("roadmap links go to GitHub Pages, never to raw markdown", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor({
    HUB_SOURCE: "https://example.test/manifest-pages.json",
    HUB_PAGES_URL: "https://shaiinarab.github.io/sace-hub/",
  });
  const list = roadmapList({ files: ["02-workshops/path-ai.md"] }, configOf(env));
  assert.equal(list[0].url, "https://shaiinarab.github.io/sace-hub/docs/02-workshops/path-ai/");
  await handleUpdate({
    update_id: 9, message: { text: "/programs", chat: { id: 777 }, from: { id: 42 } },
  }, "bale", env, new Store(env.SACE_BOT_KV));
  assert.ok(!calls[0].body.text.includes("raw.githubusercontent"));
  assert.ok(calls[0].body.text.includes("shaiinarab.github.io/sace-hub/docs/02-workshops/path-ai/"));
});

test("/subscribe offers every roadmap alongside event topics", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor({ HUB_SOURCE: "https://example.test/manifest-subscribe.json" });
  await handleUpdate({
    update_id: 10, message: { text: "/subscribe", chat: { id: 777 }, from: { id: 42 } },
  }, "telegram", env, new Store(env.SACE_BOT_KV));
  const buttons = calls[0].body.reply_markup.inline_keyboard.flat().map((b) => b.callback_data);
  assert.ok(buttons.includes("sub:Quantum"), "a roadmap can be subscribed to");
  assert.ok(buttons.includes("sub:Ctf"));
  assert.ok(buttons.includes("sub:*"), "wildcard still exists");
  assert.ok(buttons.includes(`sub:${topicOf(loadEvents(EVENTS)[0])}`), "event topics remain");
});

test("a plan made this month notifies matching roadmap followers once", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor({
    HUB_SOURCE: "https://example.test/manifest-planwatch.json",
    CALENDAR_SOURCE: "https://example.test/calendar.json",
  });
  const store = new Store(env.SACE_BOT_KV);
  await store.saveSubscribers({
    "bale:321": {
      adapter: "bale", chat_id: "321", tracks: ["Quantum"],
      events: [], name: "", joined: "",
    },
  });
  const now = Date.parse("2026-12-15T12:00:00Z");
  const first = await runPlanWatch(env, store, now);
  const second = await runPlanWatch(env, store, now + 60000);
  assert.equal(first.matched, 1);
  assert.equal(first.sent, 1);
  assert.equal(second.matched, 0, "the same proposal is not announced twice");
  assert.equal(calls[0].body.chat_id, "321");
  assert.match(calls[0].body.text, /پیشنهاد است، نه تاریخ قطعی/);
});

test("roadmap titles are read from the GitHub markdown document", async () => {
  const calls = [];
  globalThis.fetch = async (input, init = {}) => {
    const url = String(typeof input === "string" ? input : input.url);
    if (url.includes("events.json")) {
      return new Response(JSON.stringify(EVENTS), { status: 200 });
    }
    if (url.includes("manifest")) {
      return new Response(JSON.stringify({
        files: ["02-workshops/path-ai.md"],
      }), { status: 200 });
    }
    if (url.endsWith("02-workshops/path-ai.md")) {
      return new Response("# AI و یادگیری ماشین\n\nbody\n", { status: 200 });
    }
    if (url.includes("tapi.bale.ai") || url.includes("api.telegram.org")) {
      calls.push({ url, body: JSON.parse(init.body || "{}") });
      return new Response(JSON.stringify({ ok: true, result: { message_id: 1 } }), { status: 200 });
    }
    return new Response("{}", { status: 200 });
  };
  const env = envFor({ HUB_SOURCE: "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main/manifest.json" });
  await handleUpdate({
    update_id: 11, message: { text: "/programs", chat: { id: 777 }, from: { id: 42 } },
  }, "bale", env, new Store(env.SACE_BOT_KV));
  assert.equal(calls.length, 1);
  assert.match(calls[0].body.text, /AI و یادگیری ماشین/);
});

test("detailed event view links to Google Calendar from event data", () => {
  const event = loadEvents(EVENTS)[0];
  const url = googleCalendarUrl(event);
  assert.match(url, /^https:\/\/calendar\.google\.com\/calendar\/render\?/);
  const params = new URL(url).searchParams;
  assert.equal(params.get("dates"), "20261220T143000Z/20261220T153000Z", "18:00 Tehran is 14:30 UTC");
  assert.equal(params.get("text"), "کارگاه گیت و گیت هاب");
});

test("RSVP buttons record one vote per user and report counts", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  const callback = (data) => ({
    callback_query: {
      id: "cb-rsvp", data, from: { id: 42 },
      message: { chat: { id: 777 }, message_id: 5 },
    },
  });
  await handleUpdate(callback("rsvp:yes:git-workshop"), "bale", env, store);
  assert.deepEqual((await store.rsvpCounts())["git-workshop"], { yes: 1, no: 0 });
  // Same user taps again: still one vote, not two.
  await handleUpdate(callback("rsvp:yes:git-workshop"), "bale", env, store);
  assert.deepEqual((await store.rsvpCounts())["git-workshop"], { yes: 1, no: 0 });
  // Changing the answer moves the vote.
  await handleUpdate(callback("rsvp:no:git-workshop"), "bale", env, store);
  assert.deepEqual((await store.rsvpCounts())["git-workshop"], { yes: 0, no: 1 });
  assert.ok(calls.some((c) => /نظرخواهی حضور/.test(c.body.text || "")));
});

test("snooze buttons queue a reminder, acknowledge cancels it, cron fires it once", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  const callback = (data) => ({
    callback_query: {
      id: "cb-snz", data, from: { id: 42 },
      message: { chat: { id: 555 }, message_id: 7 },
    },
  });
  await handleUpdate(callback("snz:15:git-workshop"), "bale", env, store);
  const queued = await store.snoozes();
  assert.equal(queued.length, 1);
  assert.equal(queued[0].chat_id, "555");
  assert.equal(queued[0].eventId, "git-workshop");
  assert.ok(calls.some((c) => /یادآوری برای/.test(c.body.text || "")));

  // Acknowledge cancels queued snoozes for this chat and event.
  await handleUpdate(callback("ack:git-workshop"), "bale", env, store);
  assert.equal((await store.snoozes()).length, 0);

  // Queue one again with a due time that has no regular reminder in its window.
  const dueAt = parseLocal("2026-12-20", "17:30");
  await store.addSnooze({ ...queued[0], dueAt });
  calls.length = 0;
  const first = await runReminders(env, store, dueAt);
  assert.equal(first.fresh, 0);
  assert.equal(first.snoozed, 1);
  assert.equal(first.snoozeSent, 1);
  assert.equal(calls[0].body.chat_id, "555");
  assert.match(calls[0].body.text, /زمان انتخابی شما/);
  assert.ok(calls[0].body.reply_markup.inline_keyboard.flat()
    .some((button) => button.callback_data.startsWith("snz:15:")));
  const second = await runReminders(env, store, dueAt + 60000);
  assert.equal(second.snoozeSent, 0);
  assert.equal((await store.snoozes()).length, 0);
});

test("admin page is public, API fails closed, and no secret is exposed", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor({ ADMIN_TOKEN: "admin-secret" });
  const missing = await worker.fetch(new Request("https://x/admin/api/overview"),
    envFor({ ADMIN_TOKEN: "" }), null);
  assert.equal(missing.status, 503);
  const wrong = await worker.fetch(new Request("https://x/admin/api/overview", {
    headers: { authorization: "Bearer nope" },
  }), env, null);
  assert.equal(wrong.status, 401);

  const page = await worker.fetch(new Request("https://x/admin"), env, null);
  const html = await page.text();
  assert.equal(page.status, 200);
  assert.match(html, /SACE Bot Admin/);
  assert.ok(!html.includes("admin-secret"));
  assert.match(page.headers.get("content-security-policy"), /default-src 'self'/);

  const ok = await worker.fetch(new Request("https://x/admin/api/overview", {
    headers: { authorization: "Bearer admin-secret" },
  }), env, null);
  assert.equal(ok.status, 200);
  const body = await ok.json();
  assert.equal(body.ok, true);
  assert.deepEqual(body.flags.adapters, ["bale", "telegram"]);
  assert.equal(body.flags.webhookConfigured, true);
  const dump = JSON.stringify(body);
  for (const secret of ["admin-secret", "bale-test-token", "telegram-test-token", "test-secret"]) {
    assert.ok(!dump.includes(secret), `overview must not leak ${secret}`);
  }
});

test("admin CRUD stores local events in KV and merges them with the GitHub feed", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor({
    ADMIN_TOKEN: "admin-secret",
    EVENTS_URL: "https://example.test/admin-events.json",
  });
  const store = new Store(env.SACE_BOT_KV);
  const headers = {
    authorization: "Bearer admin-secret",
    "content-type": "application/json",
  };
  const now = parseLocal("2026-12-20", "12:00");

  const bad = await worker.fetch(new Request("https://x/admin/api/events", {
    method: "POST", headers, body: JSON.stringify({ title: "x", date: "20-12-2026" }),
  }), env, null);
  assert.equal(bad.status, 400);

  const created = await worker.fetch(new Request("https://x/admin/api/events", {
    method: "POST", headers,
    body: JSON.stringify({
      id: "local-talk", title: "گفتگوی آزاد", date: "2026-12-22",
      time: "17:00", kind: "جلسه",
    }),
  }), env, null);
  assert.equal(created.status, 201);
  let merged = await eventsFor(env, store, now);
  assert.ok(merged.some((e) => e.id === "local-talk" && e.title === "گفتگوی آزاد"));

  const edited = await worker.fetch(new Request("https://x/admin/api/events", {
    method: "POST", headers,
    body: JSON.stringify({
      id: "local-talk", title: "گفتگوی آزاد ۲", date: "2026-12-22", time: "17:00",
    }),
  }), env, null);
  assert.equal(edited.status, 200);
  merged = await eventsFor(env, store, now);
  assert.equal(merged.filter((e) => e.id === "local-talk").length, 1);
  assert.equal(merged.find((e) => e.id === "local-talk").title, "گفتگوی آزاد ۲");

  // Deleting a feed event adds a tombstone; GitHub is never edited.
  const delFeed = await worker.fetch(new Request("https://x/admin/api/events/git-workshop", {
    method: "DELETE", headers,
  }), env, null);
  assert.equal(delFeed.status, 200);
  merged = await eventsFor(env, store, now);
  assert.ok(!merged.some((e) => e.id === "git-workshop"));

  const list = await worker.fetch(new Request("https://x/admin/api/events", { headers }), env, null);
  const data = await list.json();
  assert.equal(data.events.find((e) => e.id === "local-talk").source, "local");
  assert.ok(data.deleted.includes("git-workshop"));

  const delLocal = await worker.fetch(new Request("https://x/admin/api/events/local-talk", {
    method: "DELETE", headers,
  }), env, null);
  assert.equal((await delLocal.json()).removed, "local");
  merged = await eventsFor(env, store, now);
  assert.ok(!merged.some((e) => e.id === "local-talk"));
});

test("admin broadcast reaches announce channels and subscribers once", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor({ ADMIN_TOKEN: "admin-secret" });
  const store = new Store(env.SACE_BOT_KV);
  await store.saveSubscribers({
    "bale:555": { adapter: "bale", chat_id: "555", tracks: ["*"], events: [], name: "", joined: "" },
    "telegram:777": { adapter: "telegram", chat_id: "777", tracks: ["AI"], events: [], name: "", joined: "" },
  });
  const headers = {
    authorization: "Bearer admin-secret",
    "content-type": "application/json",
  };
  const res = await worker.fetch(new Request("https://x/admin/api/broadcast", {
    method: "POST", headers,
    body: JSON.stringify({ text: "سلام ادمین", channels: true, subscribers: true }),
  }), env, null);
  const body = await res.json();
  assert.equal(res.status, 200);
  assert.equal(body.sentChannels, 2);
  assert.equal(body.sentSubscribers, 2);
  assert.equal(calls.length, 4);
  assert.ok(calls.every((c) => c.body.text === "سلام ادمین"));

  const empty = await worker.fetch(new Request("https://x/admin/api/broadcast", {
    method: "POST", headers, body: JSON.stringify({ text: "   " }),
  }), env, null);
  assert.equal(empty.status, 400);
});

test("/start opens the button menu and legacy cal: callbacks route to the same handlers", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  await handleUpdate({
    update_id: 101, message: { text: "/start", chat: { id: 777 }, from: { id: 42 } },
  }, "telegram", env, store);
  const menuButtons = calls[0].body.reply_markup.inline_keyboard.flat().map((b) => b.callback_data);
  for (const data of ["menu:events", "menu:next", "menu:subscribe", "menu:mytracks",
    "menu:programs", "menu:ics", "menu:help"]) {
    assert.ok(menuButtons.includes(data), `${data} is on the main menu`);
  }

  // Old inline buttons and the new menu buttons both reach the events list.
  calls.length = 0;
  await handleUpdate({
    update_id: 102,
    callback_query: { id: "cb-cal", data: "cal:events", from: { id: 42 }, message: { chat: { id: 777 }, message_id: 9 } },
  }, "telegram", env, store);
  const eventReply = calls.find((c) => c.body.reply_markup);
  assert.match(eventReply.body.text, /کارگاه گیت و گیت هاب/);

  // A typed Persian button label works with no slash command.
  calls.length = 0;
  await handleUpdate({
    update_id: 103, message: { text: "📅 رویدادهای پیش رو", chat: { id: 777 }, from: { id: 42 } },
  }, "telegram", env, store);
  const labelReply = calls.find((c) => c.body.reply_markup);
  assert.match(labelReply.body.text, /کارگاه گیت و گیت هاب/);

  // Home button brings the menu back.
  calls.length = 0;
  await handleUpdate({
    update_id: 104,
    callback_query: { id: "cb-home", data: "menu:home", from: { id: 42 }, message: { chat: { id: 777 }, message_id: 9 } },
  }, "bale", env, store);
  const homeReply = calls.find((c) => c.body.reply_markup);
  assert.match(homeReply.body.text, /سلام/);
  assert.ok(homeReply.body.reply_markup.inline_keyboard.flat().some((b) => b.callback_data === "menu:events"));
});

test("event detail offers RSVP, Google Calendar and a way back home", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  await handleUpdate({
    update_id: 110,
    callback_query: { id: "cb-ev", data: "ev:git-workshop", from: { id: 42 }, message: { chat: { id: 777 }, message_id: 9 } },
  }, "bale", env, store);
  const sent = calls.find((c) => c.body.reply_markup);
  const buttons = sent.body.reply_markup.inline_keyboard.flat();
  assert.ok(buttons.some((b) => b.callback_data === "rsvp:yes:git-workshop"));
  assert.ok(buttons.some((b) => b.callback_data === "menu:home"));
  assert.ok(buttons.some((b) => typeof b.url === "string" && b.url.startsWith("https://calendar.google.com/")));
});

test("long Persian roadmap titles use short callback data and still subscribe", async () => {
  const calls = [];
  const longTitle = "مسیر جامع هوش مصنوعی و یادگیری ماشین برای دانشجویان مهندسی کامپیوتر";
  globalThis.fetch = async (input, init = {}) => {
    const url = String(typeof input === "string" ? input : input.url);
    if (url.includes("events.json")) return new Response(JSON.stringify(EVENTS), { status: 200 });
    if (url.includes("manifest")) {
      return new Response(JSON.stringify({ files: ["02-workshops/path-ai.md"] }), { status: 200 });
    }
    if (url.endsWith("02-workshops/path-ai.md")) {
      return new Response(`# ${longTitle}\n\nbody\n`, { status: 200 });
    }
    if (url.includes("tapi.bale.ai") || url.includes("api.telegram.org")) {
      calls.push({ url, body: JSON.parse(init.body || "{}") });
      return new Response(JSON.stringify({ ok: true, result: { message_id: 1 } }), { status: 200 });
    }
    return new Response("{}", { status: 200 });
  };
  const env = envFor({ HUB_SOURCE: "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main-long/manifest.json" });
  const store = new Store(env.SACE_BOT_KV);
  await handleUpdate({
    update_id: 120, message: { text: "/subscribe", chat: { id: 777 }, from: { id: 42 } },
  }, "telegram", env, store);
  const buttons = calls[0].body.reply_markup.inline_keyboard.flat();
  const long = buttons.find((b) => b.callback_data.startsWith("sub:~"));
  assert.ok(long, "long title falls back to an index callback");
  assert.ok(Buffer.byteLength(long.callback_data) <= 64);
  assert.ok(!buttons.some((b) => b.text.includes(longTitle) && b.callback_data.startsWith("sub:" + longTitle)));

  calls.length = 0;
  await handleUpdate({
    update_id: 121,
    callback_query: { id: "cb-long", data: long.callback_data, from: { id: 42 }, message: { chat: { id: 777 }, message_id: 11 } },
  }, "telegram", env, store);
  const sub = (await store.subscribers())["telegram:777"];
  assert.deepEqual(sub.tracks, [longTitle]);
});

test("deep links route /start payloads and /ics offers a copy-text button", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  await handleUpdate({
    update_id: 130, message: { text: "/start ev_git-workshop", chat: { id: 777 }, from: { id: 42 } },
  }, "telegram", env, store);
  const buttons = calls[0].body.reply_markup.inline_keyboard.flat();
  assert.ok(buttons.some((b) => b.callback_data === "rsvp:yes:git-workshop" && b.style === "success"));
  assert.ok(buttons.some((b) => b.callback_data === "rsvp:no:git-workshop" && b.style === "danger"));

  calls.length = 0;
  await handleUpdate({
    update_id: 131, message: { text: "/start next", chat: { id: 777 }, from: { id: 42 } },
  }, "telegram", env, store);
  assert.match(calls[0].body.text, /کارگاه گیت/);

  calls.length = 0;
  await handleUpdate({
    update_id: 132, message: { text: "/ics", chat: { id: 777 }, from: { id: 42 } },
  }, "bale", env, store);
  const icsButtons = calls[0].body.reply_markup.inline_keyboard.flat();
  const copy = icsButtons.find((b) => b.copy_text);
  assert.ok(copy, "/ics carries a copy-text button");
  assert.ok(copy.copy_text.text.endsWith(".ics"));
});

test("menu callbacks edit the tapped message in place", async () => {
  const calls = [];
  installFetch(calls);
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  await handleUpdate({
    update_id: 140,
    callback_query: { id: "cb-edit", data: "ev:git-workshop", from: { id: 42 }, message: { chat: { id: 777 }, message_id: 9 } },
  }, "telegram", env, store);
  const edit = calls.find((c) => c.url.endsWith("/editMessageText"));
  assert.ok(edit, "event detail edits the tapped message");
  assert.equal(edit.body.message_id, 9);
  assert.equal(String(edit.body.chat_id), "777");
  assert.ok(!calls.some((c) => c.url.endsWith("/sendMessage")));
  assert.ok(edit.body.reply_markup.inline_keyboard.flat().some((b) => b.callback_data === "menu:home"));
});

test("a refused edit falls back to a fresh message", async () => {
  const calls = [];
  const baseFetch = globalThis.fetch;
  installFetch(calls);
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (input, init = {}) => {
    const url = String(typeof input === "string" ? input : input.url);
    if (url.endsWith("/editMessageText")) {
      calls.push({ url, body: JSON.parse(init.body || "{}") });
      return new Response(JSON.stringify({ ok: false, description: "message can't be edited" }), { status: 400 });
    }
    return realFetch(input, init);
  };
  const env = envFor();
  const store = new Store(env.SACE_BOT_KV);
  await handleUpdate({
    update_id: 141,
    callback_query: { id: "cb-edit-fail", data: "menu:next", from: { id: 42 }, message: { chat: { id: 777 }, message_id: 9 } },
  }, "telegram", env, store);
  assert.ok(calls.some((c) => c.url.endsWith("/editMessageText")));
  assert.ok(calls.some((c) => c.url.endsWith("/sendMessage") && c.body.reply_markup));
  globalThis.fetch = baseFetch;
});
