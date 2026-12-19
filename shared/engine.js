/**
 * SACE bot engine — one messenger per deployment (Telegram worker, Bale worker).
 *
 * Python (src/sacebot) stays the source of truth for event data and formatting;
 * this engine is the always-on runtime: webhook ingress plus cron-driven digest
 * and reminders. All state lives in that bot's own KV namespace — the two bots
 * never share a store; Google Calendar is their only shared bus.
 *
 * Hard rules, inherited from AGENTS.md:
 *  - No secret is ever logged or returned by a route.
 *  - Webhooks fail closed without WEBHOOK_SECRET.
 *  - A proposal is never announced as a confirmed date.
 *  - Every Bot API call is POST with a timeout.
 */

import {
  WILDCARD, faNumber, formatDigest, formatEvent, formatReminder,
  dueReminders, loadEvents, localParts, upcoming, reminderKey, topicOf, HELP, START,
} from "./format.js";
import { Store, recipients } from "./store.js";
import { callBotApi, editMessage, keyboardButton, parseUpdate, sendMessage } from "./messaging.js";
import { googleCalendarUrl, snoozeLabel, SNOOZE_MINUTES } from "./features.js";
import { adminRoute } from "./admin.js";
import { loadCatalogue } from "./topics.js";

const DEFAULTS = {
  events: "https://raw.githubusercontent.com/Shaiinarab/sace-bot/main/web/events.json",
  ics: "https://raw.githubusercontent.com/Shaiinarab/sace-bot/main/web/calendar.ics",
  // The manifest is read from raw main (its Pages copy 404s), but every
  // roadmap link goes to the *rendered* GitHub Pages page.
  hub: "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main/manifest.json",
  pages: "https://shaiinarab.github.io/sace-hub/",
  calendar: "https://raw.githubusercontent.com/Shaiinarab/sace-calendar/main/calendar.json",
};

const CRON = { tick: "*/10 * * * *", digest: "0 6 * * *" };

const json = (body, status = 200) => new Response(JSON.stringify(body, null, 2), {
  status,
  headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
});

function first(value, fallback = "") {
  return String(value ?? "").trim() || fallback;
}

/** Constant-time string compare for webhook secrets (both sides hashed). */
async function secureEqual(left, right) {
  if (typeof left !== "string" || typeof right !== "string" || !left || !right) return false;
  const encoder = new TextEncoder();
  const [a, b] = await Promise.all([
    crypto.subtle.digest("SHA-256", encoder.encode(left)),
    crypto.subtle.digest("SHA-256", encoder.encode(right)),
  ]);
  const x = new Uint8Array(a);
  const y = new Uint8Array(b);
  let diff = x.length ^ y.length;
  for (let index = 0; index < x.length; index += 1) diff |= x[index] ^ y[index];
  return diff === 0;
}

function ints(value, fallback) {
  const parsed = String(value ?? "").split(/[,\s;]+/).map(Number).filter((n) => Number.isFinite(n) && n > 0);
  return parsed.length ? parsed : fallback;
}

/** Configuration is read from Worker secrets/vars, never from the source tree. */
export function configOf(env = {}) {
  const forced = first(env.MESSENGER).toLowerCase();
  const names = (forced || first(env.ADAPTERS, "bale,telegram"))
    .split(/[,\s]+/).map((n) => n.trim().toLowerCase()).filter(Boolean);
  const tokens = {
    bale: first(env.BALE_TOKEN),
    telegram: first(env.TELEGRAM_TOKEN || env.TELEGRAM_BOT_TOKEN),
  };
  const adapters = names
    .filter((name) => name === "bale" || name === "telegram")
    .filter((name, index, all) => all.indexOf(name) === index)
    .filter((name) => tokens[name])
    .map((name) => ({
      name,
      token: tokens[name],
      chatId: first(env[`${name.toUpperCase()}_CHAT_ID`]) || first(env.ANNOUNCE_CHAT_ID),
    }));
  return {
    adapters,
    secret: first(env.WEBHOOK_SECRET),
    adminIds: new Set(ints(env.ADMIN_IDS, [])),
    digestDays: ints(env.DIGEST_DAYS, [7])[0],
    reminderMinutes: ints(env.REMINDER_MINUTES, [1440, 60]),
    reminderWindow: ints(env.REMINDER_WINDOW_MINUTES, [10])[0],
    eventsUrl: first(env.EVENTS_URL, DEFAULTS.events),
    icsUrl: first(env.CALENDAR_ICS_URL, DEFAULTS.ics),
    hubUrl: first(env.HUB_SOURCE, DEFAULTS.hub),
    hubPagesUrl: first(env.HUB_PAGES_URL, DEFAULTS.pages),
    calendarSource: first(env.CALENDAR_SOURCE, DEFAULTS.calendar),
    webAppUrl: first(env.WEB_APP_URL),
    healthcheckUrl: first(env.HEALTHCHECK_URL),
  };
}

// One cached document per isolate; a 5-minute TTL keeps GitHub reads cheap.
const eventCache = new Map();
export async function loadEventsFromEnv(env = {}, now = Date.now()) {
  const cfg = configOf(env);
  const cached = eventCache.get(cfg.eventsUrl);
  if (cached && now - cached.at < 300000) return cached.events;
  try {
    const response = await fetch(cfg.eventsUrl, {
      headers: { accept: "application/json", "user-agent": "sace-bot-worker" },
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const events = loadEvents(await response.json());
    eventCache.set(cfg.eventsUrl, { at: now, events });
    return events;
  } catch (error) {
    console.warn(`events source unavailable: ${error && error.message ? error.message : error}`);
    // A stale published calendar is better than announcing nothing at all.
    return cached ? cached.events : [];
  }
}

/**
 * Feed events + manager events from KV.
 *  - local events add to the feed;
 *  - an event with the same id overrides the feed copy;
 *  - a tombstone hides a feed event without editing GitHub.
 */
export function mergeEvents(feedEvents, adminState) {
  const deleted = new Set((adminState && adminState.deleted || []).map(String));
  const local = Array.isArray(adminState && adminState.events) ? adminState.events : [];
  const byId = new Map();
  for (const event of feedEvents) if (!deleted.has(event.id)) byId.set(event.id, event);
  for (const event of local) {
    if (!event || !event.id) continue;
    byId.set(String(event.id), event);
  }
  return loadEvents([...byId.values()]);
}

export async function eventsFor(env, store, now = Date.now()) {
  const feed = await loadEventsFromEnv(env, now);
  if (!store) return feed;
  const local = await store.adminEvents();
  if (!local.events.length && !local.deleted.length) return feed;
  return mergeEvents(feed, local);
}

// --- the hub: read raw, link to Pages ---------------------------------------

const jsonCache = new Map();
export async function fetchJsonCached(url, now = Date.now()) {
  const cached = jsonCache.get(url);
  if (cached && now - cached.at < 300000) return cached.value;
  try {
    const response = await fetch(url, {
      headers: { accept: "application/json", "user-agent": "sace-bot-worker" },
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const value = await response.json();
    jsonCache.set(url, { at: now, value });
    return value;
  } catch (error) {
    console.warn(`source unavailable: ${error && error.message ? error.message : error}`);
    return cached ? cached.value : null;
  }
}

const textCache = new Map();

async function fetchTextCached(url, now = Date.now()) {
  const cached = textCache.get(url);
  if (cached && now - cached.at < 300000) return cached.value;
  try {
    const response = await fetch(url, {
      headers: { accept: "text/markdown, text/plain", "user-agent": "sace-bot-worker" },
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const value = await response.text();
    textCache.set(url, { at: now, value });
    return value;
  } catch (error) {
    console.warn(`doc source unavailable: ${error && error.message ? error.message : error}`);
    return cached ? cached.value : "";
  }
}

function rawBaseOf(url) {
  try {
    const parsed = new URL(url);
    const path = parsed.pathname.replace(/\/[^/]*$/, "");
    return `${parsed.origin}${path}/`;
  } catch {
    return "";
  }
}

function headingTitle(markdown) {
  for (const raw of String(markdown || "").split(/\r?\n/)) {
    const match = /^#\s+(.+?)\s*#*\s*$/.exec(raw.trim());
    if (match) return match[1].trim();
  }
  return "";
}

function slugLabel(slug) {
  return slug.split("-").filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1)).join(" ");
}

/** Read each roadmap's human title from its GitHub markdown document. */
async function docTitles(manifest, cfg, now = Date.now()) {
  const base = rawBaseOf(cfg.hubUrl);
  if (!base) return {};
  const files = (Array.isArray(manifest && manifest.files) ? manifest.files : [])
    .filter((file) => /^02-workshops\/path-[a-z0-9-]+\.md$/.test(String(file)));
  const titles = {};
  await Promise.all(files.map(async (file) => {
    const markdown = await fetchTextCached(`${base}${file}`, now);
    const title = headingTitle(markdown);
    if (title) titles[file] = title;
  }));
  return titles;
}

/** Workshop paths, with GitHub Pages links the raw manifest cannot give. */
export function roadmapList(manifest, cfg, titles = {}) {
  const files = Array.isArray(manifest && manifest.files) ? manifest.files : [];
  const base = cfg.hubPagesUrl.replace(/\/+$/, "");
  const out = [];
  for (const file of files) {
    const match = /^02-workshops\/path-([a-z0-9-]+)\.md$/.exec(String(file));
    if (!match) continue;
    const slug = match[1];
    out.push({
      id: slug,
      title: titles[file] || slugLabel(slug),
      url: `${base}/docs/02-workshops/path-${slug}/`,
    });
  }
  return out.sort((a, b) => a.title.localeCompare(b.title, "en"));
}

export async function roadmapsFor(env, now = Date.now()) {
  const catalogue = await loadCatalogue(env, now);
  if (catalogue.roadmaps.length) return catalogue.roadmaps;
  const cfg = configOf(env);
  const manifest = await fetchJsonCached(cfg.hubUrl, now);
  if (!manifest) return [];
  const titles = await docTitles(manifest, cfg, now);
  return roadmapList(manifest, cfg, titles);
}

/** Event text -> roadmap names, so a plan for a roadmap reaches its followers. */
export function interestTags(event, roadmaps = []) {
  const haystack = [event.title, event.kind, topicOf(event), event.location, event.description]
    .filter(Boolean).join(" ").toLocaleLowerCase("fa").replace(/\s+/g, " ");
  const tags = [topicOf(event), event.kind, event.id];
  for (const roadmap of roadmaps) {
    const title = roadmap.title.toLocaleLowerCase("fa");
    const slug = roadmap.id.toLocaleLowerCase("fa").replace(/-/g, " ");
    if (haystack.includes(title) || haystack.includes(slug)) tags.push(roadmap.title, roadmap.id);
  }
  return [...new Set(tags.filter(Boolean))];
}

export function bootcampLabel(bootcamp) {
  return `${bootcamp.code} — ${bootcamp.title}`;
}

/** Every followable topic (event topics + roadmaps + bootcamps + proposals), deduped. */
export async function subscribeChoices(events, env, now = Date.now()) {
  const choices = [];
  const seen = new Set();
  const catalogue = await loadCatalogue(env, now);
  const values = [
    ...events.map(topicOf),
    ...catalogue.roadmaps.map((r) => r.title),
    ...catalogue.bootcamps.map(bootcampLabel),
    ...catalogue.events.map((e) => e.title),
  ];
  for (const value of values) {
    const key = String(value).trim().toLocaleLowerCase("fa").replace(/\s+/g, " ");
    if (!key || seen.has(key)) continue;
    seen.add(key);
    choices.push(String(value).trim());
  }
  return choices;
}

const TOPIC_CATEGORIES = {
  roadmaps: { label: "🧭 مسیرهای یادگیری", short: "r" },
  bootcamps: { label: "🎓 بوت‌کمپ‌ها", short: "b" },
  events: { label: "📣 رویدادها و برنامه‌های پیشنهادی", short: "e" },
};
const TOPIC_SHORT = { r: "roadmaps", b: "bootcamps", e: "events" };
const TOPIC_ALIASES = new Map([
  ["roadmaps", "roadmaps"], ["roadmap", "roadmaps"], ["مسیر", "roadmaps"], ["مسیرها", "roadmaps"],
  ["مسیرهای یادگیری", "roadmaps"], ["یادگیری", "roadmaps"],
  ["bootcamps", "bootcamps"], ["bootcamp", "bootcamps"], ["بوتکمپ", "bootcamps"], ["بوتکمپ‌ها", "bootcamps"],
  ["events", "events"], ["event", "events"], ["رویداد", "events"], ["رویدادها", "events"],
  ["پیشنهادی", "events"], ["رویدادهای پیشنهادی", "events"],
].map(([label, category]) => [normalizeLabel(label), category]));

function normalizeTopic(value) {
  return String(value || "").trim().toLocaleLowerCase("fa").replace(/\s+/g, " ");
}

function topicLabel(category, item) {
  return category === "bootcamps" ? bootcampLabel(item) : String(item.title || "");
}

function topicCategoryText(category, items) {
  const count = faNumber(items.length);
  if (category === "roadmaps") {
    return `🧭 مسیرهای یادگیری (${count})\n\nیکی را انتخاب کنید تا دنبال کنید.`
      + "\n\nبرای فهرست کامل همراه با لینک: /programs";
  }
  if (category === "bootcamps") {
    return `🎓 بوت‌کمپ‌ها (${count})\n\nیکی را انتخاب کنید تا دنبال کنید — بوت‌کمپ‌ها پیشنهاد آموزشی‌اند، نه رویداد قطعی.`
      + "\n\nبرای فهرست کامل: /bootcamps";
  }
  return `📣 رویدادها و برنامه‌های پیشنهادی (${count})\n\n`
    + "این‌ها پیشنهادند، نه رویداد قطعی: تا پذیرش و رزرو زمان، در /events نمایش داده نمی‌شوند. "
    + "یکی را انتخاب کنید تا دنبال کنید.";
}

function topicCategoryKeyboard(category, items, selected = new Set()) {
  const short = TOPIC_CATEGORIES[category].short;
  const rows = [];
  for (let index = 0; index < items.length; index += 2) {
    const row = [];
    for (const offset of [0, 1]) {
      const itemIndex = index + offset;
      if (itemIndex >= items.length) break;
      const label = topicLabel(category, items[itemIndex]);
      const active = selected.has(normalizeTopic(label));
      row.push({
        text: `${active ? "✅" : "🔔"} ${label.slice(0, 44)}`,
        callback_data: `sub:${short}:${itemIndex}`,
      });
    }
    rows.push(row);
  }
  rows.push([
    { text: "🗂 همه موضوع‌ها", callback_data: "menu:topics" },
    { text: "🏠 منوی اصلی", callback_data: "menu:home" },
  ]);
  return rows;
}

async function addTrack(store, incoming, topic) {
  const items = await store.subscribers();
  const key = `${incoming.adapter}:${incoming.chatId}`;
  const sub = items[key] || {
    adapter: incoming.adapter, chat_id: incoming.chatId,
    tracks: [], events: [], name: "", joined: new Date().toISOString(),
  };
  const label = String(topic || "").trim();
  if (label && !sub.tracks.includes(label) && sub.tracks.length < 100) sub.tracks.push(label);
  items[key] = sub;
  await store.saveSubscribers(items);
  return sub;
}

const MAX_CALLBACK_BYTES = 64;

/**
 * Bot APIs cap callback_data at 64 bytes. A Persian roadmap title can exceed
 * that, so long values fall back to their index in the current choice list.
 */
function callbackData(prefix, value, index) {
  const raw = `${prefix}:${value}`;
  return new TextEncoder().encode(raw).length <= MAX_CALLBACK_BYTES
    ? raw : `${prefix}:~${index}`;
}

function homeRow() {
  return [{ text: "🏠 منوی اصلی", callback_data: "menu:home" }];
}

/** Inline "glass button" menu: every slash command is reachable by tapping. */
function mainMenuKeyboard(cfg) {
  const rows = [
    [
      { text: "📅 رویدادهای پیشرو", callback_data: "menu:events", style: "primary" },
      { text: "⏭ نزدیک‌ترین رویداد", callback_data: "menu:next" },
    ],
    [
      { text: "🗂 همه موضوع‌ها", callback_data: "menu:topics", style: "primary" },
      { text: "🎓 بوت‌کمپ‌ها", callback_data: "menu:bootcamps" },
    ],
    [
      { text: "📋 موضوع‌های من", callback_data: "menu:mytracks" },
      { text: "🧭 مسیرهای یادگیری", callback_data: "menu:programs" },
    ],
    [
      { text: "🔔 اشتراک موضوع‌ها", callback_data: "menu:subscribe" },
      { text: "📲 اشتراک تقویم گوشی", callback_data: "menu:ics" },
    ],
    [{ text: "ℹ️ راهنما", callback_data: "menu:help" }],
  ];
  if (cfg.webAppUrl) {
    rows[4].push({ text: "🌐 باز کردن تقویم", callback_data: "menu:calendar", style: "primary" });
  }
  return rows;
}

/** `/start <payload>` deep links (t.me/bot?start=events). */
const START_LINKS = new Map([
  ["events", "/events"], ["next", "/next"], ["subscribe", "/subscribe"],
  ["unsubscribe", "/unsubscribe"], ["mytracks", "/mytracks"], ["programs", "/programs"],
  ["ics", "/ics"], ["calendar", "/calendar"], ["help", "/help"], ["status", "/status"],
  ["topics", "/topics"], ["bootcamps", "/bootcamps"],
]);

function normalizeLabel(text) {
  return String(text || "").replace(/[\u200c\u200e\u200f]/g, "")
    .replace(/[^\p{L}\p{N}\s]+/gu, " ").replace(/\s+/g, " ").trim();
}

// Plain-text button labels also work, so a reply keyboard or typed label is enough.
const TEXT_MENU = new Map([
  ["رویدادهای پیش رو", "/events"],
  ["رویدادها", "/events"], ["رویدادهای پیشرو", "/events"],
  ["نزدیک‌ترین رویداد", "/next"], ["اشتراک موضوع‌ها", "/subscribe"],
  ["موضوع‌های من", "/mytracks"], ["مسیرهای یادگیری", "/programs"],
  ["همه موضوع‌ها", "/topics"], ["موضوع‌های قابل دنبال کردن", "/topics"],
  ["موضوع‌ها", "/topics"], ["topics", "/topics"],
  ["بوتکمپ‌ها", "/bootcamps"], ["بوتکمپ", "/bootcamps"], ["bootcamps", "/bootcamps"],
  ["رویدادهای پیشنهادی", "/topics events"],
  ["اشتراک تقویم گوشی", "/ics"], ["فید تقویم", "/ics"],
  ["راهنما", "/help"], ["منوی اصلی", "/start"], ["شروع", "/start"],
  ["وضعیت", "/status"],
].map(([label, command]) => [normalizeLabel(label), command]));

function keyboardRows(choices, prefix, selected = new Set()) {
  const rows = [];
  for (let index = 0; index < choices.length; index += 2) {
    rows.push(choices.slice(index, index + 2).map((value, offset) => {
      const active = selected.has(String(value).trim().toLocaleLowerCase("fa"));
      return {
        text: `${active ? "✅" : "🔔"} ${value}`,
        callback_data: callbackData(prefix, value, index + offset),
      };
    }));
  }
  rows.push([{ text: "📣 همه رویدادها", callback_data: `${prefix}:${WILDCARD}` }]);
  rows.push(homeRow());
  return rows;
}

function eventKeyboard(events, webAppUrl, { home = false } = {}) {
  const rows = events.slice(0, 8).map((event) => [
    { text: `📌 ${event.title.slice(0, 40)}`, callback_data: `ev:${event.id.slice(0, 40)}` },
  ]);
  if (webAppUrl) rows.push([keyboardButton("📅 باز کردن تقویم", webAppUrl)]);
  if (home) rows.push(homeRow());
  return rows;
}

/** Detailed view with a one-tap Google Calendar link (idea: erfnzdeh/EduSync). */
function detailedEventText(event) {
  const body = formatEvent(event, { detailed: true });
  const link = googleCalendarUrl(event);
  return link ? `${body}\n\n📆 افزودن به Google Calendar:\n${link}` : body;
}

/** RSVP buttons (idea: AAraKKe/mitup-telegram-bot). */
function rsvpKeyboard(event) {
  const id = event.id.slice(0, 40);
  return [[
    { text: "✅ شرکت می‌کنم", callback_data: `rsvp:yes:${id}`, style: "success" },
    { text: "❌ نمی‌توانم", callback_data: `rsvp:no:${id}`, style: "danger" },
  ]];
}

/** RSVP + one-tap Google Calendar + navigation back to the menu. */
function eventActionKeyboard(event) {
  const rows = rsvpKeyboard(event);
  const gcal = googleCalendarUrl(event);
  if (gcal) rows.push([{ text: "📆 افزودن به Google Calendar", url: gcal }]);
  rows.push([
    { text: "📅 رویدادهای پیشرو", callback_data: "menu:events" },
    { text: "🏠 منوی اصلی", callback_data: "menu:home" },
  ]);
  return rows;
}

/**
 * Snooze + acknowledge buttons (ideas: cukovicmilos/Kosmos for quick delays,
 * Elehiggle/calendar-reminder-telegram-bot for acknowledging a reminder).
 */
function snoozeKeyboard(event) {
  const id = event.id.slice(0, 40);
  return [
    SNOOZE_MINUTES.slice(0, 2).map((minutes) => ({
      text: `⏰ ${snoozeLabel(minutes)}`, callback_data: `snz:${minutes}:${id}`,
    })),
    [
      { text: `⏰ ${snoozeLabel(SNOOZE_MINUTES[2])}`, callback_data: `snz:${SNOOZE_MINUTES[2]}:${id}` },
      { text: "✅ دیدم", callback_data: `ack:${id}` },
    ],
  ];
}

async function broadcast(env, cfg, text, inlineKeyboard) {
  let sent = 0;
  for (const adapter of cfg.adapters) {
    if (!adapter.chatId) continue;
    if (await sendMessage(adapter.name, adapter.token, adapter.chatId, text, inlineKeyboard)) {
      sent += 1;
    }
  }
  return sent;
}

async function notifyEvent(env, cfg, store, event, text, inlineKeyboard, roadmaps = []) {
  let sent = await broadcast(env, cfg, text, inlineKeyboard);
  const items = await store.subscribers();
  for (const sub of recipients(items, interestTags(event, roadmaps), event.id)) {
    const adapter = cfg.adapters.find((a) => a.name === sub.adapter);
    if (!adapter) continue;
    if (await sendMessage(adapter.name, adapter.token, sub.chat_id, text, inlineKeyboard)) {
      sent += 1;
    }
  }
  return sent;
}

async function reply(incoming, text, inlineKeyboard, env, cfg, options = {}) {
  const adapter = cfg.adapters.find((a) => a.name === incoming.adapter);
  if (!adapter) return false;
  // Menu navigation edits the message that owns the tapped button, so the chat
  // stays clean (GramIO UX pattern: edit in place, new messages only for news).
  if (options.edit && incoming.callbackMessageId) {
    const edited = await editMessage(adapter.name, adapter.token, incoming.chatId,
      incoming.callbackMessageId, text, inlineKeyboard);
    if (edited) return true;
  }
  return sendMessage(adapter.name, adapter.token, incoming.chatId, text, inlineKeyboard);
}

async function answerCallback(incoming, env, cfg, text = "دریافت شد") {
  const adapter = cfg.adapters.find((a) => a.name === incoming.adapter);
  if (!adapter || !incoming.callbackId) return;
  await callBotApi(adapter.name, adapter.token, "answerCallbackQuery", {
    callback_query_id: incoming.callbackId, text,
  });
}

// --- commands ----------------------------------------------------------------

async function handleCommand(incoming, text, events, env, cfg, store, options = {}) {
  const parts = text.trim().split(/\s+/);
  const command = (parts[0] || "").split("@")[0].toLowerCase();
  const send = (body, keyboard) => reply(incoming, body, keyboard, env, cfg, options);

  switch (command) {
    case "/start": {
      const payload = (parts[1] || "").trim();
      if (payload) {
        const mapped = START_LINKS.get(payload.toLowerCase());
        if (mapped) return handleCommand(incoming, mapped, events, env, cfg, store, options);
        if (payload.toLowerCase().startsWith("ev_")) {
          const event = events.find((e) => `ev_${e.id}` === payload);
          if (event) return send(detailedEventText(event), eventActionKeyboard(event));
        }
      }
      return send(START, mainMenuKeyboard(cfg));
    }
    case "/help":
    case "/help@":
      return send(HELP, mainMenuKeyboard(cfg));
    case "/events": {
      const list = upcoming(events, { days: cfg.digestDays, limit: 20 });
      return send(formatDigest(list, cfg.digestDays),
        eventKeyboard(list, cfg.webAppUrl, { home: true }));
    }
    case "/next": {
      const list = upcoming(events, { days: 3650, limit: 1 });
      return send(list.length ? detailedEventText(list[0])
        : "رویداد بعدی ثبت نشده است.", list.length ? eventActionKeyboard(list[0]) : [homeRow()]);
    }
    case "/calendar":
      return send(cfg.webAppUrl
        ? "تقویم ریسپانسیو را باز کنید:"
        : "WEB_APP_URL تنظیم نشده است. تقویم روی هاست ثابت قابل استفاده است.",
      cfg.webAppUrl
        ? [[keyboardButton("📅 باز کردن تقویم", cfg.webAppUrl)], homeRow()]
        : [homeRow()]);
    case "/ics":
      if (!cfg.icsUrl) {
        return send("آدرس فید تقویم تنظیم نشده است. ادمین باید CALENDAR_ICS_URL را تنظیم کند.",
          [homeRow()]);
      }
      return send(`📆 اشتراک در تقویم انجمن\n\n${cfg.icsUrl}\n\n`
        + "این لینک را یک‌بار در Google Calendar یا تقویم آیفون باز کنید "
        + "(Add calendar → From URL). یادآورها از خود تقویم گوشی می‌آیند، نه از این ربات.",
      [[{ text: "📋 کپی لینک تقویم", copy_text: { text: cfg.icsUrl } }],
        [{ text: "📆 باز کردن فید تقویم", url: cfg.icsUrl }], homeRow()]);
    case "/ping":
      return send(`🏓 سالم است — ${faNumber(events.length)} رویداد بارگذاری شده.`);
    case "/status": {
      const runs = await store.runs();
      const lines = [
        "🤖 وضعیت ربات — Cloudflare Workers",
        `پیامرسانها: ${cfg.adapters.map((a) => a.name).join(", ") || "(هیچ)"}`,
        `رویدادها: ${faNumber(events.length)}`,
        `مشترکها: ${faNumber(Object.keys(await store.subscribers()).length)}`,
      ];
      if (runs.digest) lines.push(`آخرین خلاصه: ${runs.digest}`);
      if (runs.reminders) lines.push(`آخرین یادآوری: ${runs.reminders}`);
      return send(lines.join("\n"), [homeRow()]);
    }
    case "/programs": {
      const catalogue = await loadCatalogue(env);
      const items = catalogue.roadmaps.map((roadmap) => `• ${roadmap.title}`
        + `${roadmap.category ? ` — ${roadmap.category}` : ""}${roadmap.url ? ` — ${roadmap.url}` : ""}`);
      if (!items.length) return send("مسیری در درگاه ثبت نشده است.", [homeRow()]);
      let body = ["🧭 مسیرهای یادگیری درگاه:", ...items].join("\n");
      if (body.length > 4000) body = `${body.slice(0, 3980)}\n…`;
      return send(body, [[
        { text: "🔔 دنبال کردن موضوع‌ها", callback_data: "top:roadmaps", style: "primary" },
      ], homeRow()]);
    }
    case "/bootcamps": {
      const catalogue = await loadCatalogue(env);
      if (!catalogue.bootcamps.length) return send("بوت‌کمپی ثبت نشده است.", [homeRow()]);
      const lines = catalogue.bootcamps.map((bootcamp) => `• ${bootcamp.code} — ${bootcamp.title}`
        + `${bootcamp.kind ? ` (${bootcamp.kind}${bootcamp.duration ? `، ${bootcamp.duration}` : ""})` : ""}`);
      let body = [`🎓 بوت‌کمپ‌های SACE (${faNumber(catalogue.bootcamps.length)})`, "", ...lines, "",
        "برای دنبال کردن: /topics bootcamps"].join("\n");
      if (body.length > 4000) body = `${body.slice(0, 3980)}\n…`;
      return send(body, [[
        { text: "🔔 دنبال کردن بوت‌کمپ‌ها", callback_data: "top:bootcamps", style: "primary" },
      ], homeRow()]);
    }
    case "/topics": {
      if (parts.length > 1) {
        const raw = parts.slice(1).join(" ").trim();
        const category = TOPIC_ALIASES.get(normalizeLabel(raw)) || TOPIC_ALIASES.get(raw.toLowerCase()) || "";
        if (!category || !TOPIC_CATEGORIES[category]) {
          return send("دسته نامشخص است. یکی از: roadmaps، bootcamps، events", [homeRow()]);
        }
        const catalogue = await loadCatalogue(env);
        const items = catalogue[category] || [];
        if (!items.length) return send(`${TOPIC_CATEGORIES[category].label}\n\nموردی ثبت نشده است.`, [homeRow()]);
        const sub = (await store.subscribers())[`${incoming.adapter}:${incoming.chatId}`];
        const selected = new Set(((sub && sub.tracks) || []).map(normalizeTopic));
        return send(topicCategoryText(category, items), topicCategoryKeyboard(category, items, selected));
      }
      const catalogue = await loadCatalogue(env);
      const overview = [
        "🗂 همه موضوع‌های قابل دنبال کردن", "",
        "این‌ها موضوع‌های پیشنهادی برای «دنبال کردن» هستند، نه رویداد قطعی. "
          + "هر رویداد فقط پس از پذیرش و رزرو زمان در /events نمایش داده می‌شود.", "",
        `🧭 مسیرهای یادگیری: ${faNumber(catalogue.roadmaps.length)}`,
        `🎓 بوت‌کمپ‌ها: ${faNumber(catalogue.bootcamps.length)}`,
        `📣 رویدادهای پیشنهادی: ${faNumber(catalogue.events.length)}`,
      ].join("\n");
      return send(overview, [
        [{ text: `🧭 مسیرهای یادگیری (${faNumber(catalogue.roadmaps.length)})`, callback_data: "top:roadmaps", style: "primary" }],
        [{ text: `🎓 بوت‌کمپ‌ها (${faNumber(catalogue.bootcamps.length)})`, callback_data: "top:bootcamps" }],
        [{ text: `📣 رویدادهای پیشنهادی (${faNumber(catalogue.events.length)})`, callback_data: "top:events" }],
        [{ text: "📋 موضوع‌های من", callback_data: "menu:mytracks" }, { text: "🏠 منوی اصلی", callback_data: "menu:home" }],
      ]);
    }
    case "/subscribe": {
      if (parts.length === 1) {
        return handleCommand(incoming, "/topics", events, env, cfg, store, options);
      }
      const topic = parts.slice(1).join(" ").trim();
      if (!topic) return send("موضوع خالی است.", [homeRow()]);
      const sub = await addTrack(store, incoming, topic);
      const label = topic === WILDCARD ? "همه رویدادها" : topic;
      return send(`✅ افزوده شد: ${label}\n\nموضوع‌های شما: ${sub.tracks.join("، ")}`, [
        [{ text: "🗂 همه موضوع‌ها", callback_data: "menu:topics" }],
        [{ text: "📋 موضوع‌های من", callback_data: "menu:mytracks" },
          { text: "🏠 منوی اصلی", callback_data: "menu:home" }],
      ]);
    }
    case "/unsubscribe": {
      const items = await store.subscribers();
      const key = `${incoming.adapter}:${incoming.chatId}`;
      const sub = items[key];
      if (!sub || (!sub.tracks.length && !sub.events.length)) {
        return send("شما هیچ اشتراکی ندارید.", [homeRow()]);
      }
      const unsubscribeRows = (topics) => {
        const rows = topics.slice(0, 10).map((topic, index) => [{
          text: `✖️ ${topic === WILDCARD ? "همه رویدادها" : topic}`,
          callback_data: callbackData("unsub", topic, index),
        }]);
        rows.push(homeRow());
        return rows;
      };
      if (parts.length === 1) {
        return send("کدام مورد حذف شود؟", unsubscribeRows(sub.tracks));
      }
      const topic = parts.slice(1).join(" ").trim();
      if (!topic) return send("موضوع خالی است.", [homeRow()]);
      sub.tracks = sub.tracks.filter((t) => t !== topic);
      sub.events = sub.events.filter((t) => t !== topic);
      items[key] = sub;
      await store.saveSubscribers(items);
      return send(`حذف شد: ${topic}\n\nباقی‌مانده: ${sub.tracks.join(", ") || "(هیچ)"}`,
        unsubscribeRows(sub.tracks));
    }
    case "/mytracks": {
      const sub = (await store.subscribers())[`${incoming.adapter}:${incoming.chatId}`];
      if (!sub || (!sub.tracks.length && !sub.events.length)) {
        return send("هنوز مشترک چیزی نیستید. /subscribe را بزنید.", [homeRow()]);
      }
      const lines = ["🔔 موضوع‌های شما:", ""];
      for (const topic of sub.tracks) {
        lines.push(`• ${topic === WILDCARD ? "همه رویدادها" : topic}`);
      }
      for (const id of sub.events) {
        const event = events.find((e) => e.id === id);
        lines.push(`• رویداد: ${event ? event.title : id}`);
      }
      return send(lines.join("\n"), [[
        { text: "🔔 افزودن موضوع", callback_data: "menu:subscribe" },
        { text: "✖️ حذف موضوع", callback_data: "menu:unsubscribe" },
      ], homeRow()]);
    }
    case "/stop": {
      const items = await store.subscribers();
      const key = `${incoming.adapter}:${incoming.chatId}`;
      const existed = Boolean(items[key]);
      if (existed) {
        delete items[key];
        await store.saveSubscribers(items);
      }
      return send(existed ? "اشتراک شما حذف شد." : "اشتراکی برای حذف نبود.", [homeRow()]);
    }
    case "/broadcast": {
      if (!incoming.userId || !cfg.adminIds.has(Number(incoming.userId))) {
        return send("فقط ادمینها میتوانند پیام همگانی بفرستند.");
      }
      const body = parts.slice(1).join(" ").trim();
      if (!body) return send("متن خالی است. نمونه: /broadcast سلام به همه");
      const count = await broadcast(env, cfg, body);
      return send(`ارسال به ${faNumber(count)} کانال انجام شد.`);
    }
    default: {
      if (!command.startsWith("/")) {
        const mapped = TEXT_MENU.get(normalizeLabel(text));
        if (mapped) return handleCommand(incoming, mapped, events, env, cfg, store);
      }
      return send(command.startsWith("/")
        ? "دستور نامشخص است. /help را ببینید."
        : "از دکمه‌های منو استفاده کنید یا /help را بفرستید.", [homeRow()]);
    }
  }
}

async function handleCallback(incoming, events, env, cfg, store) {
  await answerCallback(incoming, env, cfg);
  const data = incoming.callbackData || "";
  const send = (text, keyboard, options) => reply(incoming, text, keyboard, env, cfg, options);
  if (data.startsWith("menu:") || data.startsWith("cal:")) {
    const action = data.split(":")[1] || "home";
    const menus = ["events", "next", "subscribe", "unsubscribe", "mytracks",
      "programs", "ics", "calendar", "help", "status", "topics", "bootcamps"];
    if (action === "home") {
      return handleCommand(incoming, "/start", events, env, cfg, store, { edit: true });
    }
    if (menus.includes(action)) {
      return handleCommand(incoming, `/${action}`, events, env, cfg, store, { edit: true });
    }
    return send("درخواست نامشخص.", [homeRow()]);
  }
  if (data.startsWith("ev:")) {
    const event = events.find((e) => e.id === data.slice(3));
    return send(event ? detailedEventText(event) : "این رویداد یافت نشد.",
      event ? eventActionKeyboard(event) : [homeRow()], { edit: true });
  }
  if (data.startsWith("rsvp:")) {
    const parts = data.split(":");
    const choice = parts[1] === "yes" ? "yes" : "no";
    const id = parts.slice(2).join(":");
    const event = events.find((e) => e.id === id);
    if (!event) return send("این رویداد یافت نشد.");
    const voter = `${incoming.adapter}:${incoming.userId || incoming.chatId}`;
    const counts = await store.recordRsvp(event.id, voter, choice);
    return send(`📊 نظرخواهی حضور\n\n${event.title}\n✅ شرکت می‌کنم: ${faNumber(counts.yes)}\n❌ نمی‌توانم: ${faNumber(counts.no)}`, rsvpKeyboard(event));
  }
  if (data.startsWith("snz:")) {
    const parts = data.split(":");
    const minutes = Number(parts[1]);
    const id = parts.slice(2).join(":");
    const event = events.find((e) => e.id === id);
    if (!event || !SNOOZE_MINUTES.includes(minutes)) return send("درخواست نامشخص.");
    const now = Date.now();
    const dueAt = now + minutes * 60000;
    await store.addSnooze({
      id: `${incoming.adapter}:${incoming.chatId}:${event.id}:${dueAt}`,
      adapter: incoming.adapter,
      chat_id: incoming.chatId,
      eventId: event.id,
      dueAt,
      createdAt: now,
    });
    return send(`⏰ یادآوری برای «${event.title}» ${snoozeLabel(minutes)} تنظیم شد.`);
  }
  if (data.startsWith("ack:")) {
    const id = data.slice(4);
    const event = events.find((e) => e.id === id);
    const snoozes = await store.snoozes();
    const remaining = snoozes.filter((item) => !(item.adapter === incoming.adapter
      && item.chat_id === incoming.chatId && item.eventId === id));
    if (remaining.length !== snoozes.length) await store.saveSnoozes(remaining);
    return send(event ? `✅ ثبت شد. یادآوری‌های بعدی «${event.title}» لغو شد.` : "ثبت شد.");
  }
  if (data.startsWith("top:")) {
    return handleCommand(incoming, `/topics ${data.slice(4)}`, events, env, cfg, store, { edit: true });
  }
  if (data.startsWith("sub:")) {
    let topic = data.slice(4);
    const indexed = /^([rbe]):(\d+)$/.exec(topic);
    if (indexed) {
      const category = TOPIC_SHORT[indexed[1]];
      const catalogue = await loadCatalogue(env);
      const item = (catalogue[category] || [])[Number(indexed[2])];
      if (!item) return send("درخواست نامشخص.", [homeRow()]);
      await addTrack(store, incoming, topicLabel(category, item));
      return handleCommand(incoming, `/topics ${category}`, events, env, cfg, store, { edit: true });
    }
    if (/^~\d+$/.test(topic)) {
      const choices = await subscribeChoices(events, env);
      topic = choices[Number(topic.slice(1))] || "";
    }
    if (!topic) return send("درخواست نامشخص.", [homeRow()]);
    return handleCommand(incoming, `/subscribe ${topic}`, events, env, cfg, store, { edit: true });
  }
  if (data.startsWith("unsub:")) {
    let topic = data.slice(6);
    if (/^~\d+$/.test(topic)) {
      const sub = (await store.subscribers())[`${incoming.adapter}:${incoming.chatId}`];
      topic = (sub ? sub.tracks.slice(0, 10) : [])[Number(topic.slice(1))] || "";
    }
    if (!topic) return send("درخواست نامشخص.", [homeRow()]);
    return handleCommand(incoming, `/unsubscribe ${topic}`, events, env, cfg, store, { edit: true });
  }
  return send("درخواست نامشخص.", [homeRow()]);
}

async function handleInline(incoming, events, env, cfg) {
  const adapter = cfg.adapters.find((a) => a.name === incoming.adapter);
  if (!adapter || !incoming.inlineQueryId) return;
  const query = String(incoming.inlineQuery || "").trim().toLocaleLowerCase("fa");
  let list = upcoming(events, { days: 3650, limit: 50 });
  if (query) {
    list = list.filter((event) => [
      event.title, event.kind, topicOf(event), event.location, event.description,
    ].join(" ").toLocaleLowerCase("fa").includes(query));
  }
  const results = list.length
    ? list.slice(0, 10).map((event) => ({
      type: "article",
      id: `ev:${event.id.slice(0, 40)}`,
      title: event.title.slice(0, 60),
      description: `${event.date} · ${event.kind}`.slice(0, 120),
      input_message_content: { message_text: detailedEventText(event) },
      reply_markup: { inline_keyboard: rsvpKeyboard(event) },
    }))
    : [{
      type: "article",
      id: "empty",
      title: "هیچ رویدادی یافت نشد",
      input_message_content: {
        message_text: "هیچ رویدادی با این عبارت یافت نشد. فهرست رویدادها را با /events ببینید.",
      },
    }];
  await callBotApi(adapter.name, adapter.token, "answerInlineQuery", {
    inline_query_id: incoming.inlineQueryId,
    results,
    cache_time: 0,
    is_personal: true,
  });
}

/** One inbound update, from either messenger, end to end. */
export async function handleUpdate(update, adapterName, env, store) {
  const cfg = configOf(env);
  const incoming = parseUpdate(adapterName, update);
  if (!incoming) return { ignored: true };
  const events = await eventsFor(env, store);
  if (incoming.isInline) {
    await handleInline(incoming, events, env, cfg);
  } else if (incoming.isCallback) {
    await handleCallback(incoming, events, env, cfg, store);
  } else if (incoming.webAppData) {
    let payload = {};
    try { payload = JSON.parse(incoming.webAppData); } catch { payload = {}; }
    if (payload.action === "events") {
      await handleCommand(incoming, "/events", events, env, cfg, store);
    } else {
      const name = String(payload.name || "").trim();
      await reply(incoming, `${name ? `سلام ${name} 👋\n` : ""}`
        + "دادههای مینیاپ دریافت شد. از /events استفاده کنید.", undefined, env, cfg);
    }
  } else if (incoming.text) {
    await handleCommand(incoming, incoming.text, events, env, cfg, store);
  }
  return { ok: true };
}

// --- scheduled jobs ----------------------------------------------------------

export async function runDigest(env, store, now = Date.now()) {
  const cfg = configOf(env);
  const events = await eventsFor(env, store, now);
  const list = upcoming(events, { now, days: cfg.digestDays, limit: 20 });
  const sent = await broadcast(env, cfg, formatDigest(list, cfg.digestDays),
    eventKeyboard(list, cfg.webAppUrl));
  await store.markRun("digest", now);
  return { events: list.length, sent };
}

export async function runReminders(env, store, now = Date.now()) {
  const cfg = configOf(env);
  const events = await eventsFor(env, store, now);
  const roadmaps = await roadmapsFor(env, now);
  const due = dueReminders(events, {
    now, leads: cfg.reminderMinutes, windowMinutes: cfg.reminderWindow,
  });
  const state = await store.load("reminders", { sent: [] });
  const sentBefore = new Set(Array.isArray(state.sent) ? state.sent : []);
  const fresh = due.filter(({ event, lead }) => !sentBefore.has(reminderKey(event, lead)));
  for (const { event, lead } of fresh) sentBefore.add(reminderKey(event, lead));
  state.sent = [...sentBefore].slice(-2000);
  // Persist the dedupe lock before sending: a retry must not double-notify.
  await store.save("reminders", state);

  let sent = 0;
  for (const { event, lead } of fresh) {
    sent += await notifyEvent(env, cfg, store, event, formatReminder(event, lead),
      snoozeKeyboard(event), roadmaps);
  }

  // Per-chat snoozes queued from reminder buttons. Persist removal before send
  // so a retry cannot deliver the same snooze twice.
  const snoozes = await store.snoozes();
  const dueSnoozes = snoozes.filter((item) => Number(item.dueAt) <= now);
  let snoozeSent = 0;
  if (dueSnoozes.length) {
    await store.saveSnoozes(snoozes.filter((item) => Number(item.dueAt) > now));
    for (const item of dueSnoozes) {
      const event = events.find((e) => e.id === item.eventId);
      const adapter = cfg.adapters.find((a) => a.name === item.adapter);
      if (!event || !adapter) continue;
      if (await sendMessage(adapter.name, adapter.token, item.chat_id,
        `⏰ یادآوری (زمان انتخابی شما)\n\n${detailedEventText(event)}`, snoozeKeyboard(event))) {
        snoozeSent += 1;
      }
    }
  }
  if (fresh.length || dueSnoozes.length) await store.markRun("reminders", now);
  return { due: due.length, fresh: fresh.length, sent, snoozed: dueSnoozes.length, snoozeSent };
}

/**
 * "Planned this month" notices: read the association calendar's proposed slots
 * and tell subscribers whose roadmap/topic matches — before an event banner
 * exists. A proposal stays a proposal in the wording; nothing here promotes a
 * `date: null` slot into a confirmed event.
 */
export async function runPlanWatch(env, store, now = Date.now()) {
  const cfg = configOf(env);
  const items = await store.subscribers();
  if (!Object.keys(items).length) return { skipped: true, reason: "no subscribers" };
  const document = await fetchJsonCached(cfg.calendarSource, now);
  const sourceEvents = document && Array.isArray(document.events) ? document.events : [];
  const here = localParts(now);
  const month = `${here.year}-${String(here.month).padStart(2, "0")}`;
  const roadmaps = await roadmapsFor(env, now);
  const state = await store.load("proposals", { sent: [] });
  const seen = new Set(Array.isArray(state.sent) ? state.sent : []);
  let sent = 0;
  let matched = 0;

  for (const item of sourceEvents) {
    if (!item || typeof item !== "object") continue;
    const slots = Array.isArray(item.proposed_slots) ? item.proposed_slots : [];
    for (const slot of slots) {
      if (!slot || typeof slot !== "object") continue;
      const gregorian = String(slot.gregorian || "");
      if (!gregorian.startsWith(month)) continue;
      const signature = [
        String(item.id || ""), gregorian, String(slot.start_local || ""), String(slot.note || ""),
      ].join(":");
      if (seen.has(signature)) continue;

      const proposal = {
        id: String(item.id || ""),
        title: String(item.title || ""),
        kind: String(item.kind || ""),
        track: String(item.track || ""),
        location: "",
        url: "",
        description: String(slot.note || ""),
      };
      const audience = recipients(items, interestTags(proposal, roadmaps), proposal.id);
      if (!audience.length) continue; // targeted only: no banner, no megaphone

      const when = `${String(slot.jalali || gregorian)}${slot.start_local ? " — " + String(slot.start_local) : ""}`;
      const text = [
        "📣 برنامهٔ پیشنهادی این ماه",
        "",
        proposal.title,
        `🗓 تاریخ پیشنهادی: ${when}`,
        slot.note ? String(slot.note) : "",
        "",
        "پیشنهاد است، نه تاریخ قطعی؛ تاریخ نهایی پس از تأیید اعلام میشود.",
      ].filter(Boolean).join("\n");
      for (const sub of audience) {
        const adapter = cfg.adapters.find((a) => a.name === sub.adapter);
        if (!adapter) continue;
        if (await sendMessage(adapter.name, adapter.token, sub.chat_id, text)) sent += 1;
      }
      seen.add(signature);
      matched += 1;
    }
  }
  state.sent = [...seen].slice(-500);
  if (matched) await store.save("proposals", state);
  return { plans: sourceEvents.length, matched, sent };
}

/** Admin broadcast: announce channels + every subscriber, deduped by chat. */
async function adminBroadcast(env, payload) {
  const cfg = configOf(env);
  const store = new Store(env.SACE_BOT_KV);
  const text = String(payload.text || "").trim();
  const targets = new Map();
  const channelKeys = new Set();
  const subscriberKeys = new Set();
  if (payload.channels !== false) {
    for (const adapter of cfg.adapters) {
      if (!adapter.chatId) continue;
      const key = `${adapter.name}:${adapter.chatId}`;
      targets.set(key, { name: adapter.name, token: adapter.token, chatId: adapter.chatId });
      channelKeys.add(key);
    }
  }
  if (payload.subscribers !== false) {
    const items = await store.subscribers();
    for (const sub of Object.values(items)) {
      const adapter = cfg.adapters.find((a) => a.name === sub.adapter);
      if (!adapter) continue;
      const key = `${adapter.name}:${sub.chat_id}`;
      if (targets.has(key)) continue;
      targets.set(key, { name: adapter.name, token: adapter.token, chatId: sub.chat_id });
      subscriberKeys.add(key);
    }
  }
  let sentChannels = 0;
  let sentSubscribers = 0;
  for (const [key, target] of targets) {
    if (!(await sendMessage(target.name, target.token, target.chatId, text))) continue;
    if (channelKeys.has(key)) sentChannels += 1;
    else if (subscriberKeys.has(key)) sentSubscribers += 1;
  }
  return { sentChannels, sentSubscribers, total: sentChannels + sentSubscribers };
}

// --- Worker entrypoint -------------------------------------------------------

async function webhook(request, env, ctx, name) {
  const cfg = configOf(env);
  // Fail closed: no configured secret means no open webhook, full stop.
  if (!cfg.secret) return json({ ok: false, error: "webhook_secret_missing" }, 503);
  const supplied = request.headers.get("x-bot-secret")
    || new URL(request.url).searchParams.get("secret")
    || request.headers.get("x-telegram-bot-api-secret-token")
    || "";
  if (!(await secureEqual(supplied, cfg.secret))) return json({ ok: false }, 401);
  if (!cfg.adapters.some((adapter) => adapter.name === name)) {
    return json({ ok: false, error: "adapter_unavailable" }, 404);
  }
  let update;
  try {
    update = await request.json();
  } catch {
    return json({ ok: false }, 400);
  }
  try {
    const result = await handleUpdate(update, name, env, new Store(env.SACE_BOT_KV));
    return json({ ok: true, result });
  } catch (error) {
    console.error(`update failed: ${error}`);
    return json({ ok: false, error: "update_failed" }, 500);
  }
}

export function createBot(messenger = "") {
  const fixed = String(messenger || "").trim().toLowerCase();
  const withMessenger = (env) => (fixed && !first((env || {}).MESSENGER) ? { ...(env || {}), MESSENGER: fixed } : (env || {}));
  return {
  async fetch(request, env, ctx) {
    env = withMessenger(env);
    const url = new URL(request.url);
    const route = url.pathname.replace(/\/+$/, "") || "/";

    if (route === "/" || route === "/health") {
      const cfg = configOf(env);
      return json({
        ok: true,
        service: "sace-bot",
        messenger: cfg.adapters[0]?.name || fixed || "",
        adapters: cfg.adapters.map((a) => a.name),
        webhook: cfg.secret ? "configured" : "closed",
        crons: [CRON.tick],
      });
    }
    if (route === "/admin" || route === "/admin/api" || route.startsWith("/admin/api/")) {
      if (route !== "/admin" && !env.SACE_BOT_KV) {
        return json({ ok: false, error: "kv_missing" }, 503);
      }
      return adminRoute(request, env, url, {
        cfg: configOf(env),
        store: env.SACE_BOT_KV ? new Store(env.SACE_BOT_KV) : null,
        loadFeed: (now) => loadEventsFromEnv(env, now),
        loadEvents: (now) => eventsFor(env, new Store(env.SACE_BOT_KV), now),
        broadcast: (payload) => adminBroadcast(env, payload),
        roadmaps: () => roadmapsFor(env),
      });
    }
    if (route === "/calendar.ics" && request.method === "GET") {
      try {
        const response = await fetch(configOf(env).icsUrl, {
          headers: { accept: "text/calendar" }, signal: AbortSignal.timeout(10000),
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return new Response(await response.text(), {
          headers: {
            "content-type": "text/calendar; charset=utf-8",
            "content-disposition": 'inline; filename="sace.ics"',
            "cache-control": "public, max-age=300",
          },
        });
      } catch (error) {
        return json({ ok: false, error: `calendar feed unavailable: ${error.message}` }, 502);
      }
    }
    if ((route === "/webhook" || route.startsWith("/webhook/")) && request.method === "POST") {
      const name = route === "/webhook"
        ? (configOf(env).adapters[0]?.name || fixed || "bale")
        : route.slice("/webhook/".length);
      return webhook(request, env, ctx, name);
    }
    return json({ ok: false, error: `unknown route ${route}` }, 404);
  },

  /**
   * One cron trigger (Cloudflare Free allows 5 per account): every 10 minutes
   * the tick runs reminders + plan watch, and sends the daily digest once when
   * the UTC hour is 06 (09:30 Tehran). The 0 6 expression is still accepted
   * when a paid account gives each job its own trigger.
   */
  async scheduled(controller, env, ctx) {
    env = withMessenger(env);
    const cron = String(controller && controller.cron || "");
    const store = new Store(env.SACE_BOT_KV);
    const job = (async () => {
      if (cron === CRON.tick || cron === CRON.digest) {
        const now = Date.now();
        const reminders = await runReminders(env, store, now);
        const plans = await runPlanWatch(env, store, now);
        let digest = null;
        const utcDay = new Date(now).toISOString().slice(0, 10);
        const runs = await store.runs();
        const lastDigestDay = String(runs.digest || "").slice(0, 10);
        const due = cron === CRON.digest
          || (new Date(now).getUTCHours() === 6 && lastDigestDay !== utcDay);
        if (due) digest = await runDigest(env, store, now);
        return { ...reminders, plans, ...(digest ? { digest } : {}) };
      }
      return { skipped: true, cron };
    })();
    if (ctx && typeof ctx.waitUntil === "function") {
      ctx.waitUntil(job.then((result) => console.log(`cron ${cron}: ${JSON.stringify(result)}`))
        .catch((error) => console.error(`cron ${cron} failed: ${error}`)));
      return;
    }
    await job;
  },
  };
}

export default createBot();
