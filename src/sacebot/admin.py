"""Admin panel — the part a non-technical cultural head can actually use.

Scope, deliberately narrow:

* list / add / edit / delete events
* broadcast one message
* see subscriber counts
* publish (sync the derived files)

Every write goes to the canonical `config/events.json` first; publishing is a
separate, explicit button because writing to a published feed is the step that
can embarrass someone.

Auth is a single bearer token (`ADMIN_PANEL_TOKEN`), fail-closed: with no token
configured the panel returns 503 rather than running unprotected. That matters
because this server is otherwise a public webhook endpoint.
"""
from __future__ import annotations

import hmac
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Settings
from .events import Event, load_events
from .state import update_json

MAX_TITLE = 120
MAX_DESCRIPTION = 2000
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MIN_YEAR = 1900
MAX_YEAR = 2100


def token_of(settings: Settings) -> str:
    return getattr(settings, "admin_panel_token", "") or ""


def authorized(settings: Settings, supplied: str) -> bool:
    expected = token_of(settings)
    if not expected:
        return False
    return hmac.compare_digest(supplied, expected)


def allowed(settings: Settings, headers: dict[str, str], cookie: str = "") -> bool:
    expected = token_of(settings)
    if not expected:
        return False
    supplied = headers.get("authorization", "")
    if supplied.lower().startswith("bearer "):
        supplied = supplied[7:]
    elif not supplied:
        supplied = headers.get("x-admin-token", "") or cookie
    return authorized(settings, supplied)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

class ValidationError(ValueError):
    pass


def _require_text(value: Any, field: str, limit: int, *, optional: bool = False) -> str:
    text = str(value or "").strip()
    if not text:
        if optional:
            return ""
        raise ValidationError(f"{field} الزامی است")
    if len(text) > limit:
        raise ValidationError(f"{field} بیش از {limit} کاراکتر است")
    return text


def normalise_event(payload: dict) -> dict:
    """Validate one event from the panel. Raises ValidationError with a Persian message."""
    if not isinstance(payload, dict):
        raise ValidationError("داده نامعتبر است")

    event_id = _require_text(payload.get("id"), "شناسه", 64)
    if not all(c.isalnum() or c in "-_" for c in event_id):
        raise ValidationError("شناسه فقط حروف، رقم، - و _ می‌پذیرد")

    title = _require_text(payload.get("title"), "عنوان", MAX_TITLE)

    raw_date = _require_text(payload.get("date"), "تاریخ", 10)
    # `strptime("%Y")` happily parses "1405-09-29" as the year 1405 AD, so a
    # cultural head typing a Shamsi date would get a silently valid event set
    # eight centuries in the past — visible nowhere, announced nowhere. Check the
    # shape and the year range explicitly instead of trusting strptime.
    if not DATE_RE.match(raw_date):
        raise ValidationError("تاریخ باید به شکل YYYY-MM-DD (میلادی) باشد")
    if not MIN_YEAR <= int(raw_date[:4]) <= MAX_YEAR:
        if 1200 <= int(raw_date[:4]) <= 1600:
            raise ValidationError(
                "این تاریخ شمسی به نظر می‌رسد؛ تاریخ میلادی را وارد کنید (مثلاً 2027-01-10)")
        raise ValidationError(f"سال تاریخ باید بین {MIN_YEAR} و {MAX_YEAR} باشد")
    try:
        datetime.strptime(raw_date, "%Y-%m-%d")
    except ValueError:
        raise ValidationError("تاریخ باید YYYY-MM-DD میلادی باشد") from None

    raw_time = str(payload.get("time") or "00:00").strip()
    try:
        datetime.strptime(raw_time, "%H:%M")
    except ValueError:
        raise ValidationError("ساعت باید HH:MM باشد") from None

    end = str(payload.get("end") or "").strip()
    if end:
        try:
            datetime.strptime(end, "%H:%M")
        except ValueError:
            raise ValidationError("ساعت پایان باید HH:MM باشد") from None

    url = _require_text(payload.get("url"), "لینک", 500, optional=True)
    if url and not (url.startswith("http://") or url.startswith("https://")):
        raise ValidationError("لینک باید با http:// یا https:// شروع شود")

    return {
        "id": event_id,
        "title": title,
        "date": raw_date,
        "time": raw_time,
        "kind": _require_text(payload.get("kind") or "رویداد", "نوع", 40),
        "track": _require_text(payload.get("track"), "مسیر", 40, optional=True),
        "location": _require_text(payload.get("location"), "مکان", 120, optional=True),
        "url": url,
        "description": _require_text(payload.get("description"), "توضیح",
                                    MAX_DESCRIPTION, optional=True),
        "status": _require_text(payload.get("status") or "confirmed", "وضعیت", 40),
        **({"end": end} if end else {}),
    }


def _to_record(event: Event) -> dict:
    record = {
        "id": event.id, "title": event.title, "date": event.date,
        "time": event.time, "kind": event.kind, "track": event.track,
        "location": event.location, "url": event.url,
        "description": event.description, "status": event.status,
    }
    if event.end:
        record["end"] = event.end
    return record


# ---------------------------------------------------------------------------
# Store operations
# ---------------------------------------------------------------------------

def list_events(events_path: Path) -> list[dict]:
    return [_to_record(e) for e in load_events(events_path)]


def upsert(events_path: Path, payload: dict) -> dict:
    """Create or replace one event in the canonical file."""
    record = normalise_event(payload)

    result: dict[str, Any] = {}

    def mutate(current):
        records = current.get("events", []) if isinstance(current, dict) else []
        if not isinstance(records, list):
            records = []
        replaced = False
        out = []
        for existing in records:
            if isinstance(existing, dict) and str(existing.get("id")) == record["id"]:
                out.append(record)
                replaced = True
            else:
                out.append(existing)
        if not replaced:
            out.append(record)
        result["created"] = not replaced
        return {"events": out}

    update_json(events_path, {"events": []}, mutate)
    return {"event": record, "created": result.get("created", False)}


def delete(events_path: Path, event_id: str) -> bool:
    found: dict[str, bool] = {"removed": False}

    def mutate(current):
        records = current.get("events", []) if isinstance(current, dict) else []
        if not isinstance(records, list):
            records = []
        kept = [r for r in records
                if not (isinstance(r, dict) and str(r.get("id")) == event_id)]
        found["removed"] = len(kept) != len(records)
        return {"events": kept}

    update_json(events_path, {"events": []}, mutate)
    return found["removed"]


# ---------------------------------------------------------------------------
# Panel page
# ---------------------------------------------------------------------------

def render_page(settings: Settings) -> str:
    """A single self-contained page: no CDN, no external font, no framework."""
    return PAGE.replace("__TITLE__", "پنل مدیریت انجمن علمی").replace(
        "__HAS_TOKEN__", "true" if token_of(settings) else "false"
    )


PAGE = """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#0f1115;--card:#171a21;--line:#262b36;--ink:#e8ecf3;--muted:#9aa4b5;
--accent:#4f8cff;--ok:#2fbf71;--bad:#e5484d}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font-family:system-ui,"Vazirmatn",Tahoma,sans-serif;line-height:1.7}
header{padding:18px 20px;border-bottom:1px solid var(--line);display:flex;
gap:14px;align-items:center;flex-wrap:wrap}
h1{font-size:1.1rem;margin:0}
main{padding:20px;max-width:1000px;margin:0 auto}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;
padding:18px;margin-bottom:18px}
label{display:block;font-size:.82rem;color:var(--muted);margin:10px 0 4px}
input,textarea,select{width:100%;padding:9px 11px;border-radius:9px;
border:1px solid var(--line);background:#0d1015;color:var(--ink);font:inherit}
textarea{min-height:74px;resize:vertical}
button{padding:9px 16px;border-radius:9px;border:1px solid var(--line);
background:#20242e;color:var(--ink);font:inherit;cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
button.danger{color:var(--bad);border-color:var(--bad)}
button:disabled{opacity:.5;cursor:not-allowed}
.row{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:640px){.row{grid-template-columns:1fr}}
table{width:100%;border-collapse:collapse;font-size:.9rem}
th,td{text-align:right;padding:8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:500;font-size:.78rem}
.badge{display:inline-block;padding:1px 8px;border-radius:99px;
border:1px solid var(--line);font-size:.75rem}
#msg{margin-inline-start:auto;font-size:.85rem}
.ok{color:var(--ok)}.bad{color:var(--bad)}
.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}
.muted{color:var(--muted);font-size:.85rem}
#login{max-width:380px;margin:60px auto}
</style>
</head>
<body>
<header>
  <h1>پنل مدیریت انجمن علمی مهندسی کامپیوتر</h1>
  <span id="msg"></span>
</header>
<main>
  <section id="login" class="card">
    <p class="muted">برای ورود، توکن مدیریت را وارد کنید.</p>
    <label for="tok">توکن</label>
    <input id="tok" type="password" autocomplete="current-password">
    <div class="actions"><button class="primary" onclick="saveToken()">ورود</button></div>
  </section>

  <div id="app" hidden>
    <section class="card">
      <h2 style="font-size:1rem;margin:0 0 6px">افزودن / ویرایش رویداد</h2>
      <p class="muted">تاریخ را <b>میلادی</b> وارد کنید (YYYY-MM-DD)؛ نمایش شمسی خودکار است.</p>
      <div class="row">
        <div><label>شناسه (انگلیسی، یکتا)</label><input id="f-id" placeholder="git-workshop"></div>
        <div><label>عنوان</label><input id="f-title"></div>
      </div>
      <div class="row">
        <div><label>تاریخ میلادی</label><input id="f-date" placeholder="2027-01-10"></div>
        <div><label>ساعت شروع</label><input id="f-time" placeholder="18:00"></div>
      </div>
      <div class="row">
        <div><label>ساعت پایان (اختیاری)</label><input id="f-end" placeholder="20:00"></div>
        <div><label>نوع</label><input id="f-kind" placeholder="کارگاه"></div>
      </div>
      <div class="row">
        <div><label>مسیر/موضوع (برای اشتراک)</label><input id="f-track" placeholder="AI"></div>
        <div><label>مکان</label><input id="f-location" placeholder="سالن سمینار"></div>
      </div>
      <label>لینک (اختیاری)</label><input id="f-url" placeholder="https://">
      <label>توضیح</label><textarea id="f-description"></textarea>
      <div class="actions">
        <button class="primary" onclick="saveEvent()">ذخیره</button>
        <button onclick="clearForm()">فرم خالی</button>
        <button onclick="publish()">انتشار در تقویم و فید</button>
      </div>
    </section>

    <section class="card">
      <h2 style="font-size:1rem;margin:0 0 10px">رویدادها</h2>
      <table><thead><tr><th>عنوان</th><th>تاریخ</th><th>مسیر</th><th></th></tr></thead>
      <tbody id="rows"></tbody></table>
    </section>

    <section class="card">
      <h2 style="font-size:1rem;margin:0 0 10px">پیام همگانی</h2>
      <textarea id="b-text" placeholder="متن پیام برای کانال اعلان"></textarea>
      <div class="actions"><button class="primary" onclick="broadcast()">ارسال</button></div>
    </section>

    <section class="card">
      <h2 style="font-size:1rem;margin:0 0 10px">وضعیت</h2>
      <div id="stats" class="muted">...</div>
    </section>
  </div>
</main>
<script>
var TOKEN_KEY = "sace-admin-token";
var HAS_TOKEN = __HAS_TOKEN__;

function tok() { return localStorage.getItem(TOKEN_KEY) || ""; }
function say(text, good) {
  var el = document.getElementById("msg");
  el.textContent = text;
  el.className = good ? "ok" : "bad";
}
function saveToken() {
  localStorage.setItem(TOKEN_KEY, document.getElementById("tok").value.trim());
  boot();
}
async function api(path, options) {
  var opts = options || {};
  opts.headers = Object.assign({"Content-Type": "application/json",
    "Authorization": "Bearer " + tok()}, opts.headers || {});
  var res = await fetch(path, opts);
  var data = {};
  try { data = await res.json(); } catch (e) {}
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}
function val(id) { return document.getElementById(id).value.trim(); }
function setVal(id, v) { document.getElementById(id).value = v || ""; }

function clearForm() {
  ["f-id","f-title","f-date","f-time","f-end","f-kind","f-track","f-location",
   "f-url","f-description"].forEach(function(id){ setVal(id, ""); });
}
function fill(e) {
  setVal("f-id", e.id); setVal("f-title", e.title); setVal("f-date", e.date);
  setVal("f-time", e.time); setVal("f-end", e.end); setVal("f-kind", e.kind);
  setVal("f-track", e.track); setVal("f-location", e.location);
  setVal("f-url", e.url); setVal("f-description", e.description);
  window.scrollTo({top: 0, behavior: "smooth"});
}
function payload() {
  return {id: val("f-id"), title: val("f-title"), date: val("f-date"),
    time: val("f-time"), end: val("f-end"), kind: val("f-kind"),
    track: val("f-track"), location: val("f-location"), url: val("f-url"),
    description: val("f-description")};
}
async function saveEvent() {
  try {
    var out = await api("/admin/api/events", {method: "POST",
      body: JSON.stringify(payload())});
    say(out.created ? "رویداد اضافه شد." : "رویداد به‌روز شد.", true);
    clearForm(); refresh();
  } catch (e) { say(e.message, false); }
}
async function removeEvent(id) {
  if (!confirm("حذف رویداد «" + id + "»؟")) return;
  try {
    await api("/admin/api/events/" + encodeURIComponent(id), {method: "DELETE"});
    say("حذف شد.", true); refresh();
  } catch (e) { say(e.message, false); }
}
async function publish() {
  try {
    var out = await api("/admin/api/publish", {method: "POST"});
    say("منتشر شد: " + out.written.join(" ، "), true);
  } catch (e) { say(e.message, false); }
}
async function broadcast() {
  var text = document.getElementById("b-text").value.trim();
  if (!text) { say("متن خالی است.", false); return; }
  try {
    var out = await api("/admin/api/broadcast", {method: "POST",
      body: JSON.stringify({text: text})});
    say("ارسال به " + out.sent + " مقصد.", true);
    document.getElementById("b-text").value = "";
  } catch (e) { say(e.message, false); }
}
async function refresh() {
  try {
    var data = await api("/admin/api/events", {method: "GET"});
    var rows = document.getElementById("rows");
    rows.innerHTML = "";
    data.events.forEach(function(e) {
      var tr = document.createElement("tr");
      [e.title, e.date + " " + e.time, e.track || e.kind || "-"].forEach(function(cell) {
        var td = document.createElement("td"); td.textContent = cell; tr.appendChild(td);
      });
      var td = document.createElement("td");
      var edit = document.createElement("button");
      edit.textContent = "ویرایش"; edit.onclick = function(){ fill(e); };
      var del = document.createElement("button");
      del.textContent = "حذف"; del.className = "danger";
      del.onclick = function(){ removeEvent(e.id); };
      td.appendChild(edit); td.appendChild(document.createTextNode(" "));
      td.appendChild(del); tr.appendChild(td);
      rows.appendChild(tr);
    });
    var stats = await api("/admin/api/stats", {method: "GET"});
    document.getElementById("stats").textContent =
      "رویدادها: " + stats.events + " | مشترکین: " + stats.subscribers +
      " | فید: " + (stats.feed || "نامشخص");
  } catch (e) {
    say(e.message, false);
    document.getElementById("app").hidden = true;
    document.getElementById("login").hidden = false;
  }
}
function boot() {
  document.getElementById("login").hidden = true;
  document.getElementById("app").hidden = false;
  refresh();
}
if (HAS_TOKEN && tok()) { boot(); }
</script>
</body>
</html>
"""
