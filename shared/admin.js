/**
 * Admin web UI + JSON API on the same Cloudflare Worker as the bot.
 *
 * Auth is a single operator token in the Worker secret ADMIN_TOKEN. It is
 * checked fail-closed: no token configured → 503, wrong/missing bearer → 401.
 * The HTML page contains no data and no secret; it asks for the token once and
 * keeps it in sessionStorage, sending it as `Authorization: Bearer …`.
 *
 * Every mutation is stored in the SACE_BOT_KV namespace:
 *  - bot:admin-events → manager-created events + deleted feed ids (tombstones)
 *  - bot:subscribers / bot:rsvps / bot:snoozes → read-only views for the manager
 */

const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};

const json = (body, status = 200) => new Response(JSON.stringify(body, null, 2), {
  status,
  headers: JSON_HEADERS,
});

const first = (value, fallback = "") => String(value ?? "").trim() || fallback;

/** Compare two strings without leaking length/timing through ===. */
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

async function checkAuth(request, env) {
  const configured = first(env.ADMIN_TOKEN);
  if (!configured) return { ok: false, status: 503, error: "admin_token_missing" };
  const header = request.headers.get("authorization") || "";
  const bearer = /^Bearer\s+(.+)$/i.exec(header.trim());
  const supplied = (bearer ? bearer[1] : "") || request.headers.get("x-admin-token") || "";
  if (!(await secureEqual(supplied.trim(), configured))) {
    return { ok: false, status: 401, error: "unauthorized" };
  }
  return { ok: true };
}

function cleanUrl(value) {
  const raw = String(value ?? "").trim();
  if (!raw) return "";
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    return parsed.toString().slice(0, 500);
  } catch {
    return "";
  }
}

/**
 * Validate a manager-submitted event. Returns { event } or { error }.
 * Dates are Tehran wall-clock (same convention as web/events.json).
 */
export function validateEvent(input) {
  if (!input || typeof input !== "object") return { error: "invalid_body" };
  const title = first(input.title).slice(0, 200);
  if (!title) return { error: "title_required" };
  const date = first(input.date);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return { error: "date_must_be_yyyy_mm_dd" };
  const parsedDate = new Date(`${date}T00:00:00Z`);
  if (Number.isNaN(parsedDate.getTime()) || parsedDate.toISOString().slice(0, 10) !== date) {
    return { error: "invalid_date" };
  }
  const validClock = (value) => /^([01]\d|2[0-3]):[0-5]\d$/.test(value);
  const time = first(input.time, "00:00");
  if (!validClock(time)) return { error: "time_must_be_hh_mm" };
  const end = first(input.end);
  if (end && !validClock(end)) return { error: "end_must_be_hh_mm" };
  const rawId = first(input.id).toLowerCase().replace(/[^a-z0-9-]+/g, "-")
    .replace(/^-+|-+$/g, "").slice(0, 60);
  const id = rawId || `local-${Date.now().toString(36)}`;
  const status = first(input.status, "confirmed");
  return {
    event: {
      id,
      title,
      date,
      time,
      end,
      kind: first(input.kind, "رویداد").slice(0, 60),
      track: first(input.track).slice(0, 80),
      location: first(input.location).slice(0, 200),
      url: cleanUrl(input.url),
      description: first(input.description).slice(0, 2000),
      status: status === "proposed" ? "proposed" : "confirmed",
    },
  };
}

async function readJson(request) {
  const type = request.headers.get("content-type") || "";
  if (!type.toLowerCase().includes("application/json")) return { error: "content_type_must_be_json" };
  const body = await request.text();
  if (body.length > 65536) return { error: "body_too_large" };
  try {
    const value = JSON.parse(body);
    return value && typeof value === "object" ? { value } : { error: "invalid_json" };
  } catch {
    return { error: "invalid_json" };
  }
}

function publicEvent(event, { feedIds, localIds, rsvps }) {
  let source = "feed";
  if (localIds.has(event.id)) source = feedIds.has(event.id) ? "override" : "local";
  return {
    id: event.id,
    title: event.title,
    date: event.date,
    time: event.time,
    end: event.end,
    kind: event.kind,
    track: event.track,
    location: event.location,
    url: event.url,
    description: event.description,
    status: event.status,
    source,
    rsvp: rsvps[event.id] || { yes: 0, no: 0 },
  };
}

/**
 * Handle /admin and /admin/api/*. `deps` comes from index.js so this module
 * never imports the worker entrypoint (no circular import):
 *   { cfg, store, loadFeed(now), loadEvents(now), broadcast(payload), roadmaps() }
 */
export async function adminRoute(request, env, url, deps) {
  const path = url.pathname.replace(/\/+$/, "") || "/";

  if (path === "/admin") {
    return new Response(adminPage(), {
      headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
        "x-frame-options": "DENY",
        "referrer-policy": "no-referrer",
        "content-security-policy": [
          "default-src 'self'",
          "script-src 'self' 'unsafe-inline'",
          "style-src 'self' 'unsafe-inline'",
          "connect-src 'self'",
          "img-src 'self' data:",
          "frame-ancestors 'none'",
          "base-uri 'none'",
          "form-action 'none'",
        ].join("; "),
      },
    });
  }

  if (!path.startsWith("/admin/api")) return json({ ok: false, error: "not_found" }, 404);

  const auth = await checkAuth(request, env);
  if (!auth.ok) return json({ ok: false, error: auth.error }, auth.status);

  const method = request.method.toUpperCase();
  const sub = path.slice("/admin/api".length).replace(/^\/+/, "");
  const { cfg, store } = deps;

  if (sub === "overview" && method === "GET") {
    const [events, feed, subscribers, rsvps, snoozes, adminState, runs, roadmaps] =
      await Promise.all([
        deps.loadEvents(), deps.loadFeed(), store.subscribers(),
        store.rsvpCounts(), store.snoozes(), store.adminEvents(),
        store.runs(), deps.roadmaps(),
      ]);
    return json({
      ok: true,
      events: events.length,
      feedEvents: feed.length,
      localEvents: adminState.events.length,
      deletedFeedEvents: adminState.deleted.length,
      subscribers: Object.keys(subscribers).length,
      rsvpVotes: Object.values(rsvps).reduce((sum, r) => sum + r.yes + r.no, 0),
      pendingSnoozes: snoozes.filter((s) => Number(s.dueAt) > Date.now()).length,
      roadmaps: roadmaps.length,
      runs,
      flags: {
        adapters: cfg.adapters.map((a) => a.name),
        webhookConfigured: Boolean(cfg.secret),
        adminTokenConfigured: true,
        announceChannelConfigured: cfg.adapters.some((a) => a.chatId),
        webAppConfigured: Boolean(cfg.webAppUrl),
        adminIdsCount: cfg.adminIds.size,
      },
      sources: {
        events: cfg.eventsUrl,
        hub: cfg.hubUrl,
        hubPages: cfg.hubPagesUrl,
        calendar: cfg.calendarSource,
        ics: cfg.icsUrl,
      },
    });
  }

  if (sub === "events" && method === "GET") {
    const [events, feed, adminState, rsvps] = await Promise.all([
      deps.loadEvents(), deps.loadFeed(), store.adminEvents(), store.rsvpCounts(),
    ]);
    const feedIds = new Set(feed.map((e) => e.id));
    const localIds = new Set(adminState.events.map((e) => String(e.id || "")));
    return json({
      ok: true,
      feedCount: feed.length,
      deleted: adminState.deleted,
      events: events.map((event) => publicEvent(event, { feedIds, localIds, rsvps })),
    });
  }

  if (sub === "events" && method === "POST") {
    const parsed = await readJson(request);
    if (parsed.error) return json({ ok: false, error: parsed.error }, 400);
    const checked = validateEvent(parsed.value);
    if (checked.error) return json({ ok: false, error: checked.error }, 400);
    const state = await store.adminEvents();
    const event = checked.event;
    const index = state.events.findIndex((item) => String(item.id) === event.id);
    if (index >= 0) state.events[index] = event;
    else state.events.push(event);
    state.deleted = state.deleted.filter((id) => id !== event.id);
    await store.saveAdminEvents(state);
    return json({ ok: true, event }, index >= 0 ? 200 : 201);
  }

  const eventMatch = /^events\/(.+)$/.exec(sub);
  if (eventMatch && method === "DELETE") {
    const id = decodeURIComponent(eventMatch[1]);
    const state = await store.adminEvents();
    const wasLocal = state.events.some((item) => String(item.id) === id);
    state.events = state.events.filter((item) => String(item.id) !== id);
    const feed = await deps.loadFeed();
    const isFeed = feed.some((item) => item.id === id);
    if (isFeed && !state.deleted.includes(id)) state.deleted.push(id);
    await store.saveAdminEvents(state);
    return json({ ok: true, id, removed: isFeed ? "feed_tombstone" : (wasLocal ? "local" : "none") });
  }

  if (sub === "subscribers" && method === "GET") {
    const items = await store.subscribers();
    return json({
      ok: true,
      subscribers: Object.entries(items).map(([key, sub]) => ({ key, ...sub })),
    });
  }

  const subMatch = /^subscribers\/(.+)$/.exec(sub);
  if (subMatch && method === "DELETE") {
    const key = decodeURIComponent(subMatch[1]);
    const items = await store.subscribers();
    if (!(key in items)) return json({ ok: false, error: "not_found" }, 404);
    delete items[key];
    await store.saveSubscribers(items);
    return json({ ok: true, removed: key, remaining: Object.keys(items).length });
  }

  if (sub === "broadcast" && method === "POST") {
    const parsed = await readJson(request);
    if (parsed.error) return json({ ok: false, error: parsed.error }, 400);
    const text = first(parsed.value.text);
    if (!text) return json({ ok: false, error: "text_required" }, 400);
    if (text.length > 4000) return json({ ok: false, error: "text_too_long_max_4000" }, 400);
    if (parsed.value.channels === false && parsed.value.subscribers === false) {
      return json({ ok: false, error: "no_audience_selected" }, 400);
    }
    const result = await deps.broadcast({
      text,
      channels: parsed.value.channels !== false,
      subscribers: parsed.value.subscribers !== false,
    });
    return json({ ok: true, ...result });
  }

  return json({ ok: false, error: `unknown_admin_route ${method} /admin/api/${sub}` }, 404);
}

/** Self-contained page: no CDN, no external font, no embedded secrets or data. */
export function adminPage() {
  return `<!doctype html>
<html lang="en" dir="ltr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>SACE Bot Admin</title>
<style>
:root{--bg:#0b1020;--panel:#131a2e;--line:#24304f;--text:#e8edf8;--muted:#93a0be;--accent:#4f8cff;--ok:#35c98a;--bad:#ff6470;--warn:#ffc65c;--radius:12px}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--accent)}.wrap{max-width:1120px;margin:0 auto;padding:20px}
.login{max-width:420px;margin:12vh auto;background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:26px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:0 0 12px}.muted{color:var(--muted)}.small{font-size:12px}
input,textarea,select,button{font:inherit;color:var(--text);background:#0d1426;border:1px solid var(--line);border-radius:8px;padding:9px 11px;width:100%}
textarea{min-height:120px;resize:vertical}button{cursor:pointer;background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
button.ghost{background:transparent;color:var(--text);border-color:var(--line)}button.danger{background:transparent;border-color:#5b2530;color:var(--bad)}
button:disabled{opacity:.5;cursor:not-allowed}label{display:block;font-size:12px;color:var(--muted);margin:0 0 5px}
.row{display:flex;gap:10px;align-items:center}.row>*{flex:1}.row .shrink{flex:0 0 auto}
header{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:16px}
nav{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px}nav button{width:auto;background:transparent;color:var(--muted);border-color:transparent;padding:8px 12px}
nav button.on{background:var(--panel);color:var(--text);border-color:var(--line)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:16px;margin-bottom:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.stat{background:#0d1426;border:1px solid var(--line);border-radius:10px;padding:11px}.stat b{display:block;font-size:22px}.stat span{color:var(--muted);font-size:12px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:8px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-size:12px;font-weight:600}tr:last-child td{border-bottom:0}
.tag{display:inline-block;font-size:11px;padding:2px 7px;border-radius:99px;border:1px solid var(--line);color:var(--muted)}
.tag.local{color:var(--warn);border-color:#5c4a25}.tag.override{color:var(--accent);border-color:#26406f}
.msg{margin-top:10px;font-size:13px}.msg.err{color:var(--bad)}.msg.ok{color:var(--ok)}
.hidden{display:none!important}code{font-size:12px;color:var(--muted);word-break:break-all}
.tablewrap{overflow-x:auto}@media(max-width:700px){.row{flex-direction:column;align-items:stretch}.wrap{padding:12px}}
</style>
</head>
<body>
<div class="wrap">
  <section id="loginView" class="login">
    <h1>SACE Bot Admin</h1>
    <p class="muted small">Enter the Worker secret <code>ADMIN_TOKEN</code>. It stays in this browser tab only.</p>
    <label for="token">Admin token</label>
    <input id="token" type="password" autocomplete="off" spellcheck="false">
    <div class="row" style="margin-top:12px">
      <button id="loginBtn">Sign in</button>
      <button id="clearBtn" class="ghost">Clear</button>
    </div>
    <div id="loginMsg" class="msg err"></div>
  </section>

  <main id="appView" class="hidden">
    <header>
      <div><h1>SACE Bot Admin</h1><div class="muted small">Manage events, subscribers, RSVPs and broadcasts.</div></div>
      <div class="row shrink" style="flex:0 0 auto">
        <button id="refreshBtn" class="ghost" style="width:auto">Refresh</button>
        <button id="logoutBtn" class="ghost" style="width:auto">Sign out</button>
      </div>
    </header>
    <nav>
      <button data-tab="overview" class="on">Overview</button>
      <button data-tab="events">Events</button>
      <button data-tab="subscribers">Subscribers</button>
      <button data-tab="broadcast">Broadcast</button>
    </nav>
    <div id="globalMsg" class="msg"></div>

    <section id="tab-overview">
      <div class="card"><h2>Status</h2><div id="stats" class="grid"></div></div>
      <div class="card"><h2>Sources (loaded from GitHub)</h2><div id="sources" class="small"></div></div>
      <div class="card"><h2>Works</h2><div id="flags" class="small"></div></div>
    </section>

    <section id="tab-events" class="hidden">
      <div class="card">
        <div class="row shrink" style="justify-content:space-between;margin-bottom:10px">
          <h2 style="margin:0">Events <span id="eventCount" class="muted small"></span></h2>
          <button id="newEventBtn" style="width:auto">+ New event</button>
        </div>
        <div id="eventForm" class="card hidden" style="background:#0d1426">
          <h2 id="eventFormTitle">New event</h2>
          <div class="row">
            <div><label for="f-id">ID (slug, optional)</label><input id="f-id" placeholder="local-talk"></div>
            <div><label for="f-title">Title *</label><input id="f-title"></div>
          </div>
          <div class="row" style="margin-top:10px">
            <div><label for="f-date">Date (YYYY-MM-DD) *</label><input id="f-date" type="date"></div>
            <div><label for="f-time">Start (HH:MM)</label><input id="f-time" placeholder="18:00"></div>
            <div><label for="f-end">End (HH:MM)</label><input id="f-end" placeholder="20:00"></div>
          </div>
          <div class="row" style="margin-top:10px">
            <div><label for="f-kind">Kind</label><input id="f-kind" placeholder="کارگاه"></div>
            <div><label for="f-track">Topic / track</label><input id="f-track" placeholder="AI"></div>
            <div><label for="f-location">Location</label><input id="f-location"></div>
          </div>
          <div style="margin-top:10px"><label for="f-url">URL (https://...)</label><input id="f-url"></div>
          <div style="margin-top:10px"><label for="f-description">Description</label><textarea id="f-description"></textarea></div>
          <div class="row" style="margin-top:12px">
            <button id="saveEventBtn">Save event</button>
            <button id="cancelEventBtn" class="ghost">Cancel</button>
          </div>
        </div>
        <div class="tablewrap"><table>
          <thead><tr><th>Title</th><th>When</th><th>Topic</th><th>Source</th><th>RSVP</th><th></th></tr></thead>
          <tbody id="eventRows"></tbody>
        </table></div>
      </div>
    </section>

    <section id="tab-subscribers" class="hidden">
      <div class="card"><h2>Subscribers <span id="subCount" class="muted small"></span></h2>
        <div class="tablewrap"><table>
          <thead><tr><th>Messenger</th><th>Chat</th><th>Name</th><th>Topics</th><th>Joined</th><th></th></tr></thead>
          <tbody id="subRows"></tbody>
        </table></div>
      </div>
    </section>

    <section id="tab-broadcast" class="hidden">
      <div class="card"><h2>Broadcast message</h2>
        <p class="muted small">Sends a plain text message through every configured messenger. Use with care.</p>
        <label for="b-text">Message *</label><textarea id="b-text" maxlength="4000"></textarea>
        <div class="row" style="margin-top:10px">
          <label class="row" style="gap:6px;margin:0"><input id="b-channels" type="checkbox" checked style="width:auto"> Announce channels</label>
          <label class="row" style="gap:6px;margin:0"><input id="b-subs" type="checkbox" checked style="width:auto"> Subscribers</label>
        </div>
        <div style="margin-top:12px"><button id="b-send">Send broadcast</button></div>
        <div id="b-msg" class="msg"></div>
      </div>
    </section>
  </main>
</div>
<script>
(function(){
  var KEY = "saceAdminToken";
  var token = sessionStorage.getItem(KEY) || "";
  var events = [];
  var editingId = null;
  var $ = function(id){ return document.getElementById(id); };
  function esc(v){ return String(v == null ? "" : v).replace(/[&<>"']/g, function(c){ return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]; }); }
  function msg(el, text, ok){ el.textContent = text || ""; el.className = "msg " + (ok ? "ok" : "err"); }
  async function api(path, opts){
    opts = opts || {};
    var headers = Object.assign({ "Authorization": "Bearer " + token }, opts.headers || {});
    if (opts.body) headers["Content-Type"] = "application/json";
    var res = await fetch("/admin/api/" + path, { method: opts.method || "GET", headers: headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
    var data = {};
    try { data = await res.json(); } catch (e) { data = { ok: false, error: "bad_response" }; }
    if (res.status === 401 || res.status === 503) { showLogin(res.status === 503 ? "ADMIN_TOKEN is not configured on the Worker." : "Wrong token. Try again."); throw new Error("unauthorized"); }
    if (!res.ok || data.ok === false) throw new Error(data.error || ("HTTP " + res.status));
    return data;
  }
  function showLogin(text){
    token = ""; sessionStorage.removeItem(KEY);
    $("appView").classList.add("hidden"); $("loginView").classList.remove("hidden");
    if (text) msg($("loginMsg"), text, false);
  }
  function showApp(){
    $("loginView").classList.add("hidden"); $("appView").classList.remove("hidden");
    loadAll();
  }
  async function loadAll(){
    try {
      await Promise.all([loadOverview(), loadEvents(), loadSubscribers()]);
    } catch (e) { msg($("globalMsg"), e.message === "unauthorized" ? "" : e.message, false); }
  }
  async function loadOverview(){
    var d = await api("overview");
    var runs = d.runs || {};
    var cards = [
      [d.events, "Events (merged)"], [d.feedEvents, "From GitHub feed"],
      [d.localEvents, "Local manager events"], [d.subscribers, "Subscribers"],
      [d.rsvpVotes, "RSVP votes"], [d.pendingSnoozes, "Pending snoozes"],
      [d.deletedFeedEvents, "Deleted feed events"], [d.roadmaps, "Roadmaps"]
    ];
    $("stats").innerHTML = cards.map(function(c){ return '<div class="stat"><b>' + esc(c[0]) + '</b><span>' + esc(c[1]) + '</span></div>'; }).join("");
    var s = d.sources || {};
    $("sources").innerHTML = Object.keys(s).map(function(k){ return '<div style="margin:4px 0"><span class="tag">' + esc(k) + '</span> <code>' + esc(s[k]) + '</code></div>'; }).join("");
    var f = d.flags || {};
    var rows = [
      ["Adapters", (f.adapters || []).join(", ") || "(none)"],
      ["Webhook", f.webhookConfigured ? "configured" : "closed"],
      ["Announce channel", f.announceChannelConfigured ? "configured" : "not set"],
      ["Mini App URL", f.webAppConfigured ? "configured" : "not set"],
      ["Admin IDs", String(f.adminIdsCount || 0)],
      ["Last digest", runs.digest || "never"],
      ["Last reminders", runs.reminders || "never"]
    ];
    $("flags").innerHTML = rows.map(function(r){ return '<div style="margin:4px 0"><b>' + esc(r[0]) + ':</b> ' + esc(r[1]) + '</div>'; }).join("");
  }
  function renderEvents(){
    $("eventCount").textContent = "(" + events.length + ")";
    $("eventRows").innerHTML = events.length ? events.map(function(e){
      var when = esc(e.date) + " " + esc(e.time) + (e.end ? "–" + esc(e.end) : "");
      var rsvp = "✅ " + esc(e.rsvp.yes) + " / ❌ " + esc(e.rsvp.no);
      return '<tr><td><b>' + esc(e.title) + '</b><div class="muted small">' + esc(e.id) + '</div></td>' +
        '<td>' + when + '</td><td>' + esc(e.track || e.kind || "") + '</td>' +
        '<td><span class="tag ' + esc(e.source) + '">' + esc(e.source) + '</span></td>' +
        '<td>' + rsvp + '</td>' +
        '<td><button class="ghost" style="width:auto;padding:5px 9px" data-edit="' + esc(e.id) + '">Edit</button> ' +
        '<button class="danger" style="width:auto;padding:5px 9px" data-del="' + esc(e.id) + '">Delete</button></td></tr>';
    }).join("") : '<tr><td colspan="6" class="muted">No events yet.</td></tr>';
  }
  async function loadEvents(){
    var d = await api("events");
    events = d.events || [];
    renderEvents();
  }
  async function loadSubscribers(){
    var d = await api("subscribers");
    var list = d.subscribers || [];
    $("subCount").textContent = "(" + list.length + ")";
    $("subRows").innerHTML = list.length ? list.map(function(s){
      return '<tr><td>' + esc(s.adapter) + '</td><td><code>' + esc(s.chat_id) + '</code></td><td>' + esc(s.name || "—") + '</td>' +
        '<td>' + esc((s.tracks || []).join(", ") || "—") + '</td><td class="small muted">' + esc(s.joined || "—") + '</td>' +
        '<td><button class="danger" style="width:auto;padding:5px 9px" data-unsub="' + esc(s.key) + '">Remove</button></td></tr>';
    }).join("") : '<tr><td colspan="6" class="muted">No subscribers yet.</td></tr>';
  }
  function openForm(event){
    editingId = event ? event.id : null;
    $("eventFormTitle").textContent = event ? "Edit event" : "New event";
    $("f-id").value = event ? event.id : "";
    $("f-id").disabled = Boolean(event);
    $("f-title").value = event ? event.title : "";
    $("f-date").value = event ? event.date : "";
    $("f-time").value = event ? event.time : "";
    $("f-end").value = event ? (event.end || "") : "";
    $("f-kind").value = event ? (event.kind || "") : "";
    $("f-track").value = event ? (event.track || "") : "";
    $("f-location").value = event ? (event.location || "") : "";
    $("f-url").value = event ? (event.url || "") : "";
    $("f-description").value = event ? (event.description || "") : "";
    $("eventForm").classList.remove("hidden");
  }
  function closeForm(){ $("eventForm").classList.add("hidden"); editingId = null; }
  function formValue(id){ return $(id).value.trim(); }
  async function saveEvent(){
    var body = {
      id: formValue("f-id"), title: formValue("f-title"), date: formValue("f-date"),
      time: formValue("f-time") || "00:00", end: formValue("f-end"), kind: formValue("f-kind"),
      track: formValue("f-track"), location: formValue("f-location"), url: formValue("f-url"),
      description: formValue("f-description")
    };
    try {
      await api("events", { method: "POST", body: body });
      closeForm(); msg($("globalMsg"), "Event saved.", true); await loadAll();
    } catch (e) { msg($("globalMsg"), e.message, false); }
  }
  async function deleteEvent(id){
    if (!confirm("Delete event " + id + "?")) return;
    try {
      await api("events/" + encodeURIComponent(id), { method: "DELETE" });
      msg($("globalMsg"), "Event removed.", true); await loadAll();
    } catch (e) { msg($("globalMsg"), e.message, false); }
  }
  async function removeSubscriber(key){
    if (!confirm("Remove subscriber " + key + "?")) return;
    try {
      await api("subscribers/" + encodeURIComponent(key), { method: "DELETE" });
      msg($("globalMsg"), "Subscriber removed.", true); await loadAll();
    } catch (e) { msg($("globalMsg"), e.message, false); }
  }
  async function sendBroadcast(){
    var text = formValue("b-text");
    if (!text) { msg($("b-msg"), "Write a message first.", false); return; }
    if (!confirm("Send this broadcast now?")) return;
    $("b-send").disabled = true;
    try {
      var d = await api("broadcast", { method: "POST", body: { text: text, channels: $("b-channels").checked, subscribers: $("b-subs").checked } });
      msg($("b-msg"), "Sent: " + d.sentChannels + " channel(s), " + d.sentSubscribers + " subscriber(s).", true);
      $("b-text").value = "";
    } catch (e) { msg($("b-msg"), e.message, false); }
    $("b-send").disabled = false;
  }
  $("loginBtn").addEventListener("click", async function(){
    token = $("token").value.trim();
    if (!token) { msg($("loginMsg"), "Token is required.", false); return; }
    try {
      var res = await fetch("/admin/api/overview", { headers: { "Authorization": "Bearer " + token } });
      if (res.status === 503) { msg($("loginMsg"), "ADMIN_TOKEN is not configured on the Worker.", false); return; }
      if (res.status === 401) { msg($("loginMsg"), "Wrong token.", false); return; }
      if (!res.ok) { msg($("loginMsg"), "Login failed (HTTP " + res.status + ").", false); return; }
      sessionStorage.setItem(KEY, token); $("token").value = ""; $("loginMsg").textContent = ""; showApp();
    } catch (e) { msg($("loginMsg"), "Network error.", false); }
  });
  $("clearBtn").addEventListener("click", function(){ $("token").value = ""; $("loginMsg").textContent = ""; });
  $("logoutBtn").addEventListener("click", function(){ showLogin(""); });
  $("refreshBtn").addEventListener("click", function(){ loadAll(); });
  document.querySelectorAll("nav button").forEach(function(btn){
    btn.addEventListener("click", function(){
      document.querySelectorAll("nav button").forEach(function(b){ b.classList.toggle("on", b === btn); });
      ["overview","events","subscribers","broadcast"].forEach(function(t){ $("tab-" + t).classList.toggle("hidden", t !== btn.dataset.tab); });
      $("globalMsg").textContent = "";
    });
  });
  $("newEventBtn").addEventListener("click", function(){ openForm(null); });
  $("cancelEventBtn").addEventListener("click", closeForm);
  $("saveEventBtn").addEventListener("click", saveEvent);
  $("b-send").addEventListener("click", sendBroadcast);
  $("eventRows").addEventListener("click", function(ev){
    var t = ev.target;
    if (t.dataset && t.dataset.edit) { var e = events.find(function(x){ return x.id === t.dataset.edit; }); if (e) openForm(e); }
    if (t.dataset && t.dataset.del) deleteEvent(t.dataset.del);
  });
  $("subRows").addEventListener("click", function(ev){
    var t = ev.target;
    if (t.dataset && t.dataset.unsub) removeSubscriber(t.dataset.unsub);
  });
  if (token) showApp(); else showLogin("");
})();
</script>
</body>
</html>`;
}
