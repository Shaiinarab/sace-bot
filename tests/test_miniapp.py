import hashlib
import hmac
import time
import unittest
from urllib.parse import urlencode

from sacebot.miniapp import (keyboard_button, miniapp_url, parse_init_data,
                              parse_web_app_data, validate_init_data)

TOKEN = "123456:TESTTOKEN"


def signed_init_data(token=TOKEN, auth_date=None):
    fields = {
        "auth_date": str(auth_date or int(time.time())),
        "query_id": "AAHq",
        "user": '{"id":1,"first_name":"Shai"}',
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(token.encode(), b"WebAppData", hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class MiniAppTests(unittest.TestCase):
    def test_validation(self):
        raw = signed_init_data()
        data = validate_init_data(raw, TOKEN)
        self.assertEqual(data["user"], '{"id":1,"first_name":"Shai"}')

    def test_bad_signature(self):
        with self.assertRaises(ValueError):
            validate_init_data(signed_init_data() + "x", TOKEN)

    def test_stale(self):
        with self.assertRaises(ValueError):
            validate_init_data(signed_init_data(auth_date=1), TOKEN)

    def test_wrong_token(self):
        with self.assertRaises(ValueError):
            validate_init_data(signed_init_data(), "123456:OTHER")

    def test_helpers(self):
        self.assertEqual(parse_init_data("a=1&b=2"), {"a": "1", "b": "2"})
        self.assertEqual(parse_web_app_data('{"action":"hi"}')["action"], "hi")
        self.assertEqual(parse_web_app_data("plain")["raw"], "plain")
        self.assertEqual(keyboard_button("تقویم", "https://x.test")["web_app"]["url"], "https://x.test")
        self.assertEqual(miniapp_url("https://ble.ir/bot", start_param="menu"),
                         "https://ble.ir/bot?startapp=menu")


if __name__ == "__main__":
    unittest.main()
