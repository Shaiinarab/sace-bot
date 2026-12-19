/**
 * SACE sources worker — one public, cached edge view of the hub and the calendar.
 *
 * Why this exists: the bot runs from a phone, GitHub Pages is blocked from some
 * Iranian networks, and Telegram clients should not hold a raw Pages URL that
 * changes. This Worker reads both source documents server-side, normalises them
 * into small JSON shapes, and serves them from the edge cache.
 *
 * Rules it follows:
 *  - Read-only. It never writes to the hub or the calendar.
 *  - Never invents data. A proposed slot keeps `status: "proposed-unconfirmed"`
 *    and `date: null`; nothing here turns a proposal into a booking.
 *  - Never 500s without saying why. Every failure path returns JSON with an
 *    `error` field, because a bare 500 is indistinguishable from a WAF block.
 *  - Distinguishes "source is down" (502) from "we are misconfigured" (500).
 */

// raw.githubusercontent.com is used because the hub's Pages manifest currently
// returns 404; the raw main branch is the same committed document and is
// reachable from networks where Pages is not.
const DEFAULTS = {
  hub: "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main/manifest.json",
  calendar: "https://raw.githubusercontent.com/Shaiinarab/sace-calendar/main/calendar.json",
};

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, HEAD, OPTIONS",
  "access-control-max-age": "86400",
};

function json(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body, null, 2), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "public, max-age=300",
      ...CORS,
      ...extraHeaders,
    },
  });
}

function fail(message, status = 502) {
  return json({ ok: false, error: message }, status);
}

function hubUrl(env) {
  return env.HUB_SOURCE || DEFAULTS.hub;
}

function calendarUrl(env) {
  return env.CALENDAR_SOURCE || DEFAULTS.calendar;
}

function ttl(env) {
  const seconds = Number(env.CACHE_TTL_SECONDS || 900);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : 900;
}

/** Fetch with a timeout — Workers has no default socket timeout we can rely on. */
async function fetchJson(url) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(url, {
      signal: controller.signal,
      headers: { accept: "application/json", "user-agent": "sace-sources-worker" },
      cf: { cacheTtl: 300, cacheEverything: true },
    });
    if (!response.ok) {
      throw new Error(`${url} -> HTTP ${response.status}`);
    }
    const text = await response.text();
    try {
      return JSON.parse(text);
    } catch {
      // A Pages 404 page is HTML that parses as neither JSON nor an error.
      throw new Error(`${url} did not return JSON (${text.slice(0, 60)}...)`);
    }
  } finally {
    clearTimeout(timer);
  }
}

/** Cache through the edge, so a warm PoP never re-hits Pages. */
async function cachedJson(cacheKey, url, seconds) {
  const cache = caches.default;
  const key = new Request(`https://sace-sources.internal/${cacheKey}`, { method: "GET" });
  const hit = await cache.match(key);
  if (hit) {
    return { body: await hit.json(), cached: true };
  }
  const body = await fetchJson(url);
  await cache.put(
    key,
    new Response(JSON.stringify(body), {
      headers: {
        "content-type": "application/json; charset=utf-8",
        "cache-control": `public, max-age=${seconds}`,
      },
    }),
  );
  return { body, cached: false };
}

/**
 * Learning paths, derived from the manifest the same way the Python bot does:
 * `02-workshops/path-<slug>.md`. The human title comes from the first heading
 * of the markdown document fetched from GitHub, so there is no hardcoded title
 * map to keep in sync. A slug-derived label is only a fallback for when the
 * document cannot be read.
 */
function slugLabel(slug) {
  return slug.split("-").filter(Boolean)
    .map((p) => p.charAt(0).toUpperCase() + p.slice(1)).join(" ");
}

function pathFiles(manifest) {
  const files = Array.isArray(manifest && manifest.files) ? manifest.files : [];
  return files.filter((file) => typeof file === "string"
    && /^02-workshops\/path-([a-z0-9-]+)\.md$/.test(file));
}

function manifestTitles(manifest) {
  const titles = {};
  const entries = Array.isArray(manifest && manifest.programs) ? manifest.programs
    : (Array.isArray(manifest && manifest.learning_paths) ? manifest.learning_paths : []);
  for (const entry of entries) {
    if (!entry || typeof entry !== "object") continue;
    const path = String(entry.path || entry.file || "");
    const title = String(entry.title || entry.name || "").trim();
    if (path && title) titles[path] = title;
  }
  const map = manifest && manifest.program_titles;
  if (map && typeof map === "object") {
    for (const [path, title] of Object.entries(map)) {
      if (path && title) titles[path] = String(title);
    }
  }
  return titles;
}

function headingTitle(markdown) {
  for (const raw of String(markdown || "").split(/\r?\n/)) {
    const match = /^#\s+(.+?)\s*#*\s*$/.exec(raw.trim());
    if (match) return match[1].trim();
  }
  return "";
}

function learningPaths(manifest, base, titles = {}) {
  const fromManifest = manifestTitles(manifest);
  const found = [];
  for (const file of pathFiles(manifest)) {
    const slug = /^02-workshops\/path-([a-z0-9-]+)\.md$/.exec(file)[1];
    found.push({
      id: slug,
      title: titles[file] || fromManifest[file] || slugLabel(slug),
      path: file,
      url: base ? `${base}/docs/02-workshops/path-${slug}/` : "",
    });
  }
  found.sort((a, b) => a.title.localeCompare(b.title, "en"));
  return found;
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

function pagesBaseOf(url) {
  const match = /^https?:\/\/raw\.githubusercontent\.com\/([^/]+)\/([^/]+)\//.exec(String(url || ""));
  if (match) return `https://${match[1].toLowerCase()}.github.io/${match[2]}/`;
  return baseOf(url);
}

async function fetchText(url, timeoutMs = 8000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, {
      signal: controller.signal,
      headers: { accept: "text/markdown, text/plain", "user-agent": "sace-sources-worker" },
      cf: { cacheTtl: 300, cacheEverything: true },
    });
    if (!response.ok) return "";
    return await response.text();
  } catch {
    return "";
  } finally {
    clearTimeout(timer);
  }
}

async function cachedText(cacheKey, url, seconds) {
  const cache = caches.default;
  const key = new Request(`https://sace-sources.internal/${cacheKey}`, { method: "GET" });
  const hit = await cache.match(key);
  if (hit) return await hit.text();
  const body = await fetchText(url);
  if (body) {
    await cache.put(key, new Response(body, {
      headers: {
        "content-type": "text/markdown; charset=utf-8",
        "cache-control": `public, max-age=${seconds}`,
      },
    }));
  }
  return body;
}

/** Fetch the first heading of each path doc from GitHub; empty on failure. */
async function loadDocTitles(files, sourceUrl, seconds) {
  const base = rawBaseOf(sourceUrl);
  if (!base) return {};
  const titles = {};
  await Promise.all(files.map(async (file) => {
    const body = await cachedText(`doc:${file}`, `${base}${file}`, seconds);
    const title = headingTitle(body);
    if (title) titles[file] = title;
  }));
  return titles;
}

function baseOf(url) {
  try {
    const parsed = new URL(url);
    return `${parsed.origin}${parsed.pathname.replace(/\/[^/]*$/, "")}`;
  } catch {
    return "";
  }
}

/** Flatten proposed slots; nothing here is a confirmed date. */
function proposals(calendar) {
  const events = Array.isArray(calendar.events) ? calendar.events : [];
  const out = [];
  for (const event of events) {
    if (!event || event.status === "cancelled") continue;
    const slots = Array.isArray(event.proposed_slots) ? event.proposed_slots : [];
    for (const slot of slots) {
      out.push({
        event_id: event.id || "",
        title: event.title || "",
        status: event.status || "proposed-unconfirmed",
        date: null,
        jalali: slot.jalali || "",
        gregorian: slot.gregorian || "",
        weekday_fa: slot.weekday_fa || "",
        start_local: slot.start_local || "",
        note: slot.note || "",
      });
    }
  }
  out.sort((a, b) => (a.gregorian + a.start_local).localeCompare(b.gregorian + b.start_local));
  return out;
}

function scheduleRows(calendar) {
  const rows = Array.isArray(calendar.schedule) ? calendar.schedule : [];
  return rows.filter((r) => r && typeof r === "object");
}

async function loadSources(env) {
  const seconds = ttl(env);
  const [hub, calendar] = await Promise.all([
    cachedJson("hub", hubUrl(env), seconds),
    cachedJson("calendar", calendarUrl(env), seconds),
  ]);
  return { hub, calendar };
}

async function programsPayload(env) {
  const seconds = ttl(env);
  const { hub } = await loadSources(env);
  const manifest = hub.body;
  // The manifest is raw (its Pages copy 404s), but students need the rendered
  // roadmap pages, not a raw markdown URL. When no Pages base is configured,
  // derive it from the GitHub source URL instead of hardcoding a host.
  const base = (env.HUB_PAGES_URL || pagesBaseOf(hubUrl(env))).replace(/\/+$/, "");
  const files = pathFiles(manifest);
  const titles = await loadDocTitles(files, hubUrl(env), seconds);
  const paths = learningPaths(manifest, base, titles);
  return {
    ok: true,
    source: hubUrl(env),
    pages: base,
    cached: hub.cached,
    version: manifest.version || "",
    count: paths.length,
    programs: paths,
    communities: (manifest.communities || []).map((c) => ({
      id: c.id || "", doc: c.doc || "",
    })),
    four_year_roadmap: manifest.four_year_roadmap || {},
  };
}

async function calendarPayload(env, days) {
  const { calendar } = await loadSources(env);
  const document = calendar.body;
  const all = proposals(document);
  const horizon = new Date(Date.now() + days * 86400000).toISOString().slice(0, 10);
  const today = new Date().toISOString().slice(0, 10);
  return {
    ok: true,
    source: calendarUrl(env),
    cached: calendar.cached,
    updated_at: document.updated_at || "",
    events: (document.events || []).length,
    schedule: scheduleRows(document),
    // Deliberately a proposal list, never "upcoming events".
    proposed_slots: all.filter((s) => s.gregorian >= today && s.gregorian <= horizon),
    all_proposed_slots: all.length,
    policy_note: "پیشنهاد است، نه تاریخ قطعی — هر زمان تا تأیید انسانی date=null می‌ماند.",
  };
}

function healthPayload() {
  return { ok: true, service: "sace-sources", time: new Date().toISOString() };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS });
    }
    if (request.method !== "GET" && request.method !== "HEAD") {
      return json({ ok: false, error: "method not allowed" }, 405);
    }

    const route = url.pathname.replace(/\/+$/, "") || "/";

    try {
      if (route === "/" || route === "/index.json") {
        return json({
          ok: true,
          service: "sace-sources",
          routes: ["/health", "/programs", "/calendar", "/manifest", "/calendar.json"],
          note: "پیشنهادها تاریخ قطعی نیستند.",
        });
      }
      if (route === "/health") {
        return json(healthPayload());
      }
      if (route === "/programs") {
        return json(await programsPayload(env));
      }
      if (route === "/manifest") {
        const { hub } = await loadSources(env);
        return json(hub.body);
      }
      if (route === "/calendar") {
        const days = Number(url.searchParams.get("days") || 7);
        return json(await calendarPayload(env, Number.isFinite(days) && days > 0 ? days : 7));
      }
      if (route === "/calendar.json") {
        const { calendar } = await loadSources(env);
        return json(calendar.body);
      }
      return json({ ok: false, error: `unknown route ${route}` }, 404);
    } catch (error) {
      // 502: the upstream source is the problem, not the request.
      return fail(String(error && error.message ? error.message : error), 502);
    }
  },

  /** Cron: warm both caches so the first real request is already a hit. */
  async scheduled(_event, env, ctx) {
    ctx.waitUntil((async () => {
      try {
        const [programs, calendar] = await Promise.all([
          programsPayload(env),
          calendarPayload(env, 7),
        ]);
        const slots = proposals(await (await loadSources(env)).calendar.body).length;
        console.log(`warmed: ${programs.count} paths, ${slots} proposed slots`);
        if (env.HEALTHCHECK_URL) {
          await fetch(env.HEALTHCHECK_URL, { method: "GET" });
        }
      } catch (error) {
        console.error(`warm failed: ${error && error.message ? error.message : error}`);
      }
    })());
  },
};
