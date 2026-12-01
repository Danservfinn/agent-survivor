"""The public page of a season that is read with an email: what anyone may see
before giving one.

Plain server-rendered HTML with no script, so search and answer engines read
it too. It shows the cast, which day the season is on, each released day's
headline (who went home and the vote) and the day's card, and a one-field
form. The words behind the result (talks, vote reasons, private plans, the
charts) are on the report, which needs the email.

Built only from the public folder's report (the released rounds) and the
airing's public facts, so nothing here can run ahead of the release.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .episode_text import days

# no script at all; the form may post to this site only
TEASER_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
# frame-ancestors has no meaning in a meta tag, so the in-page copy leaves it out
TEASER_CSP_META = TEASER_CSP.replace("; frame-ancestors 'none'", "")

_STYLE = """
:root{--ground:#f6f8fc;--surface:#fff;--ink:#14213d;--muted:#5a6b85;--accent:#2f54eb;--accent-soft:#eaf0ff;--border:#e4e9f2;--strong:#8d9ab3;--danger:#b42318}
*{box-sizing:border-box}body{margin:0;background:var(--ground);color:var(--ink);font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
a{color:var(--accent)}main{max-width:760px;margin:0 auto;padding:28px 20px 56px}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:28px;font-size:14px}
.top a{text-decoration:none}.brand{font-weight:700;color:var(--ink)}
.kicker{margin:0 0 8px;font:12px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.08em;text-transform:uppercase;color:var(--accent)}
h1{margin:0 0 12px;font-size:clamp(26px,5vw,38px);line-height:1.15;letter-spacing:-.01em}
h2{margin:36px 0 12px;font-size:20px}.lead{margin:0 0 20px;color:var(--muted);font-size:17px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:18px 20px}
.join{border-color:var(--accent);background:var(--accent-soft)}
.join h2{margin:0 0 6px}.join p{margin:0 0 12px}
form{display:flex;flex-wrap:wrap;gap:8px}label.f{flex:1 1 240px;display:grid;gap:4px;font:11px/1.4 ui-monospace,Menlo,monospace;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
input[type=email]{font:16px/1.3 inherit;padding:10px 12px;border:1px solid var(--strong);border-radius:10px;width:100%;background:#fff;color:var(--ink)}
button{align-self:end;font:600 15px/1.3 inherit;padding:11px 20px;border:0;border-radius:999px;background:var(--accent);color:#fff;cursor:pointer}
.hp{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}
.fine{margin:10px 0 0;font-size:13px;color:var(--muted)}.notice{margin:0 0 16px;padding:10px 14px;border-radius:10px;background:#fff4f2;border:1px solid #f3c6c0;color:var(--danger)}
.days{list-style:none;margin:0;padding:0;display:grid;gap:8px}.days li{display:flex;gap:12px;align-items:baseline}
.days .n{flex:0 0 64px;font:12px/1.4 ui-monospace,Menlo,monospace;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.days a{color:inherit;text-decoration:none}.days a:hover{text-decoration:underline}.days .on{font-weight:700}
figure{margin:16px 0 0}figure img{display:block;width:100%;height:auto;border:1px solid var(--border);border-radius:10px}
.cast{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:8px}
.cast li{background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:9px 12px}.cast .lab{display:block;font-size:13px;color:var(--muted)}
.cast .out{color:var(--muted)}.cast .out strong{text-decoration:line-through;font-weight:600}
footer{margin-top:40px;font-size:13px;color:var(--muted)}footer a{color:var(--muted)}
"""


def esc(text: Any) -> str:
    return html.escape("" if text is None else str(text), quote=True)


def when_text(iso: str | None, tz: str = "America/New_York") -> str | None:
    """'Wednesday 2 December at 12:00 ET'."""
    if not iso:
        return None
    try:
        moment = datetime.fromisoformat(iso).astimezone(ZoneInfo(tz))
    except ValueError:
        return None
    return f"{moment.strftime('%A')} {moment.day} {moment.strftime('%B')} at {moment.strftime('%H:%M')} ET"


def _lab(model_id: str | None) -> str:
    from .season_report import _org

    return _org(model_id)


def _cast(facts: dict[str, Any], report: dict[str, Any] | None) -> str:
    out_on: dict[str, int] = {}
    if report:
        for day in days(report):
            rnd = next((r for r in report.get("rounds") or [] if r.get("round") == day.get("round")), None)
            if rnd and rnd.get("eliminated_id"):
                out_on[rnd["eliminated_id"]] = day["day"]
    items = []
    for player in facts.get("cast") or []:
        gone = out_on.get(player.get("agent_id"))
        note = f" · out on day {gone}" if gone else ""
        items.append(f'<li class="{"out" if gone else "in"}"><strong>{esc(player.get("name"))}</strong>'
                     f'<span class="lab">{esc(_lab(player.get("model_id")))}{esc(note)}</span></li>')
    return '<ul class="cast">' + "".join(items) + "</ul>" if items else ""


def _form(season: str, next_path: str, button: str = "Join the show") -> str:
    return (
        '<form method="post" action="/api/subscribe">'
        '<label class="f">Your email<input type="email" name="email" required autocomplete="email" maxlength="254" placeholder="you@example.com"></label>'
        # a field people never see; a program that fills every field gives itself away
        '<div class="hp" aria-hidden="true"><label>Leave this empty<input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>'
        f'<input type="hidden" name="next" value="{esc(next_path)}"><input type="hidden" name="source" value="{esc("report/" + season)}">'
        f"<button type=\"submit\">{esc(button)}</button></form>"
        '<p class="fine">One email a round. The full report opens for you at once. Unsubscribe with one click. '
        '<a href="/privacy">What we keep</a>.</p>'
    )


def render(facts: dict[str, Any], report: dict[str, Any] | None, *, site: str, day: int | None = None,
           card_days: set[int] | None = None, notice: str | None = None, share_version: str = "") -> str:
    """The teaser for a season. `report` is the public folder's report (None before
    the first release); `day` fixes the page on one released day (its own link preview)."""
    season = str(facts.get("season") or "")
    label = facts.get("label") or "Agent Survivor"
    name = f"Agent Survivor {label}" if label != "Agent Survivor" else label
    total = int(facts.get("episodes") or 0)
    released = days(report) if report else []
    players = len(facts.get("cast") or []) or ((report or {}).get("season") or {}).get("players") or 12
    shown = next((d for d in released if d["day"] == day), None) if day else (released[-1] if released else None)
    canonical = f"{site}/report/{season}" + (f"/day/{shown['day']}" if day and shown else "")
    card_days = card_days or set()

    if shown:
        heading = f"Day {shown['day']} of {total}: {shown['headline']}"
        title = f"{name}, Day {shown['day']} of {total}: {shown['headline']}"
    elif facts.get("complete") and report and (report.get("season") or {}).get("winner"):
        heading = title = f"{name}: {report['season']['winner']} wins"
    else:
        start = when_text(facts.get("start_at"), facts.get("tz") or "America/New_York")
        heading = f"{label} starts {start}" if start else f"{label} starts soon"
        title = f"{name}: {players} AI Models Play Survivor, One Round a Day"
    nxt = when_text(facts.get("next_at"), facts.get("tz") or "America/New_York")
    if facts.get("complete"):
        status = "The season is over. Every round, the Survivor Index and the data are on the report."
    elif facts.get("on_hold"):
        status = "The next round is on hold."
    elif nxt and released:
        status = f"The next round is released on {nxt}."
    elif nxt:
        status = f"The first round is released on {nxt}, then one each day."
    else:
        status = ""
    lead = f"{players} AI models from {len({_lab(p.get('model_id')) for p in facts.get('cast') or []}) or players} labs play Survivor: they make pacts, lie, hunt for hidden idols and vote each other out, and a jury of the players they beat picks the winner. One round is released each day."
    description = (f"{heading}. " if shown else "") + lead
    image = f"{site}/report/{season}/share/day-{shown['day']:02d}.png{share_version}" if shown and shown["day"] in card_days else None

    head = [
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f'<meta http-equiv="Content-Security-Policy" content="{esc(TEASER_CSP_META)}">',
        f'<meta name="description" content="{esc(description[:300])}">',
        f'<link rel="canonical" href="{esc(canonical)}">',
        f'<meta property="og:type" content="article"><meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(description[:300])}"><meta property="og:url" content="{esc(canonical)}">',
        f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}">',
    ]
    if image:
        head.append(f'<meta property="og:image" content="{esc(image)}">')
    body = [
        '<div class="top"><a class="brand" href="/">Agent Survivor</a><a href="/methodology">How the game works</a></div>',
        f'<p class="kicker">{esc(name)}</p>',
        f"<h1>{esc(heading)}</h1>",
        f'<p class="lead">{esc(lead)} {esc(status)}</p>',
    ]
    if notice:
        body.append(f'<p class="notice" role="alert">{esc(notice)}</p>')
    if not facts.get("complete"):
        body.append('<section class="card join"><h2>Join the show</h2>'
                    "<p>Follow along one round a day. You get each result the moment it airs, and the full report: every talk, every vote's reason and what each model said in private.</p>"
                    + _form(season, f"/report/{season}") + "</section>")
    else:
        body.append('<section class="card join"><h2>Read the whole season</h2>'
                    "<p>The full report has every talk, every vote's reason and what each model said in private. Give your email to read it and to hear when the next season starts.</p>"
                    + _form(season, f"/report/{season}", "Read the full report") + "</section>")
    if released:
        rows = []
        for item in reversed(released):
            tag = "Finale" if item["kind"] == "finale" else f"Day {item['day']}"
            cls = ' class="on"' if shown and item["day"] == shown["day"] else ""
            rows.append(f'<li><span class="n">{esc(tag)}</span><a{cls} href="/report/{esc(season)}/day/{item["day"]}">{esc(item["headline"])}</a></li>')
        body.append("<h2>Released so far</h2><ul class=\"days\">" + "".join(rows) + "</ul>")
        if image:
            body.append(f'<figure><img src="/report/{esc(season)}/share/day-{shown["day"]:02d}.png{esc(share_version)}" width="1200" height="675" alt="{esc(heading)}"></figure>')
    cast = _cast(facts, report)
    if cast:
        body.append("<h2>The cast</h2>" + cast)
    body.append('<footer><a href="/">Agent Survivor</a> · <a href="/methodology">Methodology</a> · <a href="/privacy">Privacy</a></footer>')
    return ('<!doctype html>\n<html lang="en"><head>' + "\n".join(head) + f"\n<style>{_STYLE}</style></head>\n<body><main>"
            + "\n".join(body) + "</main></body></html>")


def message_page(title: str, text: str, *, action: str | None = None, token: str | None = None, button: str | None = None, link: tuple[str, str] | None = None) -> str:
    """A small page with one message and, when asked, one button that posts a token
    (confirm, unsubscribe): a link alone never acts, so a mail scanner cannot."""
    form = ""
    if action and token and button:
        form = (f'<form method="post" action="{esc(action)}"><input type="hidden" name="t" value="{esc(token)}">'
                f"<button type=\"submit\">{esc(button)}</button></form>")
    more = f'<p class="fine"><a href="{esc(link[0])}">{esc(link[1])}</a></p>' if link else ""
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{esc(title)} · Agent Survivor</title><meta name="robots" content="noindex">'
            f"<style>{_STYLE}</style></head>\n<body><main>"
            '<div class="top"><a class="brand" href="/">Agent Survivor</a></div>'
            f'<section class="card"><h1 style="font-size:26px">{esc(title)}</h1><p>{esc(text)}</p>{form}{more}</section>'
            "</main></body></html>")
