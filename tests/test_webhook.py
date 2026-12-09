import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.messaging.mock import MockAdapter
from sacebot.messaging.telegram_like import TelegramLikeAdapter
from sacebot.webhook import Handler


class FakeBale(MockAdapter):
    name = "bale"

    def to_incoming(self, update):
        return TelegramLikeAdapter.parse_update("bale", update)


class WebhookTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(webhook_secret="test-secret")
        self.adapter = FakeBale()
        self.dispatcher = Dispatcher([self.adapter], [], self.settings)
        self.server = __import__("http.server", fromlist=["ThreadingHTTPServer"]).ThreadingHTTPServer(
            ("127.0.0.1", 0), Handler)
        self.server.settings = self.settings
        self.server.dispatcher = self.dispatcher
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_health_and_miniapp_page(self):
        with urlopen(f"{self.base}/health", timeout=5) as response:
            payload = json.loads(response.read())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["adapters"], ["bale"])
        with urlopen(f"{self.base}/", timeout=5) as response:
            html = response.read().decode()
        self.assertIn("miniapp.js", html)
        self.assertIn("frame-src", response.headers.get("Content-Security-Policy", ""))
        self.assertNotIn("X-Frame-Options", response.headers)

    def test_webhook_requires_secret(self):
        body = json.dumps({"update_id": 1, "message": {"text": "/help", "chat": {"id": 7}}}).encode()
        request = Request(f"{self.base}/webhook/bale", data=body,
                          headers={"Content-Type": "application/json"}, method="POST")
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 401)
        caught.exception.read()
        caught.exception.close()

    def test_webhook_dispatches_with_secret(self):
        body = json.dumps({"update_id": 1, "message": {"text": "/help", "chat": {"id": 7}}}).encode()
        request = Request(f"{self.base}/webhook/bale?secret=test-secret", data=body,
                          headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(len(self.adapter.sent), 1)
        self.assertIn("/events", self.adapter.sent[0].text)


if __name__ == "__main__":
    unittest.main()
