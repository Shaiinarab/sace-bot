/**
 * State on Cloudflare KV — the Worker equivalent of state/*.json.
 *
 * One key per document, like the Python files: subscribers, reminder dedupe,
 * and the last scheduled run. KV is eventually consistent, so two concurrent
 * crons can both read the same version; the dedupe list is still written after
 * the send, which is the best a serverless store can do without a Durable
 * Object. A rare duplicate reminder is preferable to a lost one.
 */

const KEYS = {
  subscribers: "bot:subscribers",
  reminders: "bot:reminders",
  runs: "bot:runs",
  rsvps: "bot:rsvps",
  snoozes: "bot:snoozes",
  adminEvents: "bot:admin-events",
};

export class Store {
  constructor(kv) {
    if (!kv) throw new Error("SACE_BOT_KV binding is missing");
    this.kv = kv;
  }

  async load(name, fallback) {
    const raw = await this.kv.get(KEYS[name], "text");
    if (!raw) return structuredClone(fallback);
    try {
      const value = JSON.parse(raw);
      return value && typeof value === "object" ? value : structuredClone(fallback);
    } catch {
      return structuredClone(fallback);
    }
  }

  async save(name, value) {
    await this.kv.put(KEYS[name], JSON.stringify(value));
  }

  async subscribers() {
    const raw = await this.load("subscribers", { subscribers: {} });
    const records = raw.subscribers;
    const items = Array.isArray(records)
      ? records
      : (records && typeof records === "object" ? Object.values(records) : []);
    const out = {};
    for (const record of items) {
      if (!record || typeof record !== "object") continue;
      const adapter = String(record.adapter || "").trim();
      const chatId = String(record.chat_id || "").trim();
      if (!adapter || !chatId) continue;
      out[`${adapter}:${chatId}`] = {
        adapter,
        chat_id: chatId,
        tracks: Array.isArray(record.tracks) ? record.tracks.map(String) : [],
        events: Array.isArray(record.events) ? record.events.map(String) : [],
        name: String(record.name || ""),
        joined: String(record.joined || ""),
      };
    }
    return out;
  }

  async saveSubscribers(items) {
    await this.save("subscribers", { subscribers: items });
  }

  async markRun(kind, at = Date.now()) {
    const runs = await this.load("runs", {});
    runs[kind] = new Date(at).toISOString();
    await this.save("runs", runs);
    return runs;
  }

  async runs() {
    return this.load("runs", {});
  }

  // --- RSVP (idea: AAraKKe/mitup-telegram-bot, MIT) -----------------------

  async rsvps() {
    const state = await this.load("rsvps", { events: {} });
    return state.events && typeof state.events === "object" ? state.events : {};
  }

  /** One vote per adapter:userId; a changed vote moves from yes to no. */
  async recordRsvp(eventId, voter, choice) {
    const events = await this.rsvps();
    const record = events[eventId] && typeof events[eventId] === "object"
      ? events[eventId] : { yes: [], no: [] };
    const yes = new Set(Array.isArray(record.yes) ? record.yes.map(String) : []);
    const no = new Set(Array.isArray(record.no) ? record.no.map(String) : []);
    yes.delete(voter);
    no.delete(voter);
    if (choice === "yes") yes.add(voter);
    if (choice === "no") no.add(voter);
    events[eventId] = {
      yes: [...yes].slice(-5000),
      no: [...no].slice(-5000),
    };
    await this.save("rsvps", { events });
    return { yes: events[eventId].yes.length, no: events[eventId].no.length, choice };
  }

  async rsvpCounts() {
    const events = await this.rsvps();
    const out = {};
    for (const [id, record] of Object.entries(events)) {
      if (!record || typeof record !== "object") continue;
      out[id] = {
        yes: Array.isArray(record.yes) ? record.yes.length : 0,
        no: Array.isArray(record.no) ? record.no.length : 0,
      };
    }
    return out;
  }

  // --- Snooze queue (idea: cukovicmilos/Kosmos, MIT) ----------------------

  async snoozes() {
    const state = await this.load("snoozes", { items: [] });
    return Array.isArray(state.items)
      ? state.items.filter((item) => item && typeof item === "object") : [];
  }

  async addSnooze(item) {
    const items = await this.snoozes();
    items.push(item);
    await this.save("snoozes", { items: items.slice(-2000) });
    return item;
  }

  async saveSnoozes(items) {
    await this.save("snoozes", { items: items.slice(-2000) });
  }

  // --- Admin-added events and feed tombstones -----------------------------

  async adminEvents() {
    const state = await this.load("adminEvents", { events: [], deleted: [] });
    return {
      events: Array.isArray(state.events)
        ? state.events.filter((event) => event && typeof event === "object") : [],
      deleted: Array.isArray(state.deleted) ? state.deleted.map(String) : [],
    };
  }

  async saveAdminEvents(state) {
    await this.save("adminEvents", {
      events: Array.isArray(state.events) ? state.events.slice(0, 500) : [],
      deleted: Array.isArray(state.deleted) ? state.deleted.slice(0, 500) : [],
    });
  }
}

/**
 * Which subscribers asked for this event?
 *
 * `tags` is a string or a list of interest tags: the event topic, its kind/id,
 * and any roadmap name mentioned in its text. A subscriber who picked a
 * roadmap hears about a plan for that roadmap even before an event banner
 * exists. Matching is normalized (case/whitespace) so «Ce English» and
 * «ce-english» meet.
 */
export function recipients(items, tags, eventId = "") {
  const wanted = (Array.isArray(tags) ? tags : [tags])
    .filter(Boolean)
    .map((tag) => String(tag).trim().toLocaleLowerCase("fa").replace(/\s+/g, " "));
  return Object.values(items).filter((sub) => {
    if (sub.tracks.includes(WILDCARD)) return true;
    if (eventId && sub.events.includes(eventId)) return true;
    const tracks = sub.tracks.map((t) => String(t).trim().toLocaleLowerCase("fa").replace(/\s+/g, " "));
    return wanted.some((tag) => tracks.some((track) => tag === track || tag.includes(track)));
  });
}

const WILDCARD = "*";
