"""Small JSON HTTP client with retry/backoff. Never logs or returns tokens in errors."""
from __future__ import annotations

import json
import logging
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

log = logging.getLogger(__name__)


class ApiError(RuntimeError):
    pass


def request_json(url: str, *, method: str = "GET", payload: dict | None = None,
                 timeout: int = 15, retries: int = 3) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"

    for attempt in range(retries + 1):
        request = Request(url, data=body, headers=headers, method=method)
        try:
            with urlopen(request, timeout=timeout) as response:
                raw = response.read()
            parsed = json.loads(raw or b"{}")
            if not isinstance(parsed, dict):
                raise ApiError("unexpected response shape")
            return parsed
        except HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(300).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 - best-effort diagnostics only
                pass
            if exc.code == 429 or 500 <= exc.code < 600:
                if attempt < retries:
                    retry_after = exc.headers.get("Retry-After")
                    delay = min(float(retry_after), 30.0) if retry_after and retry_after.isdigit() else 2 ** attempt
                    log.warning("API retryable error %s, sleeping %ss", exc.code, delay)
                    time.sleep(delay)
                    continue
            raise ApiError(f"HTTP {exc.code}: {detail}") from None
        except (URLError, TimeoutError, OSError) as exc:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise ApiError(f"network error: {type(exc).__name__}") from None
        except json.JSONDecodeError:
            raise ApiError("invalid JSON response") from None
    raise ApiError("retries exhausted")


def check_api_result(response: dict):
    """Unwrap Telegram/Bale `{ok, result}` envelopes. Result may be a list."""
    if not response.get("ok"):
        raise ApiError(f"API error {response.get('error_code', '?')}: "
                       f"{str(response.get('description', ''))[:200]}")
    return response.get("result")
