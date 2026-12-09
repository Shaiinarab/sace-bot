"""The live transport probe is the only check that proves a real API reads our body.

It cannot run in CI (no bot token), so the decision logic around it has to be
tested here instead: the probe must pass on "chat not found" and fail when the
API says the parameters never arrived.
"""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

from sacebot.messaging.base import IncomingMessage
from sacebot.messaging.http import ApiError

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify-live.py"


def load_verifier():
    spec = importlib.util.spec_from_file_location("verify_live", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Report:
    """Minimal stand-in for the verifier's Report: records the verdict."""

    def __init__(self):
        self.checks = []

    def check(self, label, ok, detail=""):
        self.checks.append((label, ok, detail))

    def ok(self):
        return all(ok for _, ok, _ in self.checks)


class StubAdapter:
    def __init__(self, error: Exception | None):
        self.error = error
        self.sent = []

    def send_message(self, message):
        self.sent.append(message)
        if self.error:
            raise self.error
        return True


class TransportProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.verifier = load_verifier()

    def test_rejects_a_chat_that_does_not_exist(self):
        report = Report()
        self.verifier.transport_probe(
            StubAdapter(ApiError("HTTP 400: {\"description\":\"Bad Request: chat not found\"}")),
            report)
        self.assertTrue(report.ok(), report.checks)

    def test_fails_when_the_api_saw_no_parameters(self):
        # This is exactly what the old GET-with-JSON-body bug produced.
        report = Report()
        self.verifier.transport_probe(
            StubAdapter(ApiError("HTTP 400: {\"description\":\"Bad Request: chat_id is empty\"}")),
            report)
        self.assertFalse(report.ok())
        self.assertIn("incomplete request", report.checks[0][2])

    def test_fails_when_the_api_saw_no_text(self):
        report = Report()
        self.verifier.transport_probe(
            StubAdapter(ApiError("HTTP 400: {\"description\":\"Bad Request: message text is empty\"}")),
            report)
        self.assertFalse(report.ok())

    def test_refuses_to_pass_a_send_that_succeeded(self):
        report = Report()
        self.verifier.transport_probe(StubAdapter(None), report)
        self.assertFalse(report.ok(), "chat id 1 must never accept a message")
        self.assertIn("refusing", report.checks[0][2])

    def test_fails_on_a_network_error(self):
        report = Report()
        self.verifier.transport_probe(StubAdapter(OSError("connection reset")), report)
        self.assertFalse(report.ok())

    def test_probe_sends_a_harmless_chat_id(self):
        report = Report()
        adapter = StubAdapter(ApiError("chat not found"))
        self.verifier.transport_probe(adapter, report)
        self.assertEqual(adapter.sent[0].chat_id, "1")


class LiveAdapterSpecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.verifier = load_verifier()

    def test_both_channels_are_known(self):
        self.assertEqual(sorted(self.verifier.LIVE_ADAPTERS), ["bale", "telegram"])

    def test_telegram_accepts_the_bot_token_alias(self):
        self.assertIn("TELEGRAM_BOT_TOKEN",
                      self.verifier.LIVE_ADAPTERS["telegram"]["token_envs"])

    def test_hosts_are_the_real_ones(self):
        self.assertEqual(self.verifier.LIVE_ADAPTERS["bale"]["host"], "tapi.bale.ai")
        self.assertEqual(self.verifier.LIVE_ADAPTERS["telegram"]["host"], "api.telegram.org")


if __name__ == "__main__":
    unittest.main()
