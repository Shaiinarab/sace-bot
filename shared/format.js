/**
 * Persian event formatting + selection, ported from src/sacebot/{clock,events}.py.
 *
 * The Python bot remains the source of truth: keep these functions in step with
 * it. In particular:
 *  - event data is stored as ISO Gregorian + Tehran wall-clock time;
 *  - conversion to Jalali / Persian digits happens only here, at format time;
 *  - a proposal is never silently promoted to a confirmed date.
 */

const FA_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
const MONTHS_FA = [
  "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
  "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
];
// Monday-first, to match datetime.weekday() in clock.py.
const WEEKDAYS_FA = [
  "دوشنبه", "سهشنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه",
];
const GREGORIAN_MONTH_OFFSETS = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];

// Iran dropped DST in 2022; Asia/Tehran is a fixed UTC+03:30 since then.
// All event dates in config/events.json are present or future, so this is exact.
const TEHRAN_OFFSET_MS = 3.5 * 60 * 60 * 1000;

export const WILDCARD = "*";

export function faNumber(value) {
  return String(value).replace(/[0-9]/g, (digit) => FA_DIGITS[Number(digit)]);
}

/** Date.UTC-style timestamp for a Tehran wall-clock date/time. */
export function parseLocal(dateStr, timeStr = "00:00") {
  const [year, month, day] = String(dateStr).split("-").map(Number);
  const [hour, minute] = String(timeStr || "00:00").split(":").map(Number);
  if (![year, month, day, hour, minute].every(Number.isFinite)) {
    throw new Error(`invalid local datetime: ${dateStr} ${timeStr}`);
  }
  return Date.UTC(year, month - 1, day, hour, minute) - TEHRAN_OFFSET_MS;
}

/** Wall-clock components, with the weekday in Python's Monday-first order. */
export function localParts(value) {
  const shifted = new Date(new Date(value).getTime() + TEHRAN_OFFSET_MS);
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth() + 1,
    day: shifted.getUTCDate(),
    hour: shifted.getUTCHours(),
    minute: shifted.getUTCMinutes(),
    weekday: (shifted.getUTCDay() + 6) % 7,
  };
}

/** Same 33-year-cycle algorithm as clock.py — verified against Nowruz dates. */
export function gregorianToJalali(year, month, day) {
  const gy2 = month > 2 ? year + 1 : year;
  let days = 355666 + 365 * year + Math.floor((gy2 + 3) / 4)
    - Math.floor((gy2 + 99) / 100) + Math.floor((gy2 + 399) / 400)
    + day + GREGORIAN_MONTH_OFFSETS[month - 1];

  let jy = -1595 + 33 * Math.floor(days / 12053);
  days %= 12053;
  jy += 4 * Math.floor(days / 1461);
  days %= 1461;
  if (days > 365) {
    jy += Math.floor((days - 1) / 365);
    days = (days - 1) % 365;
  }
  let jm;
  let jd;
  if (days < 186) {
    jm = 1 + Math.floor(days / 31);
    jd = 1 + (days % 31);
  } else {
    days -= 186;
    jm = 7 + Math.floor(days / 30);
    jd = 1 + (days % 30);
  }
  return [jy, jm, jd];
}

export function formatJalali(value, { withWeekday = false } = {}) {
  const parts = localParts(value);
  const [jy, jm, jd] = gregorianToJalali(parts.year, parts.month, parts.day);
  const pieces = [];
  if (withWeekday) pieces.push(WEEKDAYS_FA[parts.weekday]);
  pieces.push(faNumber(jd), MONTHS_FA[jm - 1], faNumber(jy));
  return pieces.join(" ");
}

export function formatClock(value) {
  const parts = localParts(value);
  return faNumber(`${String(parts.hour).padStart(2, "0")}:${String(parts.minute).padStart(2, "0")}`);
}

// --- events -----------------------------------------------------------------

/**
 * Normalise the published web/events.json document. Malformed records are
 * skipped, duplicate ids are dropped, and the result is sorted by start time —
 * exactly what events.load_events() does in the Python bot.
 */
export function loadEvents(payload) {
  const records = Array.isArray(payload)
    ? payload
    : (payload && typeof payload === "object" && Array.isArray(payload.events) ? payload.events : []);
  const seen = new Set();
  const events = [];
  records.forEach((item, index) => {
    if (!item || typeof item !== "object") return;
    if (!item.title || !item.date) return;
    let start;
    try {
      start = parseLocal(item.date, item.time || "00:00");
    } catch {
      return;
    }
    const id = String(item.id || `evt-${index}`);
    if (seen.has(id)) return;
    seen.add(id);
    events.push({
      id,
      title: String(item.title),
      date: String(item.date),
      time: String(item.time || "00:00"),
      kind: String(item.kind || "رویداد"),
      location: String(item.location || ""),
      url: String(item.url || ""),
      description: String(item.description || ""),
      end: String(item.end || ""),
      track: String(item.track || ""),
      status: String(item.status || "confirmed"),
      start,
    });
  });
  return events.sort((a, b) => a.start - b.start);
}

export function topicOf(event) {
  return (event.track || event.kind || "رویداد").trim();
}

export function eventKey(event) {
  return `${event.id}:${event.date}:${event.time}`;
}

export function reminderKey(event, lead) {
  return `${eventKey(event)}:${lead}`;
}

export function upcoming(events, { now = Date.now(), days = 7, limit = 20 } = {}) {
  const end = now + days * 86400000;
  return events.filter((event) => event.start >= now && event.start <= end).slice(0, limit);
}

/** A lead fires once, inside a window that tolerates a skipped cron tick. */
export function dueReminders(events, {
  now = Date.now(), leads = [1440, 60], windowMinutes = 10,
} = {}) {
  const windowMs = windowMinutes * 60000;
  const out = [];
  for (const event of events) {
    for (const lead of leads) {
      const due = event.start - lead * 60000;
      if (due <= now && now < due + windowMs) out.push({ event, lead });
    }
  }
  return out;
}

export function formatEvent(event, { detailed = false } = {}) {
  const lines = [
    `📌 ${event.title}`,
    `🗓 ${formatJalali(event.start, { withWeekday: true })} — ${formatClock(event.start)}`,
  ];
  if (event.location) lines.push(`📍 ${event.location}`);
  if (detailed && event.description) lines.push(`📝 ${event.description}`);
  if (event.url) lines.push(`🔗 ${event.url}`);
  return lines.join("\n");
}

export function formatDigest(events, days = 7) {
  if (!events.length) {
    return `📭 رویدادی در ${faNumber(days)} روز آینده ثبت نشده است.`;
  }
  const blocks = [`📅 تقویم انجمن — رویدادهای ${faNumber(days)} روز آینده`, ""];
  for (const event of events) {
    blocks.push(formatEvent(event), "");
  }
  return blocks.join("\n").trim();
}

export function formatReminder(event, lead) {
  let noun;
  if (lead >= 1440) noun = "فردا";
  else if (lead >= 60) noun = `حدود ${faNumber(Math.floor(lead / 60))} ساعت قبل`;
  else noun = `حدود ${faNumber(lead)} دقیقه قبل`;
  return `⏰ یادآوری (${noun})\n\n${formatEvent(event, { detailed: true })}`;
}

// --- static chat copy (mirrored in dispatcher.py; keep the two in sync) ---------------

export const HELP = `🤖 ربات انجمن علمی مهندسی کامپیوتر

از دکمه‌های زیر استفاده کنید. (دستورها: هم کار می‌کنند):
/start — شروع و منوی اصلی
/events — رویدادهای پیش رو
/next — نزدیک‌ترین رویداد
/calendar — تقویم در مینی‌اپ
/ics — اشتراک در تقویم گوشی
/status — وضعیت ربات
/topics — همه موضوع‌های قابل دنبال کردن (مسیرها، بوت‌کمپ‌ها، رویدادهای پیشنهادی)
/programs — فهرست کامل مسیرهای یادگیری با لینک
/bootcamps — فهرست کامل بوت‌کمپ‌ها
/subscribe — انتخاب موضوع‌های مورد علاقه (مثل /topics)

موضوع‌ها پیشنهادند، نه رویداد قطعی؛ هر رویداد فقط پس از پذیرش و رزرو زمان در /events می‌آید.
/mytracks — موضوع‌های من
/stop — قطع اشتراک
/help — همین راهنما

برای ادمین: /broadcast <متن>`;

export const START = `سلام! 👋
من ربات انجمن هستم. رویدادها و یادآورها را در اختیارت می‌گذارم.
برای ادامه یکی از دکمه‌های زیر را بزن.`;
