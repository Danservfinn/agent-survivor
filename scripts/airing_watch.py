"""Check a season on air just after its daily release, and tell Danny.

Danny, 2026-12-02: yes to "a 12:03 ET check on the Mini that messages you if a day
isn't out or its email failed". launchd runs this at 12:03 and 12:20 ET
(ai.kurult.agent-survivor-airing-watch). It reads only: the airing record, the
subscriber database, the alert log and the public site. It never releases, holds
or sends email; fixing a problem stays with Danny.

    python scripts/airing_watch.py            # report: one message, good or bad
    python scripts/airing_watch.py --quiet    # message only when something is wrong
    python scripts/airing_watch.py --dry-run  # print the message instead of sending it

The message goes to Danny's Telegram through the same command the site uses for its own
alerts (SURVIVOR_ALERT_CMD, ~/bin/agent-survivor-alert; AIRING_WATCH_CMD to change).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import airing, subscribers  # noqa: E402

SITE = os.environ.get("AIRING_WATCH_SITE", "https://agentsurvivor.com")
SEND = os.environ.get("AIRING_WATCH_CMD") or os.environ.get("SURVIVOR_ALERT_CMD") or str(Path.home() / "bin" / "agent-survivor-alert")
QUIET_DAYS_AFTER_END = 1  # report the day after the finale too, then stay silent


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # type: ignore[override]
        return None


def fetch(path: str) -> tuple[int, str]:
    """GET a public page without following redirects; (status, body). Cache-busted."""
    sep = "&" if "?" in path else "?"
    url = f"{SITE}{path}{sep}watch={int(datetime.now().timestamp())}"
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": "agent-survivor-airing-watch"})
    try:
        with opener.open(request, timeout=20) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception as exc:  # noqa: BLE001 - a network failure is a finding
        return 0, f"{type(exc).__name__}: {exc}"


def _meta(html: str, prop: str) -> str:
    found = re.search(rf'<meta property="{re.escape(prop)}" content="([^"]*)"', html)
    return found.group(1) if found else ""


def sends_for(season: str, day: int) -> dict[str, int]:
    with subscribers._db() as conn:  # noqa: SLF001 - a read of the same database the site uses
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM Sends WHERE kind = 'episode' AND season = ? AND episode = ? GROUP BY status",
            (season, day),
        ).fetchall()
    return {row["status"]: row["n"] for row in rows}


def new_alerts(state: Path, log: Path) -> list[str]:
    """Lines added to the site's alert log since the last check."""
    seen = int(state.read_text()) if state.exists() and state.read_text().strip().isdigit() else 0
    lines = log.read_text().splitlines() if log.exists() else []
    if seen > len(lines):  # the log was cut or replaced
        seen = 0
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(str(len(lines)))
    return lines[seen:]


def check(rec: dict, now: datetime, *, alerts: list[str]) -> tuple[list[str], list[str]]:
    """(problems, facts) for a season on air at `now`."""
    season, total = rec["season"], len(rec.get("episodes") or [])
    due, released = airing.due_episode(rec, now), int(rec.get("released") or 0)
    problems: list[str] = []
    facts: list[str] = []
    if rec.get("hold"):
        problems.append("the season is ON HOLD: nothing is released until someone resumes it")
    if rec.get("status") == "airing" and not airing.owns_here(rec):
        problems.append(f"this Mini does NOT own the airing (record host {rec.get('host')}, here {sorted(airing.machine_names())}): the clock will not release")
    if due == 0:
        return problems, ["no day is due yet"]
    if released < due:
        problems.append(f"day {due} is due but only {released} of {total} are released")
    elif released > due:
        problems.append(f"{released} days are released but only {due} are due: a day went out early")
    else:
        facts.append(f"day {due} of {total} is released")
    status, body = fetch(f"/report/{season}/day/{due}")
    if status != 200:
        problems.append(f"the public day {due} page answers {status or body}")
    else:
        title, image = _meta(body, "og:title"), _meta(body, "og:image")
        if f"Day {due} of {total}" not in title:
            problems.append(f"the day {due} page's card title is wrong: {title!r}")
        if not image.endswith("/season-teaser.jpg"):
            problems.append(f"the day {due} page's card picture is not the teaser picture: {image!r}")
        facts.append(f"page live, card: {title}")
    if due < total:
        status, _ = fetch(f"/report/{season}/day/{due + 1}")
        if status != 303:
            problems.append(f"TOMORROW's page (day {due + 1}) answers {status}, not a redirect: check for a spoiler")
    mailed = int(rec.get("mailed") or 0)
    sends = sends_for(season, due)
    stats = subscribers.stats()
    if released >= due and mailed < due:
        problems.append(f"day {due}'s email is not marked sent (sends so far: {sends or 'none'})")
    elif released >= due:
        facts.append(f"email: {sends.get('sent', 0)} sent, {stats.get('confirmed', 0)} confirmed readers, {stats.get('pending', 0)} waiting to confirm")
    if sends.get("failed"):
        problems.append(f"{sends['failed']} day {due} emails failed")
    if alerts:
        problems.append("the site logged: " + " | ".join(a[-200:] for a in alerts[-3:]))
    return problems, facts


def message(rec: dict, problems: list[str], facts: list[str], now: datetime) -> str:
    when = now.astimezone(airing.ZoneInfo(rec.get("tz") or "America/New_York")).strftime("%H:%M")
    head = f"Agent Survivor {rec.get('label') or rec['season']}, check at {when} ET"
    if problems:
        return head + ": PROBLEM\n- " + "\n- ".join(problems) + ("\nAlso: " + "; ".join(facts) if facts else "")
    return head + ": all good\n- " + "\n- ".join(facts)


def for_alert_cmd(text: str) -> str:
    """The alert command puts the text inside a quoted curl config value, where a raw
    line break or quote ends the value and the send fails. Curl reads \\n, \\" and
    \\\\ escapes there, so write them that way; Telegram gets the real line breaks."""
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quiet", action="store_true", help="send only when something is wrong")
    parser.add_argument("--dry-run", action="store_true", help="print the message, send nothing")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    rec = airing.active()
    if rec is None:  # the day after the finale gets one last report, then silence
        done = [r for r in airing.records() if r.get("status") == "complete" and r.get("episodes")]
        rec = next((r for r in reversed(done) if airing.due_at(r, len(r["episodes"])) + timedelta(days=QUIET_DAYS_AFTER_END) >= now), None)
        if rec is None:
            return 0
    state = Path.home() / ".kublai" / "state" / "agent-survivor" / "airing-watch" / f"{rec['season']}.alerts-seen"
    log = Path(rec.get("seasons_dir") or ".") / "alerts.log"
    alerts = [] if args.dry_run else new_alerts(state, log)
    problems, facts = check(rec, now, alerts=alerts)
    if args.quiet and not problems:
        return 0
    text = message(rec, problems, facts, now)
    if args.dry_run:
        print(text)
        return 0
    sent = subprocess.run([SEND], input=for_alert_cmd(text), capture_output=True, text=True, timeout=60)
    if sent.returncode != 0:
        print(f"airing watch: could not send ({sent.returncode}): {sent.stderr[-300:]}\n{text}", file=sys.stderr)
        return 1
    print(json.dumps({"sent": True, "problems": len(problems)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
