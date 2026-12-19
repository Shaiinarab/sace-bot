/**
 * Telegram-only Worker behaviour tests — no network, stubbed fetch and KV.
 * Verifies the bot talks only to api.telegram.org and exposes the full topic
 * catalogue (roadmaps, bootcamps, proposed events) as followable topics.
 */
import test from "node:test";
import assert from "node:assert/strict";

import worker from "../src/index.js";
import { clearTopicCache, loadCatalogue } from "../../../shared/topics.js";

const USER = 318301027;
const TOKEN = "test-telegram-token";
const SECRET = "test-secret";

const ENV = {
  MESSENGER: "telegram",
  TELEGRAM_TOKEN: TOKEN,
  WEBHOOK_SECRET: SECRET,
  ADMIN_TOKEN: "adm",
  ADMIN_IDS: String(USER),
  TELEGRAM_CHAT_ID: String(USER),
  SACE_BOT_KV: null,
  EVENTS_URL: "https://fixture.test/events.json",
  CALENDAR_ICS_URL: "https://fixture.test/calendar.ics",
  HUB_SOURCE: "https://fixture.test/manifest.json",
  HUB_PAGES_URL: "https://pages.test/sace-hub/",
  CALENDAR_SOURCE: "https://fixture.test/calendar.json",
  SACE_API_BASE: "https://fixture.test/api",
  BOOTCAMPS_SOURCE: "https://fixture.test/bootcamps.md",
  CALENDAR_PAGE_URL: "https://fixture.test/calendar-page/",
  BOOTCAMPS_PAGE_URL: "https://fixture.test/bootcamps-page/",
  DIGEST_DAYS: "7",
  REMINDER_MINUTES: "1440,60",
  REMINDER_WINDOW_MINUTES: "10",
};

function fakeKv() {
  const map = new Map();
  return {
    map,
    get: async (key) => map.get(key) ?? null,
    put: async (key, value) => { map.set(key, value); },
  };
}

const BOOTCAMPS_MD = [
  "| کد | بوت‌کمپ | مخاطب | مدت |",
  "|---|---|---|---|",
  "| B01 | پایهٔ برنامه‌نویسی | همه | ۶ جلسه |",
  "| B02 | داده و SQL | هر رشته | ۶ جلسه |",
  "",
  "| کد | بوت‌کمپ | نوع | مخاطب | مدت |",
  "|---|---|---|---|---|",
  "| X01 | هوش فارسی | میان‌رشته‌ای | زبان | ۴ جلسه |",
].join("\n");

const SITE_GO = [
  "var Paths = []Path{",
  "\t{\"SE\", \"software-engineering\", \"SOFTWARE\", \"مهندسی نرم‌افزار\", \"توضیح\", \"سطح\", \"پروژه\", \"منبع\", \"/docs/02-workshops/path-software-engineering/\", false, \"یادداشت\"},",
  "\t{\"AIM\", \"ai\", \"AI\", \"هوش مصنوعی\", \"توضیح\", \"سطح\", \"پروژه\", \"منبع\", \"/docs/02-workshops/path-ai/\", false, \"یادداشت\"},",
  "\t{\"LIN\", \"linux\", \"OS\", \"لینوکس\", \"توضیح\", \"سطح\", \"پروژه\", \"منبع\", \"https://linux.test/\", true},",
  "}",
].join("\n");

const LINKS = {
  links: [
    { slug: "software-engineering", title: "مهندسی نرم‌افزار", category: "مهندسی", hub: "/programs/software-engineering/", external: false },
  ],
};

const EVENTS = {
  events: [{
    id: "git-workshop", title: "کارگاه گیت و گیت هاب", date: "2026-12-20", time: "18:00",
    kind: "کارگاه", track: "مهندسی نرم‌افزار", status: "confirmed", location: "سالن",
  }],
};

const CALENDAR = {
  events: [
    { id: "quantum-plan", title: "کارگاه پیشنهادی کوانتوم", kind: "کارگاه", status: "proposed-unconfirmed", proposed_slots: [{ gregorian: "2026-12-18", jalali: "۲۸ آذر" }] },
    { id: "confirmed-cal", title: "رویداد تاییدشده تقویم", date: "2026-12-25", status: "confirmed" },
  ],
};

function installFetch(calls) {
  globalThis.fetch = async (input, init = {}) => {
    const url = String(typeof input === "string" ? input : input.url);
    if (url === "https://fixture.test/internal/site/site.go") return new Response(SITE_GO, { status: 200 });
    if (url === "https://fixture.test/api/v1/links") return new Response(JSON.stringify(LINKS), { status: 200 });
    if (url === "https://fixture.test/bootcamps.md") return new Response(BOOTCAMPS_MD, { status: 200 });
    if (url === "https://fixture.test/calendar.json") return new Response(JSON.stringify(CALENDAR), { status: 200 });
    if (url === "https://fixture.test/events.json") return new Response(JSON.stringify(EVENTS), { status: 200 });
    if (url === "https://fixture.test/manifest.json") return new Response(JSON.stringify({ files: [] }), { status: 200 });
    if (url.startsWith("https://api.telegram.org/")) {
      calls.push({ url, body: JSON.parse(init.body || "{}") });
      const method = url.split("/").pop();
      const result = method === "answerCallbackQuery" ? true : { message_id: 1 };
      return new Response(JSON.stringify({ ok: true, result }), { status: 200 });
    }
    throw new Error(`unexpected fetch ${url}`);
  };
}

function makeEnv() {
  const env = { ...ENV, SACE_BOT_KV: fakeKv() };
  return env;
}

async function post(env, update, secret = SECRET) {
  const request = new Request("https://worker.test/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-telegram-bot-api-secret-token": secret,
    },
    body: JSON.stringify(update),
  });
  return worker.fetch(request, env, {});
}

function message(text, userId = USER) {
  return {
    update_id: 1,
    message: { message_id: 1, from: { id: userId }, chat: { id: userId, type: "private" }, text },
  };
}

test("health reports only telegram even when Bale token is present", async () => {
  const env = { ...makeEnv(), BALE_TOKEN: "should-be-ignored" };
  const response = await worker.fetch(new Request("https://worker.test/health"), env, {});
  const body = await response.json();
  assert.equal(body.ok, true);
  assert.equal(body.messenger, "telegram");
  assert.deepEqual(body.adapters, ["telegram"]);
  assert.equal(body.webhook, "configured");
});

test("webhook fails closed without or with a wrong secret", async () => {
  const env = makeEnv();
  const missing = await worker.fetch(new Request("https://worker.test/webhook", {
    method: "POST", body: JSON.stringify(message("/start")),
  }), env, {});
  assert.equal(missing.status, 401);
  const wrong = await post(env, message("/start"), "wrong");
  assert.equal(wrong.status, 401);
});

test("catalogue loads every roadmap, bootcamp and proposal", async () => {
  clearTopicCache();
  const calls = [];
  installFetch(calls);
  const catalogue = await loadCatalogue(ENV);
  assert.equal(catalogue.roadmaps.length, 3);
  assert.equal(catalogue.roadmaps[0].url, "https://pages.test/sace-hub/docs/02-workshops/path-software-engineering/");
  assert.equal(catalogue.roadmaps[1].title, "هوش مصنوعی");
  assert.equal(catalogue.roadmaps[2].url, "https://linux.test/");
  assert.deepEqual(catalogue.bootcamps.map((b) => b.code), ["B01", "B02", "X01"]);
  assert.equal(catalogue.bootcamps[2].kind, "میان‌رشته‌ای");
  assert.equal(catalogue.bootcamps[2].duration, "۴ جلسه");
  // Confirmed calendar event is excluded from proposal topics.
  assert.deepEqual(catalogue.events.map((e) => e.title), ["کارگاه پیشنهادی کوانتوم"]);
});

test("/topics shows all categories as followable topics and never as events", async () => {
  clearTopicCache();
  const calls = [];
  installFetch(calls);
  const env = makeEnv();
  const response = await post(env, message("/topics"));
  assert.equal(response.status, 200);
  const sent = calls.find((c) => c.url.endsWith("/sendMessage"));
  assert.ok(sent);
  assert.match(sent.body.text, /مسیرهای یادگیری: ۳/);
  assert.match(sent.body.text, /بوت‌کمپ‌ها: ۳/);
  assert.match(sent.body.text, /رویدادهای پیشنهادی: ۱/);
  assert.match(sent.body.text, /نه رویداد قطعی/);
  const buttons = sent.body.reply_markup.inline_keyboard.flat().map((b) => b.callback_data).filter(Boolean);
  assert.ok(buttons.includes("top:roadmaps"));
  assert.ok(buttons.includes("top:bootcamps"));
  assert.ok(buttons.includes("top:events"));
  // Probe only reached Telegram, never Bale.
  assert.ok(calls.every((c) => c.url.startsWith("https://api.telegram.org/")));
});

test("tapping a bootcamp topic follows it and re-renders with a check mark", async () => {
  clearTopicCache();
  const calls = [];
  installFetch(calls);
  const env = makeEnv();
  const update = {
    update_id: 2,
    callback_query: {
      id: "cb1", from: { id: USER }, data: "sub:b:0",
      message: { message_id: 7, chat: { id: USER, type: "private" } },
    },
  };
  const response = await post(env, update);
  assert.equal(response.status, 200);
  const saved = JSON.parse(env.SACE_BOT_KV.map.get("bot:subscribers"));
  const sub = saved.subscribers[`telegram:${USER}`];
  assert.deepEqual(sub.tracks, ["B01 — پایهٔ برنامه‌نویسی"]);
  const edit = calls.find((c) => c.url.endsWith("/editMessageText"));
  assert.ok(edit, "expected editMessageText");
  const flattened = edit.body.reply_markup.inline_keyboard.flat();
  assert.ok(flattened.some((b) => b.text.startsWith("✅ B01")));
});

test("/topics events lists proposals only, /events lists confirmed only", async () => {
  clearTopicCache();
  const calls = [];
  installFetch(calls);
  const env = makeEnv();
  await post(env, message("/topics events"));
  const topics = calls.find((c) => c.url.endsWith("/sendMessage"));
  const labels = topics.body.reply_markup.inline_keyboard.flat().map((b) => b.text).join(" | ");
  assert.match(labels, /کارگاه پیشنهادی کوانتوم/);
  assert.doesNotMatch(labels, /رویداد تاییدشده تقویم/);

  calls.length = 0;
  await post(env, message("/events"));
  const events = calls.find((c) => c.url.endsWith("/sendMessage"));
  assert.match(events.body.text, /کارگاه گیت و گیت هاب/);
  assert.doesNotMatch(events.body.text, /کارگاه پیشنهادی کوانتوم/);
});

test("/programs and /bootcamps list every item", async () => {
  clearTopicCache();
  const calls = [];
  installFetch(calls);
  const env = makeEnv();
  await post(env, message("/programs"));
  const programs = calls.find((c) => c.url.endsWith("/sendMessage"));
  assert.match(programs.body.text, /مهندسی نرم‌افزار/);
  assert.match(programs.body.text, /هوش مصنوعی/);
  assert.match(programs.body.text, /لینوکس/);

  calls.length = 0;
  await post(env, message("/bootcamps"));
  const bootcamps = calls.find((c) => c.url.endsWith("/sendMessage"));
  assert.match(bootcamps.body.text, /B01 — پایهٔ برنامه‌نویسی/);
  assert.match(bootcamps.body.text, /X01 — هوش فارسی/);
});

test("/admin page loads and its API is fail-closed", async () => {
  const env = makeEnv();
  const page = await worker.fetch(new Request("https://worker.test/admin"), env, {});
  assert.equal(page.status, 200);
  const noToken = await worker.fetch(new Request("https://worker.test/admin/api/overview"), env, {});
  assert.equal(noToken.status, 401);
});
