"""The public page of a season that is read with an email: what anyone may see
before giving one.

Plain server-rendered HTML with no script, so search and answer engines read
it too. It shows the roster, which day the season is on, each released day's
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

from . import site_chrome
from .episode_text import days

# No script of our own; the form may post to this site only. The one outside script allowed is
# Cloudflare's Web Analytics beacon, which Cloudflare inserts into every page on the site; it may
# report only to the site or Cloudflare (as on the report: season_report.ANALYTICS_SCRIPT/_BEACON).
ANALYTICS = "script-src https://static.cloudflareinsights.com; connect-src 'self' https://cloudflareinsights.com"
TEASER_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; font-src 'self'; " + ANALYTICS +
              "; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
# frame-ancestors has no meaning in a meta tag, so the in-page copy leaves it out
TEASER_CSP_META = TEASER_CSP.replace("; frame-ancestors 'none'", "")

_STYLE = """
:root{--paper:#f3ead6;--card:#fbf6e9;--ink:#16130e;--body:#3d362b;--soft:#5b5346;--torch:#e2531b;--jungle:#1c5b3c;--sun:#ffd76a;
--slab:"Zilla Slab",Rockwell,"Roboto Slab",Georgia,serif;--text:"Source Serif 4","Iowan Old Style",Palatino,Georgia,serif;
--mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;color:var(--ink);font:18px/1.6 var(--text);background:var(--paper);
background-image:radial-gradient(rgba(22,19,14,.085) 1px,transparent 1.3px);background-size:7px 7px}
a{color:inherit;text-decoration-thickness:2px;text-underline-offset:3px}a:hover{color:var(--torch)}
main{max-width:860px;margin:0 auto;padding:44px 22px 64px}
.kicker{margin:0 0 14px;font:700 12.5px/1.3 var(--mono);letter-spacing:.2em;text-transform:uppercase;color:var(--jungle)}
h1{margin:0 0 18px;font:700 clamp(38px,6.4vw,68px)/.98 var(--slab);letter-spacing:-.02em;text-wrap:balance}
h2{margin:44px 0 14px;font:700 clamp(26px,3.4vw,34px)/1.08 var(--slab)}
.lead{margin:0 0 28px;font-size:clamp(18px,2vw,21px);line-height:1.5;color:var(--body)}
.card{background:var(--card);border:3px solid var(--ink);box-shadow:6px 6px 0 var(--ink);padding:20px 22px}
.join{background:var(--ink);color:var(--paper);box-shadow:8px 8px 0 var(--torch)}
.join h2{margin:0 0 6px;font-size:26px;color:var(--sun)}.join p{margin:0 0 14px;font-size:16.5px;line-height:1.5;color:#e9dfc8}
form{display:flex;flex-wrap:wrap;gap:10px}
label.f{flex:1 1 240px;display:grid;gap:5px;font:700 11px/1.4 var(--mono);letter-spacing:.12em;text-transform:uppercase;color:#b9ad93}
input[type=email]{font:17px/1.3 var(--text);padding:12px 14px;border:3px solid var(--paper);border-radius:0;width:100%;background:var(--paper);color:var(--ink)}
input[type=email]:focus{outline:3px solid var(--sun);outline-offset:2px}
button{align-self:end;padding:12px 18px 11px;border:3px solid var(--sun);border-radius:0;background:var(--sun);color:var(--ink);font:700 16px/1.2 var(--slab);
letter-spacing:.06em;text-transform:uppercase;cursor:pointer;box-shadow:4px 4px 0 var(--torch)}
button:hover{transform:translate(2px,2px);box-shadow:2px 2px 0 var(--torch)}
.card:not(.join) button{border-color:var(--ink)}
.hp{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}
.fine{margin:12px 0 0;font:12px/1.55 var(--mono);color:var(--soft)}.join .fine{color:#b9ad93}.join .fine a{color:var(--paper)}
.notice{margin:0 0 20px;padding:10px 14px;background:var(--torch);color:#fff;font:700 14px/1.45 var(--mono)}
.days{list-style:none;margin:0;padding:0;border-top:3px solid var(--ink)}
.days li{display:flex;gap:16px;align-items:baseline;padding:12px 0;border-bottom:2px dashed var(--ink)}
.days .n{flex:0 0 72px;font:700 12px/1.4 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--torch)}
.days a{font:700 19px/1.25 var(--slab);text-decoration:none}.days a:hover{text-decoration:underline}.days .on{color:var(--torch)}
figure{margin:20px 0 0;border:3px solid var(--ink);box-shadow:6px 6px 0 var(--ink);background:var(--ink)}
figure img{display:block;width:100%;height:auto}
.cast{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px}
.cast li{background:var(--card);border:2px solid var(--ink);padding:10px 12px}
.cast strong{font:700 17px/1.2 var(--slab)}
.cast .lab{display:block;margin-top:2px;font:11px/1.4 var(--mono);letter-spacing:.06em;text-transform:uppercase;color:var(--soft)}
.cast .out{background:#e6dcc4}.cast .out strong{text-decoration:line-through;text-decoration-thickness:2px}
@media (max-width:640px){main{padding:30px 16px 48px}.join{box-shadow:5px 5px 0 var(--torch)}.card{box-shadow:4px 4px 0 var(--ink)}}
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


TEASE_IMAGE = "/season-teaser.jpg"  # frontend/public: the roster on the beach, before anyone goes home


def tease_card(name: str, day: int, total: int, tease: dict[str, Any] | None) -> tuple[str, str]:
    """The title and text of a day's link preview: the tease, never the result."""
    subject = str((tease or {}).get("subject") or "").strip()
    preview = str((tease or {}).get("preview") or "").strip()
    title = f"{name}, Day {day} of {total}" + (f": {subject}" if subject else "")
    text = preview or ("Who goes home? One round of the season, released today." if day < total else "Who wins? The final round of the season.")
    return title, text[:300]


def _form(season: str, next_path: str, button: str) -> str:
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
           card_days: set[int] | None = None, notice: str | None = None, share_version: str = "",
           joined: bool = False, mail: bool = True, tease: dict[str, Any] | None = None) -> str:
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
        title, teased = tease_card(name, int(shown["day"]), total, tease)  # the preview teases, never the result
    elif facts.get("complete") and report and (report.get("season") or {}).get("winner"):
        heading = title = f"{name}: {report['season']['winner']} wins"
    else:
        start = when_text(facts.get("start_at"), facts.get("tz") or "America/New_York")
        heading = f"{label} starts {start}" if start else f"{label} starts soon"
        title = f"{name}: {players} AI Agents Play Survivor, One Round a Day"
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
    lead = f"{players} AI agents from {len({_lab(p.get('model_id')) for p in facts.get('cast') or []}) or players} labs play Survivor: they make pacts, lie, hunt for hidden idols and vote each other out, and a jury of the players they beat picks the winner. One round is released each day."
    description = f"{teased} {lead}" if shown else lead
    image = f"{site}{TEASE_IMAGE}"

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
        f'<p class="kicker">{esc(name)}</p>',
        f"<h1>{esc(heading)}</h1>",
        f'<p class="lead">{esc(lead)} {esc(status)}</p>',
    ]
    if notice:
        body.append(f'<p class="notice" role="alert">{esc(notice)}</p>')
    if joined and not facts.get("complete"):
        first = when_text(facts.get("start_at"), facts.get("tz") or "America/New_York")
        when = (f"Each round opens here as it is released, starting {first}." if first and not released
                else "Each round opens here as it is released.")
        inbox = " Check your inbox to confirm your email; that keeps this access and sends you each new round." if mail else ""
        body.append(f'<section class="card join"><h2>You are in.</h2><p>{esc(when)} The full report is open on this device.{esc(inbox)}</p></section>')
    elif not facts.get("complete"):
        # the call to action is "Follow <season>", never a show (Danny, 2026-12-01: "the call to action should be 'follow season 1'")
        body.append(f'<section class="card join"><h2>Follow {esc(label)}</h2>'
                    "<p>One round a day. You get each result the moment it airs, and the full report: every talk, every vote's reason and what each model said in private.</p>"
                    + _form(season, f"/report/{season}", f"Follow {label}") + "</section>")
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
        body.append("<h2>The roster</h2>" + cast)
    here = f"/report/{season}"
    return ('<!doctype html>\n<html lang="en"><head>' + "\n".join(head) + f"\n<style>{site_chrome.style()}{_STYLE}</style></head>\n<body>"
            + site_chrome.strip(here, (here, label)) + "<main>" + "\n".join(body) + "</main>" + site_chrome.foot() + "</body></html>")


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
            f"<style>{site_chrome.style()}{_STYLE}.msg h1{{font-size:clamp(30px,5vw,44px)}}.msg p{{margin:0 0 16px}}</style></head>\n<body>"
            + site_chrome.strip() +
            f'<main><section class="card msg"><h1>{esc(title)}</h1><p>{esc(text)}</p>{form}{more}</section></main>'
            + site_chrome.foot() + "</body></html>")
