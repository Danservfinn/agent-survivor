"""Sending email through Resend, and reading what Resend reports back.

The key and the sender's details live in their own file (0600), read here and
never put into the process environment, so the season runner, which inherits
the API's environment, never holds them (the same rule as entry_payments).

    ~/.kublai/secrets/agent-survivor-mail.env
        MAIL_ON=1                      sending is off until this says 1
        RESEND_API_KEY=re_...
        MAIL_FROM=Agent Survivor <rounds@agentsurvivor.com>
        MAIL_REPLY_TO=d@kurult.ai
        MAIL_POSTAL=<a postal address: required in commercial email in the US>
        RESEND_WEBHOOK_SECRET=whsec_...

With sending off (or anything missing) every send answers {"ok": False,
"off": True} and nothing leaves the machine.

Standard library only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

API = "https://api.resend.com/emails"
WEBHOOK_TOLERANCE_S = 300
_RETRY = (1.0, 3.0, 8.0)
PACE_S = 0.6  # Resend allows two requests a second; stay under it


def _path() -> Path:
    return Path(os.environ.get("SURVIVOR_MAIL_ENV_FILE") or Path.home() / ".kublai" / "secrets" / "agent-survivor-mail.env")


def config() -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = _path().read_text()
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def enabled(cfg: dict[str, str] | None = None) -> bool:
    cfg = config() if cfg is None else cfg
    return cfg.get("MAIL_ON") == "1" and all(cfg.get(k) for k in ("RESEND_API_KEY", "MAIL_FROM", "MAIL_POSTAL"))


def postal() -> str:
    return config().get("MAIL_POSTAL", "")


def _post(payload: dict[str, Any], key: str, idempotency_key: str | None) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "agent-survivor-mailer/1"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key[:256]
    request = urllib.request.Request(API, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode() or "{}")
        except ValueError:
            body = {}
        return exc.code, body


def send(to: str, subject: str, html: str, text: str, *, idempotency_key: str | None = None,
         headers: dict[str, str] | None = None, tag: str | None = None, post=None, sleep=time.sleep) -> dict[str, Any]:
    """Send one email. The idempotency key names this exact email, so a retry
    (ours or after a restart) can never deliver it twice. Never raises."""
    cfg = config()
    if not enabled(cfg):
        return {"ok": False, "off": True}
    payload: dict[str, Any] = {"from": cfg["MAIL_FROM"], "to": [to], "subject": subject, "html": html, "text": text}
    if cfg.get("MAIL_REPLY_TO"):
        payload["reply_to"] = cfg["MAIL_REPLY_TO"]
    if headers:
        payload["headers"] = headers
    if tag:
        payload["tags"] = [{"name": "kind", "value": tag}]
    post = post or _post
    last = "no answer"
    for wait in (*_RETRY, None):
        try:
            status, body = post(payload, cfg["RESEND_API_KEY"], idempotency_key)
        except Exception as exc:  # noqa: BLE001 - a network failure is retried, then reported
            status, body = 0, {"message": type(exc).__name__}
        if 200 <= status < 300:
            return {"ok": True, "id": body.get("id")}
        last = f"{status}: {str(body.get('message') or body.get('name') or '')[:160]}"
        if status not in (0, 429) and status < 500:
            break  # refused for a reason a retry will not change
        if wait is None:
            break
        sleep(wait)
    return {"ok": False, "error": last}


def verify_webhook(raw: bytes, headers: dict[str, str], secret: str | None = None, now: float | None = None) -> bool:
    """Resend signs webhooks the Svix way: HMAC-SHA256 over "<id>.<timestamp>.<body>"
    with the secret's base64 part, sent as "v1,<base64>" (several, space-separated)."""
    secret = secret if secret is not None else config().get("RESEND_WEBHOOK_SECRET", "")
    lower = {k.lower(): v for k, v in headers.items()}
    msg_id, stamp, given = lower.get("svix-id"), lower.get("svix-timestamp"), lower.get("svix-signature")
    if not (secret and msg_id and stamp and given and stamp.isdigit()):
        return False
    if abs((time.time() if now is None else now) - int(stamp)) > WEBHOOK_TOLERANCE_S:
        return False
    try:
        key = base64.b64decode(secret.split("_", 1)[1] if secret.startswith("whsec_") else secret)
    except (ValueError, IndexError):
        return False
    expected = base64.b64encode(hmac.new(key, f"{msg_id}.{stamp}.".encode() + raw, hashlib.sha256).digest()).decode()
    return any(hmac.compare_digest(expected, part.split(",", 1)[1]) for part in given.split() if "," in part)
