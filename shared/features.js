/**
 * Small event helpers adopted from open-source Telegram event bots.
 * Full source list and what was taken from each: docs/open-source-ideas.md.
 *
 * Only ideas/patterns are reused here; no third-party code was copied.
 */

import { faNumber, parseLocal } from "./format.js";

function gcalStamp(ms) {
  // Google Calendar wants compact UTC: YYYYMMDDTHHMMSSZ.
  return new Date(ms).toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
}

/**
 * One-tap "add to Google Calendar" link built only from event data.
 * Idea source: erfnzdeh/EduSync (MIT) — students get a single tap from the
 * Telegram message into their own calendar.
 */
export function googleCalendarUrl(event) {
  if (!event || !event.title || !event.date) return "";
  let start;
  try {
    start = parseLocal(event.date, event.time || "00:00");
  } catch {
    return "";
  }
  let end = 0;
  if (event.end) {
    try {
      end = parseLocal(event.date, event.end);
    } catch {
      end = 0;
    }
  }
  if (!end || end <= start) end = start + 3600000;
  const params = new URLSearchParams({
    action: "TEMPLATE",
    text: event.title,
    dates: `${gcalStamp(start)}/${gcalStamp(end)}`,
  });
  if (event.location) params.set("location", event.location);
  if (event.description) params.set("details", event.description);
  if (event.url) params.set("snippet", event.url);
  return `https://calendar.google.com/calendar/render?${params.toString()}`;
}

/** Snooze delays offered under a reminder, in minutes. */
export const SNOOZE_MINUTES = [15, 60, 1440];

export function snoozeLabel(minutes) {
  if (minutes >= 1440) return "فردا";
  if (minutes >= 60) return `${faNumber(Math.round(minutes / 60))} ساعت بعد`;
  return `${faNumber(minutes)} دقیقه بعد`;
}
