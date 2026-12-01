"""The airing clock: a thread in the API process that releases each round when
its time comes and then sends the email for it.

Same shape as the entry dispatcher (backend/entry_queue.py): one daemon
thread, a short sleep between passes, and no pass can stop the loop. It acts
only where SURVIVOR_AIRING=1 (production's run_live.sh sets it) and only for
the checkout that owns the airing (backend/airing.tick), so a dev server or
a test run never releases a round or sends mail.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

TICK_S = 15.0
_thread: threading.Thread | None = None


def _alert(text: str) -> None:
    try:
        from . import season_run

        season_run.alert(text)
    except Exception:  # noqa: BLE001 - an alert that cannot be sent is printed
        print(f"airing: {text}")


def mail_pass() -> dict | None:
    """Send what is owed: confirmations for sign-ups made while mail was off, and the
    newest released day's email to confirmed subscribers who have not had it."""
    from . import airing, episode_mail, live_season, mailer
    from .season_report import cached_season_report

    if not mailer.enabled():
        return None
    episode_mail.send_owed()
    rec = airing.active() or next((r for r in reversed(airing.records()) if r.get("status") == "complete"), None)
    if not rec or not rec.get("released") or rec.get("mailed") == rec.get("released"):
        return None
    folder = Path(live_season.SEASONS_DIR) / rec["season"]
    if not (folder / "season.db").exists():
        return None
    counts = episode_mail.send_episode(cached_season_report(folder), db=folder / "season.db")
    if not counts.get("failed"):
        airing.note_mailed(rec["season"], int(rec["released"]))
    else:
        _alert(f"day {rec['released']} email: {counts['failed']} not sent, will try again")
    return counts


def one_pass() -> None:
    from . import airing

    try:
        done = airing.tick()
        if done:
            print(f"airing: released day {done['episode']} of {done['season']}")
    except Exception as exc:  # noqa: BLE001 - reported; the next pass tries again
        _alert(f"release failed: {type(exc).__name__}: {exc}")
    try:
        mail_pass()
    except Exception as exc:  # noqa: BLE001
        _alert(f"email pass failed: {type(exc).__name__}: {exc}")


def run_forever() -> None:
    while True:
        try:
            one_pass()
        except Exception as exc:  # noqa: BLE001 - nothing may stop the clock
            print(f"airing clock: {type(exc).__name__}: {exc}")
        time.sleep(TICK_S)


def start_clock() -> None:
    global _thread
    if os.environ.get("SURVIVOR_AIRING") != "1" or "unittest" in sys.modules:
        return
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=run_forever, name="airing-clock", daemon=True)
        _thread.start()
