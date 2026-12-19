/**
 * Bale-only Worker behaviour tests — no network, stubbed fetch and KV.
 * Verifies the bot talks only to tapi.bale.ai and accepts the Bale webhook
 * secret in the query string (Bale does not send Telegram's secret header).
 */
import test from "node:test";
import assert from "node:assert/strict";

import worker from "../src/index.js";
import { clearTopicCache } from "../../../shared/topics.js";

const USER = 388825766;
const TOKEN = "test-bale-token";
const SECRET = "test-secret";

const SITE_GO = [
  "var Paths = []Path{",
  "\t{\"AIM\", \"ai\", \"AI\", \"هوش مصنوعی\", \"توضیح\", \"سطح\", \"پروژه\", \"منبع\", \"/docs/02-workshops/path-ai/\", false, \"یادداشت\"},",
  "}",
].join("\n");

const ENV = {
  MESSENGER: "bale",
  BALE_TOKEN: TOKEN,
  WEBHOOK_SECRET: SECRET,
  ADMIN_TOKEN: "adm",
  ADMIN_IDS: String(USER),
  BALE_CHAT_ID: String(USER),
  SACE_BOT_KV: null,
  EVENTS_URL: "https://fixture.test/events.json",
  CALENDAR_ICS_URL: "https://fixture.test/calendar.ics",
  HUB_SOURCE: "https://fixture.test/manifest.json",
  HUB_PAGES_URL: "https://pages.test/sace-hub/",
  CALENDAR_SOURCE: "https://fixture.test/calendar.json",
  SACE_API_BASE: "https://fixture.test/api",
  BOOTCAMPS_SOURCE: "https://fixture.test/bootcamps.md",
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

function installFetch(calls) {
  globalThis.fetch = async (input, init = {}) => {
    const url = String(typeof input === "string" ? input : input.url);
    if (url === "https://fixture.test/internal/site/site.go") {
      return new Response(SITE_GO, { status: 200 });
    }
    if (url === "https://fixture.test/api/v1/links") {
      return new Response(JSON.stringify({
        links: [{ slug: "ai", title: "هوش مصنوعی", category: "هوش مصنوعی", hub: "/programs/ai/", external: false }],
      }), { status: 200 });
    }
    if (url === "https://fixture.test/bootcamps.md") {
      return new Response("| کد | بوت‌کمپ | نوع | مخاطب | مدت |\n|---|---|---|---|---|\n| X01 | هوش فارسی | میان‌رشته‌ای | زبان | ۴ جلسه |\n", { status: 200 });
    }
    if (url === "https://fixture.test/calendar.json") {
      return new Response(JSON.stringify({
        events: [{ id: "plan", title: "برنامه پیشنهادی", status: "proposed-unconfirmed", proposed_slots: [] }],
      }), { status: 200 });
    }
    if (url === "https://fixture.test/events.json") {
      return new Response(JSON.stringify({
        events: [{ id: "git", title: "کارگاه گیت", date: "2026-12-20", time: "18:00", status: "confirmed" }],
      }), { status: 200 });
    }
    if (url === "https://fixture.test/manifest.json") {
      return new Response(JSON.stringify({ files: [] }), { status: 200 });
    }
    if (url.startsWith("https://tapi.bale.ai/")) {
      calls.push({ url, body: JSON.parse(init.body || "{}") });
      return new Response(JSON.stringify({ ok: true, result: { message_id: 1 } }), { status: 200 });
    }
    throw new Error(`unexpected fetch ${url}`);
  };
}

function makeEnv() {
  return { ...ENV, SACE_BOT_KV: fakeKv() };
}

function message(text) {
  return {
    update_id: 1,
    message: { message_id: 1, from: { id: USER }, chat: { id: USER, type: "private" }, text },
  };
}

test("health reports only bale even when Telegram token is present", async () => {
  const env = { ...makeEnv(), TELEGRAM_TOKEN: "should-be-ignored" };
  const response = await worker.fetch(new Request("https://worker.test/health"), env, {});
  const body = await response.json();
  assert.equal(body.messenger, "bale");
  assert.deepEqual(body.adapters, ["bale"]);
});

test("Bale webhook rejects a missing secret and accepts the query secret", async () => {
  clearTopicCache();
  const calls = [];
  installFetch(calls);
  const env = makeEnv();
  const denied = await worker.fetch(new Request("https://worker.test/webhook", {
    method: "POST", body: JSON.stringify(message("/topics")),
  }), env, {});
  assert.equal(denied.status, 401);

  const ok = await worker.fetch(new Request(`https://worker.test/webhook?secret=${SECRET}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(message("/topics")),
  }), env, {});
  assert.equal(ok.status, 200);
  assert.ok(calls.length > 0);
  assert.ok(calls.every((c) => c.url.startsWith("https://tapi.bale.ai/")));
  const sent = calls.find((c) => c.url.endsWith("/sendMessage"));
  assert.ok(sent);
  assert.equal(String(sent.body.chat_id), String(USER));
  assert.match(sent.body.text, /مسیرهای یادگیری: ۱/);
  assert.match(sent.body.text, /بوت‌کمپ‌ها: ۱/);
  assert.match(sent.body.text, /رویدادهای پیشنهادی: ۱/);
});

test("following a roadmap topic stores it in this bot's own KV", async () => {
  clearTopicCache();
  const calls = [];
  installFetch(calls);
  const env = makeEnv();
  const update = {
    update_id: 2,
    callback_query: {
      id: "cb", from: { id: USER }, data: "sub:r:0",
      message: { message_id: 4, chat: { id: USER, type: "private" } },
    },
  };
  const response = await worker.fetch(new Request(`https://worker.test/webhook?secret=${SECRET}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(update),
  }), env, {});
  assert.equal(response.status, 200);
  const saved = JSON.parse(env.SACE_BOT_KV.map.get("bot:subscribers"));
  assert.deepEqual(saved.subscribers[`bale:${USER}`].tracks, ["هوش مصنوعی"]);
});
