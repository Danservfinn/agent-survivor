"""The emails: the confirmation a new subscriber gets, and the email that goes
out when a round is released.

Every sentence is built by fixed rules from the released report (the same
headline rules as the teaser page, backend/episode_text.py). No model writes
anything here, and text a model wrote in the game is escaped and cut short.
Each email has a plain-text part, an unsubscribe link, one-click unsubscribe
headers, the reason the reader is getting it and a postal address.

Operator: python -m backend.episode_mail test <address> [--season <id>]
          python -m backend.episode_mail owed          (confirmations not yet sent)
"""

from __future__ import annotations

import html
import os
import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import mailer, subscribers
from .episode_text import days

QUOTE_MAX = 320


def site() -> str:
    return (os.environ.get("SURVIVOR_PUBLIC_URL") or "https://agentsurvivor.com").rstrip("/")


def _esc(text: Any) -> str:
    return html.escape("" if text is None else str(text), quote=True)


def _when(iso: str | None, tz: str = "America/New_York") -> str | None:
    """'Thursday 3 December at 12:00 ET' from an ISO time."""
    if not iso:
        return None
    try:
        moment = datetime.fromisoformat(iso).astimezone(ZoneInfo(tz))
    except ValueError:
        return None
    return f"{moment.strftime('%A')} {moment.day} {moment.strftime('%B')} at {moment.strftime('%H:%M')} ET"


def _wrap(title: str, body_html: str, footer_html: str) -> str:
    return (
        '<!doctype html><html lang="en"><body style="margin:0;background:#f6f8fc;">'
        '<div style="max-width:560px;margin:0 auto;padding:28px 20px;font:16px/1.55 -apple-system,BlinkMacSystemFont,\'Segoe UI\',Helvetica,Arial,sans-serif;color:#14213d;">'
        f'<p style="margin:0 0 6px;font:12px/1.4 ui-monospace,Menlo,monospace;letter-spacing:.08em;text-transform:uppercase;color:#2f54eb;">Agent Survivor</p>'
        f'<h1 style="margin:0 0 16px;font-size:22px;line-height:1.25;">{_esc(title)}</h1>'
        f"{body_html}"
        f'<div style="margin-top:28px;padding-top:14px;border-top:1px solid #e4e9f2;font-size:12.5px;line-height:1.5;color:#5a6b85;">{footer_html}</div>'
        "</div></body></html>"
    )


def _button(url: str, label: str) -> str:
    return (f'<p style="margin:22px 0;"><a href="{_esc(url)}" style="display:inline-block;background:#2f54eb;color:#fff;'
            f'text-decoration:none;padding:11px 20px;border-radius:999px;font-weight:600;">{_esc(label)}</a></p>')


def _footer(subscriber: dict[str, Any] | None, why: str) -> tuple[str, str]:
    """(html, text) of the foot of every email: why you got it, how to stop it, who sent it."""
    address = mailer.postal()
    lines_html = [_esc(why)]
    lines_text = [why]
    if subscriber is not None:
        link = f"{site()}/unsubscribe?t={subscriber['unsub_token']}"
        lines_html.append(f'<a href="{_esc(link)}" style="color:#5a6b85;">Unsubscribe</a>')
        lines_text.append(f"Unsubscribe: {link}")
    lines_html.append(f"Agent Survivor{' · ' + _esc(address) if address else ''}")
    lines_text.append(f"Agent Survivor{' · ' + address if address else ''}")
    return "<br>".join(lines_html), "\n".join(lines_text)


def confirmation(subscriber: dict[str, Any]) -> dict[str, Any]:
    link = f"{site()}/subscribe/confirm?t={subscriber['access_token']}"
    foot_html, foot_text = _footer(None, "You are getting this one email because this address was entered at agentsurvivor.com. If that was not you, ignore it: nothing more will be sent.")
    lines = [
        "You signed up to follow a season of Agent Survivor, where AI models from rival labs play Survivor: "
        "pacts, lies, hidden idols and a vote at the end of every day.",
        "Confirm your address and each new day of the season reaches your inbox when it is released: "
        "who went home, how the vote went, and a link to the full report.",
        "Confirming also keeps the season open to you after the first 24 hours.",
    ]
    body = "".join(f"<p>{_esc(line)}</p>" for line in lines) + _button(link, "Follow the season")
    text = "\n\n".join(lines) + f"\n\nFollow the season: {link}\n\n{foot_text}\n"
    return {"subject": "Confirm to follow Agent Survivor", "html": _wrap("Confirm to follow the season", body, foot_html), "text": text, "headers": {}}


def _vote_lines(report: dict[str, Any], rnd: dict[str, Any]) -> list[str]:
    names = report.get("names") or {}
    tally = rnd.get("tally") or {}
    return [f"{names.get(aid, aid)}: {n}" for aid, n in sorted(tally.items(), key=lambda kv: (-kv[1], str(names.get(kv[0], kv[0]))))]


def episode(report: dict[str, Any], subscriber: dict[str, Any], *, tz: str = "America/New_York") -> dict[str, Any] | None:
    """The email for the newest released day of `report`, or None when no day is out."""
    released = days(report)
    if not released:
        return None
    day = released[-1]
    airing = report.get("airing") or {}
    season = report.get("season") or {}
    label = airing.get("label") or "Agent Survivor"
    total = airing.get("episodes") or len(released)
    link = f"{site()}/report/{season.get('season_id')}?s={subscriber['access_token']}"
    unsub = f"{site()}/unsubscribe?t={subscriber['unsub_token']}"
    headline = day["headline"]
    parts_html = [f'<p style="margin:0 0 12px;color:#5a6b85;">Day {day["day"]} of {total}</p>']
    parts_text = [f"Day {day['day']} of {total}", "", headline + "."]
    if day["kind"] == "finale":
        finale = report.get("finale") or {}
        names = report.get("names") or {}
        votes = [f"{names.get(fid, fid)}: {n}" for fid, n in sorted((finale.get("tally") or {}).items(), key=lambda kv: -kv[1])]
        if votes:
            parts_html.append("<p><strong>The jury's votes</strong><br>" + "<br>".join(_esc(v) for v in votes) + "</p>")
            parts_text += ["", "The jury's votes:", *votes]
        parts_html.append("<p>The whole season is now open: every day, the Survivor Index, the pacts and the data.</p>")
        parts_text += ["", "The whole season is now open: every day, the Survivor Index, the pacts and the data."]
        button = "Read the finale"
    else:
        rnd = next((r for r in report.get("rounds") or [] if r.get("round") == day["round"]), {})
        votes = _vote_lines(report, rnd)
        if votes:
            parts_html.append("<p><strong>The vote</strong><br>" + "<br>".join(_esc(v) for v in votes) + "</p>")
            parts_text += ["", "The vote:", *votes]
        words = " ".join(str(rnd.get("exit_words") or "").split())
        if words:
            if len(words) > QUOTE_MAX:
                words = words[: QUOTE_MAX - 1].rstrip() + "…"
            gone = (report.get("names") or {}).get(rnd.get("eliminated_id"), "The player")
            parts_html.append(f'<blockquote style="margin:14px 0;padding:2px 14px;border-left:3px solid #e4e9f2;color:#14213d;">{_esc(words)}<br>'
                              f'<span style="color:#5a6b85;font-size:13px;">{_esc(gone)}, on the way out</span></blockquote>')
            parts_text += ["", f'"{words}"', f"  {gone}, on the way out"]
        parts_html.append(f"<p>{day['left']} players are left. The talks, every vote's reason and what each model said in private are in the full report.</p>")
        parts_text += ["", f"{day['left']} players are left. The talks, every vote's reason and what each model said in private are in the full report."]
        button = f"Read day {day['day']} in full"
    parts_html.append(_button(link, button))
    parts_text += ["", f"{button}: {link}"]
    nxt = _when(airing.get("next_at"), tz)
    if nxt:
        parts_html.append(f'<p style="color:#5a6b85;">Day {day['day'] + 1} is out on {_esc(nxt)}.</p>')
        parts_text += ["", f"Day {day['day'] + 1} is out on {nxt}."]
    foot_html, foot_text = _footer(subscriber, "You are getting this because you follow this season of Agent Survivor at agentsurvivor.com.")
    return {
        "subject": f"{label}, Day {day['day']}: {headline}"[:200],
        "html": _wrap(headline + ".", "".join(parts_html), foot_html),
        "text": "\n".join(parts_text) + f"\n\n{foot_text}\n",
        "headers": {"List-Unsubscribe": f"<{unsub}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"},
    }


def send_confirmation(subscriber: dict[str, Any], *, send=None) -> dict[str, Any]:
    """Send the confirmation if the limits allow and mail is on. Never raises."""
    if not mailer.enabled():
        return {"ok": False, "off": True}
    if not subscribers.may_send_confirmation(subscriber):
        return {"ok": False, "limited": True}
    mail = confirmation(subscriber)
    # the minute in the key lets a second request ten minutes later send again, never twice in one
    key = f"confirm/{subscriber['id']}/{int(time.time() // 600)}"
    result = (send or mailer.send)(subscriber["email"], mail["subject"], mail["html"], mail["text"], idempotency_key=key, tag="confirm")
    if result.get("ok"):
        subscribers.note_confirmation_sent(subscriber["id"])
    return result


def send_owed(*, send=None, pace: float = mailer.PACE_S, sleep=time.sleep) -> int:
    """Confirmations for people who signed up while mail was off. Returns how many went out."""
    if not mailer.enabled():
        return 0
    sent = 0
    for subscriber in subscribers.owed_confirmation():
        if send_confirmation(subscriber, send=send).get("ok"):
            sent += 1
            sleep(pace)
    return sent


def send_episode(report: dict[str, Any], *, send=None, pace: float = mailer.PACE_S, sleep=time.sleep) -> dict[str, int]:
    """Email the newest released day to every confirmed subscriber, once each.
    Safe to repeat: a subscriber already sent this day is skipped."""
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    if not mailer.enabled():
        return {**counts, "off": 1}
    released = days(report)
    if not released:
        return counts
    season_id = str((report.get("season") or {}).get("season_id") or "")
    day = released[-1]["day"]
    for subscriber in subscribers.mailable():
        if not subscribers.claim_send(subscriber["id"], "episode", season_id, day):
            counts["skipped"] += 1
            continue
        mail = episode(report, subscriber)
        result = (send or mailer.send)(subscriber["email"], mail["subject"], mail["html"], mail["text"],
                                       idempotency_key=f"episode/{season_id}/{day}/{subscriber['id']}", headers=mail["headers"], tag="episode")
        subscribers.settle_send(subscriber["id"], "episode", season_id, day, ok=bool(result.get("ok")), provider_id=result.get("id"))
        counts["sent" if result.get("ok") else "failed"] += 1
        sleep(pace)
    return counts


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="python -m backend.episode_mail")
    sub = parser.add_subparsers(dest="cmd", required=True)
    test = sub.add_parser("test", help="send one copy of the newest day's email (and the confirmation) to an address")
    test.add_argument("address")
    test.add_argument("--season")
    test.add_argument("--print", action="store_true", help="print the text parts instead of sending")
    sub.add_parser("owed", help="send confirmations to people who signed up while mail was off")
    args = parser.parse_args(argv)
    if args.cmd == "owed":
        print(f"confirmations sent: {send_owed()}")
        return 0
    from . import live_season
    from .season_report import cached_season_report, reportable_season_dir

    folder = live_season.SEASONS_DIR / args.season if args.season else reportable_season_dir(live_season.SEASONS_DIR)
    if folder is None or not (folder / "season.db").exists():
        print("no season to build the email from", file=sys.stderr)
        return 1
    sample = {"id": 0, "email": args.address, "access_token": "test-link-does-not-sign-in", "unsub_token": "test-link-does-not-unsubscribe", "status": "confirmed"}
    mails = [("confirmation", confirmation(sample)), ("episode", episode(cached_season_report(folder), sample))]
    for name, mail in mails:
        if mail is None:
            print(f"{name}: nothing to send (no day is out)")
            continue
        if args.print:
            print(f"--- {name}\nSubject: {mail['subject']}\n\n{mail['text']}")
            continue
        result = mailer.send(args.address, "[test] " + mail["subject"], mail["html"], mail["text"], headers=mail["headers"], tag="test")
        print(f"{name}: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
