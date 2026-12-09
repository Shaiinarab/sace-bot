"""Calendar unification, subscriptions, and the admin panel."""
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from sacebot import admin, sync
from sacebot.clock import gregorian_to_jalali, jalali_to_gregorian
from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.events import Event
from sacebot.messaging.base import IncomingMessage
from sacebot.messaging.mock import MockAdapter
from sacebot.subscribers import WILDCARD, Subscriptions

CALENDAR_DOC = {
    "schema_version": "1.0.0",
    "timezone": "Asia/Tehran",
    "policy": {
        "blackout_periods": [
            {"id": "winter", "start": "1405-10-15", "end": "1406-01-15",
             "reason_fa": "امتحانات"},
        ]
    },
    "events": [{"id": "their-proposal", "title": "proposal", "date": None,
                "status": "proposed-unconfirmed"}],
    "change_log": [{"actor": "them", "date": "1405-09-01", "reason": "x"}],
}

EVENTS = [
    Event(id="git", title="کارگاه گیت", date="2026-12-20", time="18:00",
          kind="کارگاه", track="مهندسی نرم‌افزار"),
    Event(id="ai", title="سخنرانی", date="2027-04-20", time="19:00",
          kind="سخنرانی", track="AI"),
]


def make_root(tmp: str) -> Path:
    root = Path(tmp) / "sace-bot"
    (root / "web").mkdir(parents=True)
    (root / "config").mkdir()
    return root


class JalaliTests(unittest.TestCase):
    def test_nowruz_round_trip(self):
        gy, gm, gd = jalali_to_gregorian(1405, 1, 1)
        self.assertEqual((gy, gm, gd), (2026, 3, 21))
        self.assertEqual(gregorian_to_jalali(2026, 3, 21), (1405, 1, 1))

    def test_inverse_agrees_for_a_range_of_days(self):
        for jy in (1404, 1405, 1406):
            for jm in range(1, 13):
                gy, gm, gd = jalali_to_gregorian(jy, jm, 15)
                self.assertEqual(gregorian_to_jalali(gy, gm, gd), (jy, jm, 15),
                                 f"{jy}-{jm}-15")


class BlackoutTests(unittest.TestCase):
    def test_reads_policy_as_gregorian_windows(self):
        windows = sync.blackout_windows(json.dumps(CALENDAR_DOC))
        self.assertEqual(len(windows), 1)
        start, end, name = windows[0]
        self.assertEqual(name, "winter")
        self.assertLess(start, end)

    def test_flags_an_event_inside_the_window(self):
        windows = sync.blackout_windows(json.dumps(CALENDAR_DOC))
        inside = Event(id="x", title="x", date="2027-01-10", time="19:00")
        offenders = sync.events_in_blackout([inside], windows)
        self.assertEqual(len(offenders), 1)
        self.assertEqual(offenders[0][0].id, "x")

    def test_allows_an_event_after_the_window(self):
        windows = sync.blackout_windows(json.dumps(CALENDAR_DOC))
        after = Event(id="x", title="x", date="2027-04-20", time="19:00")
        self.assertEqual(sync.events_in_blackout([after], windows), [])

    def test_malformed_policy_is_ignored_not_fatal(self):
        self.assertEqual(sync.blackout_windows("not json"), [])
        self.assertEqual(sync.blackout_windows('{"policy": {}}'), [])


class SaceCalendarMergeTests(unittest.TestCase):
    def test_preserves_their_events_policy_and_changelog(self):
        merged = json.loads(sync.merge_calendar_schedule(json.dumps(CALENDAR_DOC), EVENTS))
        # Their proposals are not ours to rewrite.
        self.assertEqual(merged["events"], CALENDAR_DOC["events"])
        self.assertEqual(merged["policy"], CALENDAR_DOC["policy"])
        self.assertEqual(merged["change_log"], CALENDAR_DOC["change_log"])
        # Ours land in a separate block.
        self.assertEqual([e["id"] for e in merged["schedule"]], ["git", "ai"])

    def test_schedule_uses_jalali_dates(self):
        merged = json.loads(sync.merge_calendar_schedule(json.dumps(CALENDAR_DOC), EVENTS))
        entry = next(e for e in merged["schedule"] if e["id"] == "git")
        self.assertEqual(entry["date_gregorian"], "2026-12-20")
        self.assertEqual(entry["date_jalali"], "1405-09-29")

    def test_does_not_fabricate_approval_metadata(self):
        # Their schema requires approved_by/approval_reference before a date may be
        # exact. We must not invent them just to squeeze into `events`.
        merged = json.loads(sync.merge_calendar_schedule(json.dumps(CALENDAR_DOC), EVENTS))
        self.assertNotIn("approved_by", json.dumps(merged["schedule"]))

    def test_missing_file_starts_a_new_document(self):
        merged = json.loads(sync.merge_calendar_schedule("", EVENTS))
        self.assertEqual(merged["schema_version"], "1.0.0")
        self.assertEqual(len(merged["schedule"]), 2)


class SyncAndCheckTests(unittest.TestCase):
    def test_sync_then_check_is_clean_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            calendar = Path(tmp) / "calendar.json"
            calendar.write_text(json.dumps(CALENDAR_DOC), encoding="utf-8")
            bridges = sync.build_bridges(root, EVENTS, calendar)

            sync.sync(bridges, EVENTS)
            self.assertEqual([r[1] for r in sync.check(bridges, EVENTS)], ["ok"] * 3)
            # Second run must not introduce drift: the artifacts are deterministic.
            sync.sync(bridges, EVENTS)
            self.assertEqual([r[1] for r in sync.check(bridges, EVENTS)], ["ok"] * 3)

    def test_check_reports_drift_with_a_line_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            bridges = sync.build_bridges(root, EVENTS, Path(tmp) / "nope.json")
            sync.sync(bridges, EVENTS)
            (root / "web" / "events.json").write_text('{"events": []}\n', encoding="utf-8")

            results = dict((n, (s, d)) for n, s, d in sync.check(bridges, EVENTS))
            status, detail = results["web/events.json"]
            self.assertEqual(status, "drift")
            self.assertIn("line", detail)

    def test_missing_required_artifact_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            bridges = sync.build_bridges(root, EVENTS, Path(tmp) / "nope.json")
            results = dict((n, s) for n, s, _ in sync.check(bridges, EVENTS))
            self.assertEqual(results["web/events.json"], "missing")

    def test_optional_calendar_is_skipped_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            bridges = sync.build_bridges(root, EVENTS, Path(tmp) / "nope.json")
            sync.sync(bridges, EVENTS)
            results = dict((n, s) for n, s, _ in sync.check(bridges, EVENTS))
            self.assertEqual(results["SACE-calendar/calendar.json"], "skipped")

    def test_ics_keeps_crlf_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            bridges = sync.build_bridges(root, EVENTS, Path(tmp) / "nope.json")
            sync.sync(bridges, EVENTS)
            raw = (root / "web" / "calendar.ics").read_bytes()
            self.assertIn(b"\r\n", raw)


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "subscribers.json"
        self.subs = Subscriptions(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_subscribe_and_match(self):
        self.subs.subscribe("bale", "1", "AI")
        sub = self.subs.get("bale", "1")
        self.assertTrue(sub.wants("AI"))
        self.assertFalse(sub.wants("مهندسی نرم‌افزار"))

    def test_wildcard_matches_everything(self):
        self.subs.subscribe("bale", "1", WILDCARD)
        self.assertTrue(self.subs.get("bale", "1").wants("anything"))

    def test_event_subscription_matches_by_id(self):
        self.subs.subscribe_event("bale", "1", "git")
        self.assertTrue(self.subs.get("bale", "1").wants("", "git"))
        self.assertFalse(self.subs.get("bale", "1").wants("", "ai"))

    def test_unsubscribe_removes_only_that_topic(self):
        self.subs.subscribe("bale", "1", "AI")
        self.subs.subscribe("bale", "1", "WEB")
        self.subs.unsubscribe("bale", "1", "AI")
        self.assertEqual(self.subs.get("bale", "1").tracks, ["WEB"])

    def test_remove_deletes_the_subscriber(self):
        self.subs.subscribe("bale", "1", "AI")
        self.assertTrue(self.subs.remove("bale", "1"))
        self.assertIsNone(self.subs.get("bale", "1"))
        self.assertFalse(self.subs.remove("bale", "1"))

    def test_persists_across_instances(self):
        self.subs.subscribe("bale", "1", "AI")
        self.subs.subscribe("telegram", "2", "WEB", name="سارا")
        reloaded = Subscriptions(self.path)
        self.assertEqual(reloaded.count(), 2)
        self.assertEqual(reloaded.get("telegram", "2").name, "سارا")

    def test_recipients_are_targeted(self):
        self.subs.subscribe("bale", "1", "AI")
        self.subs.subscribe("bale", "2", "WEB")
        self.subs.subscribe("bale", "3", WILDCARD)
        got = sorted(s.chat_id for s in self.subs.recipients("AI"))
        self.assertEqual(got, ["1", "3"])

    def test_topics_counts(self):
        self.subs.subscribe("bale", "1", "AI")
        self.subs.subscribe("bale", "2", "AI")
        self.assertEqual(self.subs.topics(), {"AI": 2})

    def test_empty_topic_is_ignored(self):
        self.subs.subscribe("bale", "1", "   ")
        self.assertEqual(self.subs.get("bale", "1").tracks, [])


class DispatcherSubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.adapter = MockAdapter()
        self.settings = Settings(state_dir=Path(self.tmp.name))
        self.subs = Subscriptions(Path(self.tmp.name) / "subscribers.json")
        self.dispatcher = Dispatcher([self.adapter], EVENTS, self.settings, self.subs)

    def tearDown(self):
        self.tmp.cleanup()

    def msg(self, text, chat_id="chat-1"):
        return IncomingMessage(adapter="mock", chat_id=chat_id, text=text, user_id=1)

    def test_subscribe_without_argument_lists_topics(self):
        self.dispatcher.handle(self.msg("/subscribe"))
        keyboard = self.adapter.sent[-1].inline_keyboard
        self.assertTrue(keyboard)
        self.assertIn("sub:AI", json.dumps(keyboard))

    def test_subscribe_with_argument_registers(self):
        self.dispatcher.handle(self.msg("/subscribe AI"))
        self.assertEqual(self.subs.get("mock", "chat-1").tracks, ["AI"])

    def test_unknown_topic_is_rejected(self):
        self.dispatcher.handle(self.msg("/subscribe NFT"))
        self.assertIn("ثبت نشده", self.adapter.sent[-1].text)
        self.assertIsNone(self.subs.get("mock", "chat-1"))

    def test_callback_subscribes(self):
        self.dispatcher.handle(IncomingMessage(
            adapter="mock", chat_id="chat-1", callback_id="cb1",
            callback_data="sub:AI", user_id=1))
        self.assertEqual(self.subs.get("mock", "chat-1").tracks, ["AI"])

    def test_mytracks_reports(self):
        self.subs.subscribe("mock", "chat-1", "AI")
        self.dispatcher.handle(self.msg("/mytracks"))
        self.assertIn("AI", self.adapter.sent[-1].text)

    def test_stop_removes(self):
        self.subs.subscribe("mock", "chat-1", "AI")
        self.dispatcher.handle(self.msg("/stop"))
        self.assertIsNone(self.subs.get("mock", "chat-1"))

    def test_notify_event_reaches_only_matching_subscribers(self):
        self.subs.subscribe("mock", "ai-fan", "AI")
        self.subs.subscribe("mock", "web-fan", "مهندسی نرم‌افزار")
        sent = self.dispatcher.notify_event(EVENTS[1], "متن")
        targets = [m.chat_id for m in self.adapter.sent]
        self.assertIn("dry-run", targets)   # the announce channel always gets it
        self.assertIn("ai-fan", targets)
        self.assertNotIn("web-fan", targets)
        self.assertEqual(sent, 2)


class AdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "events.json"
        self.path.write_text(json.dumps({"events": []}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def payload(self, **overrides):
        base = {"id": "git", "title": "کارگاه گیت", "date": "2026-12-20",
                "time": "18:00", "kind": "کارگاه", "track": "مهندسی نرم‌افزار",
                "location": "سالن", "url": "", "description": "توضیح"}
        base.update(overrides)
        return base

    def test_create_then_list(self):
        result = admin.upsert(self.path, self.payload())
        self.assertTrue(result["created"])
        self.assertEqual([e["id"] for e in admin.list_events(self.path)], ["git"])

    def test_update_replaces_in_place(self):
        admin.upsert(self.path, self.payload())
        result = admin.upsert(self.path, self.payload(title="عنوان تازه"))
        self.assertFalse(result["created"])
        events = admin.list_events(self.path)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "عنوان تازه")

    def test_delete(self):
        admin.upsert(self.path, self.payload())
        self.assertTrue(admin.delete(self.path, "git"))
        self.assertEqual(admin.list_events(self.path), [])
        self.assertFalse(admin.delete(self.path, "git"))

    def test_rejects_a_jalali_date_with_a_helpful_message(self):
        # A cultural head typing Shamsi is the likeliest mistake on this form.
        with self.assertRaises(admin.ValidationError) as caught:
            admin.upsert(self.path, self.payload(date="1405-09-29"))
        self.assertIn("شمسی", str(caught.exception))

    def test_rejects_out_of_range_years(self):
        for bad in ("0001-01-01", "1405-09-29", "9999-12-31"):
            with self.assertRaises(admin.ValidationError):
                admin.upsert(self.path, self.payload(date=bad))

    def test_rejects_short_and_long_dates(self):
        for bad in ("2027-1-1", "2027-01-10T00:00", "27-01-10"):
            with self.assertRaises(admin.ValidationError):
                admin.upsert(self.path, self.payload(date=bad))

    def test_rejects_bad_time(self):
        with self.assertRaises(admin.ValidationError):
            admin.upsert(self.path, self.payload(time="25:00"))

    def test_rejects_bad_id(self):
        with self.assertRaises(admin.ValidationError):
            admin.upsert(self.path, self.payload(id="کارگاه گیت"))

    def test_rejects_non_http_url(self):
        with self.assertRaises(admin.ValidationError):
            admin.upsert(self.path, self.payload(url="javascript:alert(1)"))

    def test_rejects_empty_title(self):
        with self.assertRaises(admin.ValidationError):
            admin.upsert(self.path, self.payload(title="   "))

    def test_end_time_is_optional_and_validated(self):
        admin.upsert(self.path, self.payload(end="20:00"))
        self.assertEqual(admin.list_events(self.path)[0]["end"], "20:00")
        with self.assertRaises(admin.ValidationError):
            admin.upsert(self.path, self.payload(id="x", end="nope"))

    def test_token_auth_is_fail_closed(self):
        closed = Settings(admin_panel_token="")
        self.assertFalse(admin.allowed(closed, {"authorization": "Bearer anything"}))
        self.assertFalse(admin.authorized(closed, ""))

        open_ = Settings(admin_panel_token="secret")
        self.assertTrue(admin.allowed(open_, {"authorization": "Bearer secret"}))
        self.assertTrue(admin.allowed(open_, {"x-admin-token": "secret"}))
        self.assertFalse(admin.allowed(open_, {"authorization": "Bearer wrong"}))

    def test_page_loads_nothing_from_the_network(self):
        # The panel must work on an air-gapped campus network with no CDN access.
        page = admin.render_page(Settings(admin_panel_token="x"))
        for pattern in ('src="http', "src='http", 'href="http', "href='http",
                        "@import", "url(http"):
            self.assertNotIn(pattern, page)
        self.assertEqual(page.count("<script>"), 1)
        self.assertEqual(page.count("</script>"), 1)


if __name__ == "__main__":
    unittest.main()
