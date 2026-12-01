"""A password on a page: where it is kept, how it is checked, and the cookie it buys.

One password per season opens that season's whole story on one page
(backend/narrative_page.py). The operator sets it:

    python -m backend.page_password set <season>     reads the password from standard input
    python -m backend.page_password clear <season>
    python -m backend.page_password status

The store (~/.kublai/state/agent-survivor/page-passwords.json, mode 600) keeps
a salted scrypt hash and a random signing key for each season: never the
password, and nothing here goes into the repository. A right password buys a
signed cookie that names the season and its expiry. Setting a new password
makes a new signing key, so every cookie bought with the old one stops working.

How many tries a visitor gets is the caller's business (backend/api.py).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Any

COOKIE = "as_page"
LASTS_S = 30 * 24 * 3600
MIN_LENGTH = 6
MAX_LENGTH = 200
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


def store_path() -> Path:
    return Path(os.environ.get("SURVIVOR_PAGE_PASSWORDS") or Path.home() / ".kublai" / "state" / "agent-survivor" / "page-passwords.json")


def _load() -> dict[str, Any]:
    try:
        data = json.loads(store_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict[str, Any]) -> None:
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()


def set_password(season: str, password: str) -> None:
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise ValueError(f"a password is {MIN_LENGTH} to {MAX_LENGTH} characters")
    salt = secrets.token_bytes(16)
    data = _load()
    data[season] = {"salt": salt.hex(), "hash": _hash(password, salt), "sign": secrets.token_hex(32),
                    "set_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    _save(data)


def clear(season: str) -> bool:
    data = _load()
    if season not in data:
        return False
    del data[season]
    _save(data)
    return True


def has(season: str) -> bool:
    return isinstance(_load().get(season), dict)


def check(season: str, password: str | None) -> bool:
    """Is this the season's password? A season with none set opens for nothing."""
    row = _load().get(season)
    if not isinstance(row, dict) or not isinstance(password, str) or not 0 < len(password) <= MAX_LENGTH:
        return False
    try:
        return hmac.compare_digest(_hash(password, bytes.fromhex(row["salt"])), str(row["hash"]))
    except (KeyError, ValueError):
        return False


def _sign(row: dict[str, Any], body: str) -> str:
    return base64.urlsafe_b64encode(hmac.new(bytes.fromhex(row["sign"]), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")


def cookie_for(season: str, now: float | None = None) -> tuple[str, int] | None:
    """The cookie a right password buys, "v1.<expiry>.<signature>", and how long it lasts."""
    row = _load().get(season)
    if not isinstance(row, dict):
        return None
    expiry = int((time.time() if now is None else now) + LASTS_S)
    return f"v1.{expiry}.{_sign(row, f'v1.{season}.{expiry}')}", LASTS_S


def cookie_opens(season: str, value: str | None, now: float | None = None) -> bool:
    """Did we sign this cookie for this season, with its current password, and has it not run out?"""
    row = _load().get(season)
    if not isinstance(row, dict) or not value or len(value) > 120:
        return False
    parts = value.split(".")
    if len(parts) != 3 or parts[0] != "v1" or not parts[1].isdigit():
        return False
    try:
        signed = _sign(row, f"v1.{season}.{parts[1]}")
    except (KeyError, ValueError):
        return False
    return hmac.compare_digest(signed, parts[2]) and int(parts[1]) >= (time.time() if now is None else now)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "set":
        password = sys.stdin.readline().rstrip("\r\n")
        try:
            set_password(args[1], password)
        except ValueError as err:
            print(f"not set: {err}")
            return 1
        print(f"password set for {args[1]}")
        return 0
    if len(args) == 2 and args[0] == "clear":
        print("cleared" if clear(args[1]) else "no password was set")
        return 0
    if args == ["status"]:
        for season, row in sorted(_load().items()):
            print(f"{season}  set {row.get('set_at') or '?'}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
