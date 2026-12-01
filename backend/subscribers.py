"""Subscribers: who asked for each round by email, and the cookie that lets
them read the reports.

Its own SQLite file, outside the public artifacts tree and never through the
game's database (the same rule as backend/entries_store.py), mode 0600. It
holds an email address, a status, two random link tokens, the page the person
signed up on, the wording they agreed to, and a keyed hash of their network
address (for rate limits; it is not anonymous data). No password, no name.

Statuses: pending -> confirmed -> unsubscribed
          pending | confirmed -> bounced | complained   (the mail provider said so)

Only a confirmed address gets the daily email. Giving an address opens the
reports at once for 24 hours; confirming makes that last.

Standard library only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

STATUSES = ("pending", "confirmed", "unsubscribed", "bounced", "complained")
MAILABLE = ("confirmed",)
CONSENT_VERSION = "2026-12-01c: Follow the season: one email a round. Access to the reports comes with it."

COOKIE = "as_access"
PENDING_ACCESS_S = 24 * 3600
CONFIRMED_ACCESS_S = 400 * 24 * 3600  # the longest a browser keeps a cookie

CONFIRM_GAP_S = 600          # one confirmation email per address per ten minutes
CONFIRMS_PER_ADDRESS_DAY = 3
CONFIRMS_PER_DAY = 500       # every address typed into the form can cost one email

_EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")


def db_path() -> Path:
    return Path(os.environ.get("SURVIVOR_SUBSCRIBERS_DB") or Path.home() / ".kublai" / "state" / "agent-survivor" / "subscribers.db")


def key_path() -> Path:
    return Path(os.environ.get("SURVIVOR_ACCESS_KEY_FILE") or Path.home() / ".kublai" / "secrets" / "agent-survivor-access-key")


def _key() -> bytes:
    """The signing key for access cookies and address hashes; made on first use, mode 0600."""
    path = key_path()
    try:
        value = path.read_bytes().strip()
        if len(value) >= 32:
            return value
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_hex(32).encode()
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(value)
    tmp.chmod(0o600)
    os.replace(tmp, path)
    return value


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists()
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    if fresh:
        os.chmod(path, 0o600)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS Subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'pending',
            access_token TEXT NOT NULL UNIQUE,
            unsub_token TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL DEFAULT '',
            consent TEXT NOT NULL DEFAULT '',
            ip_hash TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            confirmed_at REAL,
            unsubscribed_at REAL,
            confirm_sent_at REAL,
            confirm_day TEXT NOT NULL DEFAULT '',
            confirm_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS Sends (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscriber_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            season TEXT NOT NULL DEFAULT '',
            episode INTEGER NOT NULL DEFAULT 0,
            provider_id TEXT,
            status TEXT NOT NULL DEFAULT 'claimed',
            created_at REAL NOT NULL,
            UNIQUE (subscriber_id, kind, season, episode)
        );
        CREATE TABLE IF NOT EXISTS MailEvents (
            event_id TEXT PRIMARY KEY,
            type TEXT NOT NULL,
            received_at REAL NOT NULL
        );
        """
    )
    return conn


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def normalize(email: Any) -> str:
    return str(email or "").strip().lower()[:254]


def valid(email: str) -> bool:
    return bool(_EMAIL.match(email)) and len(email) <= 254


def ip_hash(ip: str | None) -> str:
    return hmac.new(_key(), f"ip:{ip or ''}".encode(), hashlib.sha256).hexdigest()[:20]


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def get(subscriber_id: int) -> dict[str, Any] | None:
    with _db() as conn:
        return _row(conn.execute("SELECT * FROM Subscribers WHERE id = ?", (int(subscriber_id),)).fetchone())


def by_email(email: str) -> dict[str, Any] | None:
    with _db() as conn:
        return _row(conn.execute("SELECT * FROM Subscribers WHERE email = ?", (normalize(email),)).fetchone())


def _by_token(column: str, token: str | None) -> dict[str, Any] | None:
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token):
        return None
    with _db() as conn:
        return _row(conn.execute(f"SELECT * FROM Subscribers WHERE {column} = ?", (token,)).fetchone())


def by_access_token(token: str | None) -> dict[str, Any] | None:
    return _by_token("access_token", token)


def by_unsub_token(token: str | None) -> dict[str, Any] | None:
    return _by_token("unsub_token", token)


def subscribe(email: str, *, source: str = "", ip: str | None = None, now: float | None = None) -> dict[str, Any]:
    """Store an address (or find it). Someone who unsubscribed and asks again is
    pending again; a bounced or complained address stays as it is. Returns the row."""
    email = normalize(email)
    if not valid(email):
        raise ValueError("that does not look like an email address")
    now = time.time() if now is None else now
    with _db() as conn:
        row = conn.execute("SELECT * FROM Subscribers WHERE email = ?", (email,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO Subscribers (email, status, access_token, unsub_token, source, consent, ip_hash, created_at) VALUES (?, 'pending', ?, ?, ?, ?, ?, ?)",
                (email, secrets.token_urlsafe(24), secrets.token_urlsafe(24), str(source)[:120], CONSENT_VERSION, ip_hash(ip), now),
            )
        elif row["status"] == "unsubscribed":
            conn.execute("UPDATE Subscribers SET status = 'pending', unsubscribed_at = NULL, consent = ?, source = ? WHERE id = ?",
                         (CONSENT_VERSION, str(source)[:120], row["id"]))
        return dict(conn.execute("SELECT * FROM Subscribers WHERE email = ?", (email,)).fetchone())


def confirm(subscriber_id: int, now: float | None = None) -> bool:
    """pending -> confirmed. True when the address is confirmed afterwards."""
    with _db() as conn:
        conn.execute("UPDATE Subscribers SET status = 'confirmed', confirmed_at = ? WHERE id = ? AND status = 'pending'",
                     (time.time() if now is None else now, int(subscriber_id)))
        row = conn.execute("SELECT status FROM Subscribers WHERE id = ?", (int(subscriber_id),)).fetchone()
        return bool(row) and row["status"] == "confirmed"


def unsubscribe(subscriber_id: int, now: float | None = None) -> None:
    with _db() as conn:
        conn.execute("UPDATE Subscribers SET status = 'unsubscribed', unsubscribed_at = ? WHERE id = ? AND status IN ('pending', 'confirmed')",
                     (time.time() if now is None else now, int(subscriber_id)))


def mark(email: str, status: str) -> bool:
    """The mail provider reported a bounce or a complaint: never mail this address again."""
    if status not in ("bounced", "complained"):
        raise ValueError("status must be bounced or complained")
    with _db() as conn:
        return conn.execute("UPDATE Subscribers SET status = ? WHERE email = ?", (status, normalize(email))).rowcount == 1


def mailable() -> list[dict[str, Any]]:
    marks = ",".join("?" for _ in MAILABLE)
    with _db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM Subscribers WHERE status IN ({marks}) ORDER BY id", MAILABLE)]


def owed_confirmation(limit: int = 50) -> list[dict[str, Any]]:
    """Pending addresses that have never been sent a confirmation (sign-ups made while mail was off)."""
    with _db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM Subscribers WHERE status = 'pending' AND confirm_sent_at IS NULL ORDER BY id LIMIT ?", (int(limit),))]


def may_send_confirmation(subscriber: dict[str, Any], now: float | None = None) -> bool:
    """One confirmation per address per ten minutes, three a day, and a ceiling
    for the whole site: the form sends mail to any address typed into it."""
    now = time.time() if now is None else now
    if subscriber["status"] != "pending":
        return False
    if subscriber.get("confirm_sent_at") and now - float(subscriber["confirm_sent_at"]) < CONFIRM_GAP_S:
        return False
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    if subscriber.get("confirm_day") == day and int(subscriber.get("confirm_count") or 0) >= CONFIRMS_PER_ADDRESS_DAY:
        return False
    with _db() as conn:
        sent = conn.execute("SELECT COALESCE(SUM(confirm_count), 0) FROM Subscribers WHERE confirm_day = ?", (day,)).fetchone()[0]
    return int(sent) < CONFIRMS_PER_DAY


def note_confirmation_sent(subscriber_id: int, now: float | None = None) -> None:
    now = time.time() if now is None else now
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    with _db() as conn:
        conn.execute(
            "UPDATE Subscribers SET confirm_sent_at = ?, confirm_count = CASE WHEN confirm_day = ? THEN confirm_count + 1 ELSE 1 END, confirm_day = ? WHERE id = ?",
            (now, day, day, int(subscriber_id)),
        )


# --- sends: one row per (subscriber, kind, season, episode), so a send is safe to repeat

def claim_send(subscriber_id: int, kind: str, season: str = "", episode: int = 0) -> bool:
    """True when this email has not been sent or claimed before."""
    try:
        with _db() as conn:
            conn.execute("INSERT INTO Sends (subscriber_id, kind, season, episode, created_at) VALUES (?, ?, ?, ?, ?)",
                         (int(subscriber_id), kind, season, int(episode), time.time()))
        return True
    except sqlite3.IntegrityError:
        return False


def settle_send(subscriber_id: int, kind: str, season: str, episode: int, *, ok: bool, provider_id: str | None = None) -> None:
    """A sent email keeps its row; a failed one gives its claim back so the next pass tries again."""
    with _db() as conn:
        if ok:
            conn.execute("UPDATE Sends SET status = 'sent', provider_id = ? WHERE subscriber_id = ? AND kind = ? AND season = ? AND episode = ?",
                         (provider_id, int(subscriber_id), kind, season, int(episode)))
        else:
            conn.execute("DELETE FROM Sends WHERE subscriber_id = ? AND kind = ? AND season = ? AND episode = ? AND status = 'claimed'",
                         (int(subscriber_id), kind, season, int(episode)))


def seen_event(event_id: str, kind: str) -> bool:
    """Record a provider webhook event; True when it was handled before."""
    try:
        with _db() as conn:
            conn.execute("INSERT INTO MailEvents (event_id, type, received_at) VALUES (?, ?, ?)", (event_id[:200], kind[:80], time.time()))
        return False
    except sqlite3.IntegrityError:
        return True


def stats() -> dict[str, int]:
    with _db() as conn:
        out = {status: 0 for status in STATUSES}
        for row in conn.execute("SELECT status, COUNT(*) AS n FROM Subscribers GROUP BY status"):
            out[row["status"]] = row["n"]
        out["emails_sent"] = conn.execute("SELECT COUNT(*) FROM Sends WHERE status = 'sent'").fetchone()[0]
        return out


def remove(email: str) -> bool:
    """Delete a person's record on request (their sends too)."""
    with _db() as conn:
        row = conn.execute("SELECT id FROM Subscribers WHERE email = ?", (normalize(email),)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM Sends WHERE subscriber_id = ?", (row["id"],))
        conn.execute("DELETE FROM Subscribers WHERE id = ?", (row["id"],))
        return True


# --- the access cookie: "v1.<subscriber id>.<expiry>.<signature>"

def _sign(body: str) -> str:
    return base64.urlsafe_b64encode(hmac.new(_key(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")


def cookie_for(subscriber: dict[str, Any], now: float | None = None, *, can_confirm: bool = True) -> tuple[str, int]:
    """The cookie value for a subscriber and how many seconds it lasts: 24 hours
    until the address is confirmed, then as long as a browser keeps one.
    `can_confirm` is False while no confirmation email can be sent (mail off):
    then nobody could confirm, so the access lasts as if confirmed (2026-12-01)."""
    now = time.time() if now is None else now
    lasts = PENDING_ACCESS_S if subscriber["status"] == "pending" and can_confirm else CONFIRMED_ACCESS_S
    body = f"v1.{int(subscriber['id'])}.{int(now + lasts)}"
    return f"{body}.{_sign(body)}", lasts


def read_cookie(value: str | None, now: float | None = None) -> int | None:
    """The subscriber id in a cookie we signed that has not run out, else None."""
    if not value or len(value) > 200:
        return None
    parts = value.split(".")
    if len(parts) != 4 or parts[0] != "v1" or not parts[1].isdigit() or not parts[2].isdigit():
        return None
    body = ".".join(parts[:3])
    if not hmac.compare_digest(_sign(body), parts[3]):
        return None
    if int(parts[2]) < (time.time() if now is None else now):
        return None
    return int(parts[1])


def reader(cookie_value: str | None, now: float | None = None) -> dict[str, Any] | None:
    """The subscriber a cookie belongs to, when it still opens the reports. A
    removed record opens nothing; an unsubscribed one still reads."""
    subscriber_id = read_cookie(cookie_value, now)
    return get(subscriber_id) if subscriber_id is not None else None


def main(argv: list[str] | None = None) -> int:
    """Operator: python -m backend.subscribers stats | remove <email>"""
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["stats"]:
        print(stats())
        return 0
    if args[:1] == ["remove"] and len(args) == 2:
        print("removed" if remove(args[1]) else "no such address")
        return 0
    print(main.__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
