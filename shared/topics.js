/**
 * SACE topic catalogue — roadmaps, bootcamps and proposed events.
 *
 * Read from the live public sources on every cold start (cached for 5 minutes):
 *  - sace-hub/internal/site/site.go Paths table → every learning path
 *    (the hub is the source of truth; sace-api `/v1/links` is only a fallback)
 *  - sace-hub bootcamps.md     → every bootcamp (B01..B05, X01..X10)
 *  - sace-calendar calendar.json → proposed events (NOT confirmed events)
 *
 * A proposal stays a topic to follow until it is accepted and has a time
 * reservation. Confirmed events come only from the events feed (events.json /
 * admin), never from this catalogue.
 */

const CACHE_MS = 300000;
const cache = new Map();

const DEFAULTS = {
  apiBase: "https://sace-api.shahino3ozone1353.workers.dev",
  hub: "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main/manifest.json",
  pages: "https://shaiinarab.github.io/sace-hub",
  calendar: "https://raw.githubusercontent.com/Shaiinarab/sace-calendar/main/calendar.json",
  bootcamps: "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main/02-workshops/bootcamps.md",
  calendarPage: "https://shaiinarab.github.io/sace-calendar/",
  bootcampsPage: "https://github.com/Shaiinarab/sace-hub/blob/main/02-workshops/bootcamps.md",
};

function trimSlash(value) {
  return String(value || "").replace(/\/+$/, "");
}

export function topicSources(env = {}) {
  const apiUrl = String(env.SACE_API_URL || "").trim();
  const apiBase = trimSlash(String(env.SACE_API_BASE || "").trim()
    || (apiUrl ? apiUrl.replace(/\/v1(?:\/.*)?$/, "") : "")
    || DEFAULTS.apiBase);
  const hub = String(env.HUB_SOURCE || DEFAULTS.hub);
  const pages = trimSlash(String(env.HUB_PAGES_URL || DEFAULTS.pages));
  const bootcamps = String(env.BOOTCAMPS_SOURCE || "")
    || (hub.includes("raw.githubusercontent.com")
      ? `${hub.replace(/\/[^/]*$/, "")}/02-workshops/bootcamps.md`
      : DEFAULTS.bootcamps);
  return {
    apiBase,
    hub,
    pages,
    calendar: String(env.CALENDAR_SOURCE || DEFAULTS.calendar),
    bootcamps,
    calendarPage: String(env.CALENDAR_PAGE_URL || DEFAULTS.calendarPage),
    bootcampsPage: String(env.BOOTCAMPS_PAGE_URL || DEFAULTS.bootcampsPage),
  };
}

async function fetchJson(url, now, warnings) {
  const key = `json:${url}`;
  const cached = cache.get(key);
  if (cached && now - cached.at < CACHE_MS) return cached.value;
  try {
    const response = await fetch(url, {
      headers: { accept: "application/json", "user-agent": "sace-bot" },
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const value = await response.json();
    cache.set(key, { at: now, value });
    return value;
  } catch (error) {
    warnings.push(`${url}: ${error && error.message ? error.message : error}`);
    return cached ? cached.value : null;
  }
}

async function fetchText(url, now, warnings) {
  const key = `text:${url}`;
  const cached = cache.get(key);
  if (cached && now - cached.at < CACHE_MS) return cached.value;
  try {
    const response = await fetch(url, {
      headers: { accept: "text/markdown, text/plain", "user-agent": "sace-bot" },
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const value = await response.text();
    cache.set(key, { at: now, value });
    return value;
  } catch (error) {
    warnings.push(`${url}: ${error && error.message ? error.message : error}`);
    return cached ? cached.value : "";
  }
}

/**
 * Parse the `Paths` table in sace-hub/internal/site/site.go — the same
 * authority sace-api's sync-data script reads. Each row starts with:
 * {"CODE", "slug", "CATEGORY", "Title", "Description", "Level", "Status", "Source", "Href", external, ...
 * Rows also carry a trailing "note" field after `external`, so the regex must
 * NOT require a closing brace after true|false (that bug matched zero rows and
 * silently degraded to the 12 manifest files).
 */
export function parseSiteGoPaths(source, cfg) {
  const row = /\{"([A-Za-z0-9]+)",\s*"([a-z0-9-]+)",\s*"([^"]*)",\s*"([^"]*)",\s*"([^"]*)",\s*"([^"]*)",\s*"([^"]*)",\s*"([^"]*)",\s*"([^"]*)",\s*(true|false)\b/g;
  const out = [];
  const seen = new Set();
  for (const m of String(source || "").matchAll(row)) {
    const slug = m[2].trim();
    if (!slug || seen.has(slug)) continue;
    seen.add(slug);
    const external = m[10] === "true";
    const href = m[9].trim();
    let url = "";
    if (external && href) url = href;
    else if (href) url = href.startsWith("/") ? `${cfg.pages}${href}` : href;
    else url = `${cfg.pages}/docs/02-workshops/path-${slug}/`;
    out.push({
      id: slug,
      title: m[4].trim(),
      category: m[3].trim(),
      code: m[1].trim(),
      status: m[7].trim(),
      url,
    });
  }
  return out;
}

export function roadmapLinksFromApi(payload, cfg) {
  const links = payload && Array.isArray(payload.links) ? payload.links : [];
  const out = [];
  for (const link of links) {
    if (!link || typeof link !== "object") continue;
    const slug = String(link.slug || "").trim();
    const title = String(link.title || "").trim();
    if (!slug || !title) continue;
    const href = String(link.href || "").trim();
    const hubPath = String(link.hub || "").trim();
    let url = "";
    if (link.external && href) url = href;
    else if (hubPath) url = `${cfg.pages}${hubPath.startsWith("/") ? "" : "/"}${hubPath}`;
    else if (href) url = href.startsWith("/") ? `${cfg.pages}${href}` : href;
    out.push({
      id: slug,
      title,
      category: String(link.category || "").trim(),
      code: String(link.code || "").trim(),
      status: String(link.status || "").trim(),
      url,
    });
  }
  return out;
}

/** Parse `| B01 | title | ... |` rows from sace-hub/02-workshops/bootcamps.md. */
export function parseBootcamps(markdown, pageUrl = DEFAULTS.bootcampsPage) {
  const out = [];
  const seen = new Set();
  for (const raw of String(markdown || "").split(/\r?\n/)) {
    const line = raw.trim();
    if (!line.startsWith("|")) continue;
    const cells = line.replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
    if (!cells.length || !/^[BX]\d{2}$/.test(cells[0])) continue;
    const code = cells[0];
    const title = cells[1] || "";
    if (!title || seen.has(code)) continue;
    seen.add(code);
    const isX = code.startsWith("X");
    out.push({
      id: code,
      code,
      title,
      kind: isX ? (cells[2] || "میان‌رشته‌ای") : "ضروری",
      audience: isX ? (cells[3] || "") : (cells[2] || ""),
      duration: isX ? (cells[4] || "") : (cells[3] || ""),
      url: pageUrl,
    });
  }
  const order = (code) => {
    const group = code.startsWith("B") ? 0 : 1;
    return group * 1000 + Number(code.slice(1));
  };
  return out.sort((a, b) => order(a.code) - order(b.code));
}

/**
 * A calendar event is a REAL event only when it has a booked date and its
 * status is not proposed/concept/recurring. Everything else is a proposal
 * topic — it can be followed, never announced as a confirmed event.
 */
export function isConfirmedCalendarEvent(item) {
  const status = String(item && item.status || "").toLowerCase();
  if (!item || !item.date) return false;
  if (/proposed|unconfirmed|concept|recurring|draft|cancel/.test(status)) return false;
  return /confirm|approv|schedul|accept|booked/.test(status) || status === "";
}

export function parseProposals(document, cfg) {
  const events = document && Array.isArray(document.events) ? document.events : [];
  const out = [];
  for (const item of events) {
    if (!item || typeof item !== "object") continue;
    const title = String(item.title || "").trim();
    if (!title) continue;
    if (isConfirmedCalendarEvent(item)) continue;
    const slots = Array.isArray(item.proposed_slots) ? item.proposed_slots : [];
    out.push({
      id: String(item.id || title).trim(),
      title,
      status: String(item.status || "proposed-unconfirmed"),
      kind: String(item.kind || "").trim(),
      note: String(item.description_fa || item.note || "").trim(),
      slots: slots.filter((slot) => slot && typeof slot === "object"),
      url: cfg.calendarPage,
    });
  }
  return out;
}

async function fallbackRoadmaps(cfg, manifest, now, warnings) {
  if (!manifest) return [];
  const base = cfg.hub.replace(/\/[^/]*$/, "");
  const files = (Array.isArray(manifest.files) ? manifest.files : [])
    .filter((file) => /^02-workshops\/path-[a-z0-9-]+\.md$/.test(String(file)));
  const out = [];
  await Promise.all(files.map(async (file) => {
    const slug = file.replace(/^02-workshops\/path-/, "").replace(/\.md$/, "");
    const markdown = await fetchText(`${base}/${file}`, now, warnings);
    const match = /^#\s+(.+?)\s*#*\s*$/m.exec(markdown || "");
    const label = match ? match[1].trim()
      : slug.split("-").map((p) => p.charAt(0).toUpperCase() + p.slice(1)).join(" ");
    out.push({
      id: slug,
      title: label,
      category: "",
      code: "",
      status: "",
      url: `${cfg.pages}/docs/02-workshops/path-${slug}/`,
    });
  }));
  return out.sort((a, b) => a.title.localeCompare(b.title, "en"));
}

/**
 * Load the whole followable catalogue. Never throws: a source that fails
 * returns its cached copy or an empty list, and the rest still load.
 */
export async function loadCatalogue(env = {}, now = Date.now()) {
  const cfg = topicSources(env);
  const key = `catalogue:${cfg.apiBase}|${cfg.hub}|${cfg.calendar}|${cfg.bootcamps}`;
  const cached = cache.get(key);
  if (cached && now - cached.at < CACHE_MS) return cached.value;

  const warnings = [];
  const hubBase = cfg.hub.replace(/\/[^/]*$/, "");
  const [siteGo, bootcampText, calendarDoc, manifest] = await Promise.all([
    fetchText(`${hubBase}/internal/site/site.go`, now, warnings),
    fetchText(cfg.bootcamps, now, warnings),
    fetchJson(cfg.calendar, now, warnings),
    fetchJson(cfg.hub, now, warnings),
  ]);

  // The hub's Paths table is the authority. sace-api is only a fallback when
  // site.go is unreachable, and the manifest file list is the last resort.
  let roadmaps = parseSiteGoPaths(siteGo, cfg);
  if (!roadmaps.length) {
    const links = await fetchJson(`${cfg.apiBase}/v1/links`, now, warnings);
    roadmaps = roadmapLinksFromApi(links, cfg);
  }
  if (!roadmaps.length) roadmaps = await fallbackRoadmaps(cfg, manifest, now, warnings);

  const bootcamps = parseBootcamps(bootcampText, cfg.bootcampsPage);
  const events = parseProposals(calendarDoc, cfg);

  if (warnings.length) console.warn(`topic sources degraded: ${warnings.join("; ")}`);

  const value = { roadmaps, bootcamps, events, sources: cfg };
  cache.set(key, { at: now, value });
  return value;
}

/** Clear the module cache — tests only. */
export function clearTopicCache() {
  cache.clear();
}
