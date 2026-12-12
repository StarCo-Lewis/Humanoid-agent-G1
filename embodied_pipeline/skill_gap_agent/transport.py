"""Exactly one HTTP request: no retry, no redirect, no fallback. Tests inject a sender."""

import json
import time
import urllib.error
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_request(endpoint, payload, api_key, timeout):
    """``(http_status|None, headers, body_bytes, elapsed_s, transport_error|None)``."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(endpoint, data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + api_key})
    started = time.monotonic()
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as rsp:
            return rsp.status, dict(rsp.headers), rsp.read(), time.monotonic() - started, None
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read(), time.monotonic() - started, None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, {}, b"", time.monotonic() - started, type(exc).__name__


def message_content(body_bytes):
    """Assistant text of an OpenAI-compatible chat completion body."""
    envelope = json.loads(body_bytes.decode("utf-8"))
    return envelope["choices"][0]["message"]["content"], envelope.get("usage")


def parse_document(text):
    """JSON object from the assistant text; a single ```json fence is tolerated."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return json.loads(text)
