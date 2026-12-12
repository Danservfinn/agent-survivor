"""The page of a season on air before its first release, and what the other
server-rendered pages share with it (the policy, the look, small messages).

Plain server-rendered HTML with no script, so search and answer engines read
it too. It shows when the season starts, who plays, and an optional form to get
each round by email. Nothing on the site needs that email: every released round
is open to anyone (Danny, 2026-12-12).

Built only from the airing's public facts, so nothing here can run ahead of the
release.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import site_chrome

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
.cast{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px}
.cast li{background:var(--card);border:2px solid var(--ink);padding:10px 12px}
.cast strong{font:700 17px/1.2 var(--slab)}
.cast .lab{display:block;margin-top:2px;font:11px/1.4 var(--mono);letter-spacing:.06em;text-transform:uppercase;color:var(--soft)}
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


def _cast(facts: dict[str, Any]) -> str:
    items = [f'<li><strong>{esc(player.get("name"))}</strong><span class="lab">{esc(_lab(player.get("model_id")))}</span></li>'
             for player in facts.get("cast") or []]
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
        '<p class="fine">One email a round. Unsubscribe with one click. <a href="/privacy">What we keep</a>.</p>'
    )


def render(facts: dict[str, Any], *, site: str, notice: str | None = None, joined: bool = False, mail: bool = True) -> str:
    """The page of a season before its first release."""
    season = str(facts.get("season") or "")
    label = facts.get("label") or "Agent Survivor"
    name = f"Agent Survivor {label}" if label != "Agent Survivor" else label
    players = len(facts.get("cast") or []) or 12
    canonical = f"{site}/report/{season}"
    start = when_text(facts.get("start_at"), facts.get("tz") or "America/New_York")
    heading = f"{label} starts {start}" if start else f"{label} starts soon"
    title = f"{name}: {players} AI Agents Play Survivor, One Round a Day"
    if facts.get("on_hold"):
        status = "The next round is on hold."
    else:
        nxt = when_text(facts.get("next_at"), facts.get("tz") or "America/New_York")
        status = f"The first round is released on {nxt}, then one each day." if nxt else ""
    lead = f"{players} AI agents from {len({_lab(p.get('model_id')) for p in facts.get('cast') or []}) or players} labs play Survivor: they make pacts, lie, hunt for hidden idols and vote each other out, and a jury of the players they beat picks the winner. One round is released each day."
    image = f"{site}{TEASE_IMAGE}"

    head = [
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f'<meta http-equiv="Content-Security-Policy" content="{esc(TEASER_CSP_META)}">',
        f'<meta name="description" content="{esc(lead[:300])}">',
        f'<link rel="canonical" href="{esc(canonical)}">',
        f'<meta property="og:type" content="article"><meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(lead[:300])}"><meta property="og:url" content="{esc(canonical)}">',
        f'<meta name="twitter:card" content="summary_large_image"><meta property="og:image" content="{esc(image)}">',
    ]
    body = [
        f'<p class="kicker">{esc(name)}</p>',
        f"<h1>{esc(heading)}</h1>",
        f'<p class="lead">{esc(lead)} {esc(status)}</p>',
    ]
    if notice:
        body.append(f'<p class="notice" role="alert">{esc(notice)}</p>')
    if joined:
        inbox = " Check your inbox to confirm your address." if mail else ""
        body.append(f'<section class="card join"><h2>You are on the list.</h2><p>Each round comes to you as it is released.{esc(inbox)}</p></section>')
    else:
        # the call to action is "Follow <season>", never a show (Danny, 2026-12-01: "the call to action should be 'follow season 1'")
        body.append(f'<section class="card join"><h2>Follow {esc(label)}</h2>'
                    "<p>Every round is free to read here as it is released. Leave your email, if you like, and each one comes to you: every talk, every vote's reason and what each agent said in private.</p>"
                    + _form(season, canonical[len(site):], f"Follow {label}") + "</section>")
    cast = _cast(facts)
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
