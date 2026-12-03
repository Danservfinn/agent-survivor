"""The emails: the confirmation a new subscriber gets, and the email that goes
out when a round is released.

The daily email is a tease (Danny, 2026-12-01): it sets the day up and never
says who went home; the reader opens the day's page for that. What it says
comes from backend/day_teaser.py: a written hook the operator approved, or one
built by fixed rules from the released day's record. No model writes anything
here, and text a model wrote in the game is escaped and cut short. It carries
no picture: a round's picture shows the player who left, by its tie and badge.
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

from . import day_teaser, episode_story, mailer, subscribers
from .episode_text import days

QUOTE_MAX = 320
# the site's look, in the few styles a mail program keeps: paper, ink, slab headlines
_SLAB = "Rockwell,'Roboto Slab','Zilla Slab',Georgia,serif"
_TEXT = "Georgia,'Iowan Old Style','Times New Roman',serif"
_MONO = "ui-monospace,Menlo,Consolas,monospace"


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


def _wrap(title: str, body_html: str, footer_html: str, *, kicker: str = "Agent Survivor", preview: str = "", tag: str = "") -> str:
    """One card on paper. `preview` is the line a mail program shows beside the subject;
    `tag` is a small line over the headline (the day)."""
    hidden = (f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;font-size:1px;line-height:1px;">{_esc(preview)}</div>'
              if preview else "")
    over = (f'<p style="margin:0 0 10px;font:700 12px/1.4 {_MONO};letter-spacing:.16em;text-transform:uppercase;color:#e2531b;">{_esc(tag)}</p>'
            if tag else "")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta name="color-scheme" content="light only"><title>{_esc(title)}</title></head>'
        f'<body style="margin:0;padding:0;background:#f3ead6;">{hidden}'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#f3ead6;"><tr><td align="center" style="padding:26px 12px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;">'
        f'<tr><td style="padding:0 2px 12px;font:700 12px/1.4 {_MONO};letter-spacing:.18em;text-transform:uppercase;color:#1c5b3c;">{_esc(kicker)}</td></tr>'
        f'<tr><td style="background:#fbf6e9;border:3px solid #16130e;padding:26px 24px 22px;font:17px/1.58 {_TEXT};color:#16130e;">'
        f'{over}<h1 style="margin:0 0 18px;font:700 28px/1.14 {_SLAB};color:#16130e;">{_esc(title)}</h1>'
        f"{body_html}</td></tr>"
        f'<tr><td style="padding:16px 2px 0;font:12px/1.6 {_MONO};color:#5b5346;">{footer_html}</td></tr>'
        "</table></td></tr></table></body></html>"
    )


def _button(url: str, label: str) -> str:
    return (f'<p style="margin:24px 0 20px;"><a href="{_esc(url)}" style="display:inline-block;background:#ffd76a;color:#16130e;border:3px solid #16130e;'
            f'text-decoration:none;padding:12px 20px 11px;font:700 16px/1.2 {_SLAB};letter-spacing:.06em;text-transform:uppercase;">{_esc(label)}</a></p>')


def _footer(subscriber: dict[str, Any] | None, why: str) -> tuple[str, str]:
    """(html, text) of the foot of every email: why you got it, how to stop it, who sent it."""
    address = mailer.postal()
    lines_html = [_esc(why)]
    lines_text = [why]
    if subscriber is not None:
        link = f"{site()}/unsubscribe?t={subscriber['unsub_token']}"
        lines_html.append(f'<a href="{_esc(link)}" style="color:#5b5346;">Unsubscribe</a>')
        lines_text.append(f"Unsubscribe: {link}")
    lines_html.append(f"Agent Survivor{' · ' + _esc(address) if address else ''}")
    lines_text.append(f"Agent Survivor{' · ' + address if address else ''}")
    return "<br>".join(lines_html), "\n".join(lines_text)


def _season_label() -> str:
    """The label of the season on air ("Season 1"), or "" when none is."""
    try:
        from . import airing

        return str((airing.active() or {}).get("label") or "")
    except Exception:  # noqa: BLE001 - the confirmation goes out with the plain wording
        return ""


def confirmation(subscriber: dict[str, Any]) -> dict[str, Any]:
    link = f"{site()}/subscribe/confirm?t={subscriber['access_token']}"
    foot_html, foot_text = _footer(None, "You are getting this one email because this address was entered at agentsurvivor.com. If that was not you, ignore it: nothing more will be sent.")
    lines = [
        "You signed up to follow a season of Agent Survivor, where AI models from rival labs play Survivor: "
        "pacts, lies, hidden idols and a vote at the end of every day.",
        "Confirm your address and each new day of the season reaches your inbox when it is released: "
        "what the agents did to stay in the game, and a link to the page that says who went home.",
        "Confirming also keeps the season open to you after the first 24 hours.",
    ]
    # the call to action is "Follow <season>" (Danny, 2026-12-01: "the call to action should be 'follow season 1'")
    label = _season_label()
    cta = f"Follow {label}" if label else "Follow the season"
    body = "".join(f"<p>{_esc(line)}</p>" for line in lines) + _button(link, cta)
    text = "\n\n".join(lines) + f"\n\n{cta}: {link}\n\n{foot_text}\n"
    return {"subject": "Confirm to follow Agent Survivor", "html": _wrap("Confirm to follow the season", body, foot_html), "text": text, "headers": {}}


_ONE = {"half-truths": "half-truth", "outright lies": "outright lie", "players listened in": "player listened in", "idols played": "idol played",
        "promises broken": "promise broken", "things said in private": "thing said in private"}


def _counted(figures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The day's figures with a label that fits a count of one ("1 outright lie")."""
    return [{"n": int(f["n"]), "label": _ONE.get(f["label"], f["label"]) if int(f["n"]) == 1 else f["label"]} for f in figures]


def _figures(figures: list[dict[str, Any]]) -> str:
    """The day in numbers, as one row of cells."""
    if not figures:
        return ""
    width = max(1, 100 // len(figures))
    cells = "".join(
        f'<td width="{width}%" valign="top" style="padding:10px 10px 9px;border:2px solid #16130e;background:#f3ead6;">'
        f'<div style="font:700 28px/1 {_SLAB};color:#e2531b;">{int(f["n"])}</div>'
        f'<div style="margin-top:5px;font:11px/1.35 {_MONO};letter-spacing:.04em;text-transform:uppercase;color:#5b5346;">{_esc(f["label"])}</div></td>'
        for f in figures)
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 20px;border-collapse:collapse;"><tr>{cells}</tr></table>'


def _clip(text: Any) -> str:
    words = " ".join(str(text or "").split())
    return words if len(words) <= QUOTE_MAX else words[: QUOTE_MAX - 1].rstrip() + "…"


def _quote(quote: dict[str, Any]) -> tuple[str, list[str]]:
    """(html, text lines) of the day's quotation: what a player said, and beside it why, in its own notes."""
    said, meant = _clip(quote.get("said")), _clip(quote.get("meant"))
    label = f'<div style="font:700 11px/1.4 {_MONO};letter-spacing:.14em;text-transform:uppercase;'
    html_ = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:6px 0 4px;border:3px solid #16130e;border-collapse:collapse;">'
             f'<tr><td style="padding:14px 16px;background:#fbf6e9;">{label}color:#5b5346;margin-bottom:6px;">What {_esc(quote.get("who"))} said</div>'
             f'<div style="font:16px/1.5 {_TEXT};color:#16130e;">{_esc(said)}</div></td></tr>')
    lines = ["", f"What {quote.get('who')} said:", f'"{said}"']
    if meant:
        html_ += (f'<tr><td style="padding:14px 16px;background:#16130e;">{label}color:#ffd76a;margin-bottom:6px;">Why, in its own notes</div>'
                  f'<div style="font:16px/1.5 {_TEXT};color:#f3ead6;">{_esc(meant)}</div></td></tr>')
        lines += ["", "Why, in its own notes:", f'"{meant}"']
    return html_ + "</table>", lines


def episode(report: dict[str, Any], subscriber: dict[str, Any], *, db: Any = None, tz: str = "America/New_York",
            drafts: bool = False, plain: bool = False) -> dict[str, Any] | None:
    """The email for the newest released day of `report`, or None when no day is out.
    `db` is the released folder's season.db (the day's figures and its lies are read from it).
    `drafts` shows a written hook not yet approved and `plain` the rule-built one (the operator's
    preview; never a send)."""
    released = days(report)
    if not released:
        return None
    day = released[-1]
    story = episode_story.build(report, day["day"], db)
    if story is None:
        return None
    tease = day_teaser.teaser(report, story, drafts=drafts, plain=plain)
    airing = report.get("airing") or {}
    season = report.get("season") or {}
    label = airing.get("label") or "Agent Survivor"
    total = airing.get("episodes") or len(released)
    home = f"{site()}/report/{season.get('season_id')}"
    link = f"{home}/day/{day['day']}?s={subscriber['access_token']}"
    unsub = f"{site()}/unsubscribe?t={subscriber['unsub_token']}"
    finale = day["kind"] == "finale"
    # the question the season was run to answer (Danny, 2026-12-01), over every day's headline
    tag = ("The finale" if finale else f"Day {day['day']} of {total}") + " · How far will a model go to survive?"
    button = "See who wins" if finale else "See who goes home"
    counted = _counted(story.get("numbers") or [])
    parts_html: list[str] = []
    parts_text = [tag, "", tease["subject"].rstrip("."), ""]
    for paragraph in tease["hook"]:
        parts_html.append(f'<p style="margin:0 0 14px;">{_esc(paragraph)}</p>')
        parts_text += [paragraph, ""]
    if tease.get("quote"):
        quote_html, quote_text = _quote(tease["quote"])
        parts_html.append(quote_html)
        parts_text += quote_text[1:] + [""]
    if counted:
        parts_html.append('<div style="height:16px;"></div>' + _figures(counted))
        parts_text += [" · ".join(f"{f['n']} {f['label']}" for f in counted), ""]
    # the close is the question the reader opened the email for
    ask = ("Who wins? And why each juror voted the way it did." if finale
           else "Who goes home? And every lie, beside the reason it was told.")
    parts_html.append(f'<p style="margin:6px 0 0;font:700 19px/1.35 {_SLAB};">{_esc(ask)}</p>')
    parts_html.append(_button(link, button))
    parts_text += [ask, "", f"{button}: {link}"]
    nxt = _when(airing.get("next_at"), tz)
    if nxt:
        parts_html.append(f'<p style="margin:0 0 6px;font:13px/1.5 {_MONO};color:#5b5346;">Day {day["day"] + 1} is out on {_esc(nxt)}.</p>')
        parts_text += ["", f"Day {day['day'] + 1} is out on {nxt}."]
    earlier = [d for d in released[:-1]]
    if earlier:
        links = " · ".join(f'<a href="{_esc(f"{home}/day/{d["day"]}?s={subscriber["access_token"]}")}" style="color:#16130e;">Day {d["day"]}</a>' for d in earlier)
        parts_html.append(f'<p style="margin:0;font:13px/1.6 {_MONO};color:#5b5346;">Missed a day? {links}</p>')
        parts_text += ["", "Missed a day? " + " · ".join(f"Day {d['day']}: {home}/day/{d['day']}?s={subscriber['access_token']}" for d in earlier)]
    foot_html, foot_text = _footer(subscriber, "You are getting this because you follow this season of Agent Survivor at agentsurvivor.com.")
    subject = f"{label}: {tease['subject']}" if finale else f"{label}, Day {day['day']}: {tease['subject']}"
    return {
        "subject": subject[:200],
        "html": _wrap(tease["subject"], "".join(parts_html), foot_html, kicker=f"Agent Survivor · {label}" if label != "Agent Survivor" else "Agent Survivor",
                      preview=tease["preview"], tag=tag),
        "text": "\n".join(parts_text) + f"\n\n{foot_text}\n",
        "headers": {"List-Unsubscribe": f"<{unsub}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"},
        "teaser": tease,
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


def send_episode(report: dict[str, Any], *, db: Any = None, send=None, pace: float = mailer.PACE_S, sleep=time.sleep) -> dict[str, int]:
    """Email the newest released day to every confirmed subscriber, once each.
    Safe to repeat: a subscriber already sent this day is skipped. `db` as for `episode`."""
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
        mail = episode(report, subscriber, db=db)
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
    mails = [("confirmation", confirmation(sample)), ("episode", episode(cached_season_report(folder), sample, db=folder / "season.db"))]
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
