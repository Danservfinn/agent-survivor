"""Results: the season on air, day by day.

One page that tells the season in order: each released day with its lead
picture, its headline (who went home and the vote) and its opening line, linked
to the day's own page (backend/season_episode.py), then the days still to come
with their release times. Server-rendered with no script, in the site's look.

Built only from /api/airing's state (backend/api.py _airing_state), which reads
the public folder, so nothing here runs ahead of the release.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import site_chrome
from .season_teaser import TEASER_CSP_META, esc, when_text

_STYLE = """
:root{--paper:#f3ead6;--card:#fbf6e9;--ink:#16130e;--body:#3d362b;--soft:#5b5346;--torch:#e2531b;--jungle:#1c5b3c;--sun:#ffd76a;
--slab:"Zilla Slab",Rockwell,"Roboto Slab",Georgia,serif;--text:"Source Serif 4","Iowan Old Style",Palatino,Georgia,serif;
--mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;color:var(--ink);font:18px/1.6 var(--text);background:var(--paper);
background-image:radial-gradient(rgba(22,19,14,.085) 1px,transparent 1.3px);background-size:7px 7px}
a{color:inherit;text-decoration-thickness:2px;text-underline-offset:3px}a:hover{color:var(--torch)}
.wrap{max-width:1100px;margin:0 auto;padding:0 22px}
.mast{padding:52px 0 40px;border-bottom:3px solid var(--ink)}
.kicker{margin:0 0 14px;font:700 12.5px/1.3 var(--mono);letter-spacing:.2em;text-transform:uppercase;color:var(--jungle)}
h1{margin:0 0 18px;font:700 clamp(42px,7vw,84px)/.95 var(--slab);letter-spacing:-.02em;text-wrap:balance}
.lead{margin:0;max-width:40em;font-size:clamp(18px,2vw,21px);line-height:1.5;color:var(--body)}
.acts{display:flex;flex-wrap:wrap;gap:12px 16px;margin:26px 0 0}
.btn{display:inline-block;padding:11px 16px 10px;border:3px solid var(--ink);background:var(--card);color:var(--ink);font:700 15px/1.2 var(--slab);
letter-spacing:.06em;text-transform:uppercase;text-decoration:none;box-shadow:4px 4px 0 var(--ink)}
.btn.sun{background:var(--sun);box-shadow:4px 4px 0 var(--torch)}
.btn:hover{color:var(--ink);transform:translate(2px,2px);box-shadow:2px 2px 0 var(--ink)}.btn.sun:hover{box-shadow:2px 2px 0 var(--torch)}
.days{list-style:none;margin:0;padding:44px 0 8px;display:grid;gap:30px}
.day{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.15fr);background:var(--card);border:3px solid var(--ink);box-shadow:6px 6px 0 var(--ink);scroll-margin-top:16px}
.day:nth-child(odd){transform:rotate(-.25deg)}.day:nth-child(even){transform:rotate(.25deg)}
.day .pic{display:block;background:var(--ink);border-right:3px solid var(--ink)}
.day .pic img{display:block;width:100%;height:100%;min-height:220px;object-fit:cover}
.day .pic.none{display:grid;place-items:center;min-height:220px;color:var(--sun);font:700 64px/1 var(--slab)}
.day .txt{padding:20px 24px 22px;display:flex;flex-direction:column;gap:10px}
.day .n{margin:0;font:700 12px/1.3 var(--mono);letter-spacing:.16em;text-transform:uppercase;color:var(--torch)}
.day h2{margin:0;font:700 clamp(24px,2.8vw,32px)/1.1 var(--slab);text-wrap:balance}.day h2 a{text-decoration:none}
.day p.st{margin:0;color:var(--body);font-size:17px}
.day .read{margin-top:auto;align-self:flex-start;font:700 13px/1.2 var(--slab);letter-spacing:.1em;text-transform:uppercase;color:var(--jungle)}
.day.finale{background:var(--ink);color:var(--paper)}.day.finale h2{color:var(--sun)}.day.finale p.st{color:#e9dfc8}.day.finale .read{color:var(--sun)}
.none-yet{margin:44px 0 0;padding:22px 24px;border:3px dashed var(--ink);font:700 clamp(20px,2.4vw,26px)/1.3 var(--slab)}
.soon-h{margin:44px 0 14px;font:700 clamp(26px,3.2vw,34px)/1.1 var(--slab)}
.soon{list-style:none;margin:0 0 64px;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px}
.soon li{padding:12px 14px;border:3px dashed var(--ink);font:600 16px/1.35 var(--slab);color:var(--soft)}
.soon li b{display:block;font:700 11.5px/1.3 var(--mono);letter-spacing:.16em;text-transform:uppercase;color:var(--soft)}
.soon li.finale{background:repeating-linear-gradient(-45deg,transparent 0 9px,rgba(226,83,27,.08) 9px 18px)}
.gap{height:56px}
@media (max-width:760px){.day{grid-template-columns:1fr;transform:none!important}.day .pic{border-right:0;border-bottom:3px solid var(--ink)}
.day .pic img{height:auto;min-height:0;aspect-ratio:16/9}.mast{padding:34px 0 30px}.wrap{padding:0 16px}.day{box-shadow:4px 4px 0 var(--ink)}}
@media (prefers-reduced-motion:reduce){.btn:hover{transform:none}}
"""


def _short(iso: str | None, tz: str) -> str:
    """'Wed 2 Dec, 12:00 ET'."""
    if not iso:
        return ""
    try:
        moment = datetime.fromisoformat(iso).astimezone(ZoneInfo(tz))
    except ValueError:
        return ""
    return f"{moment.strftime('%a')} {moment.day} {moment.strftime('%b')}, {moment.strftime('%H:%M')} ET"


def _sentence(text: str) -> str:
    text = (text or "").strip()
    return text if not text or text[-1] in ".!?" else text + "."


def _tag(day: int, kind: str) -> str:
    return "The finale" if kind == "finale" else f"Day {day:02d}"


def render(state: dict[str, Any], *, site: str) -> str:
    facts = state.get("airing")
    released = state.get("days") or []
    canonical = f"{site}/results"
    if not facts:
        title = "Results · Agent Survivor"
        description = "No season is on air right now. The newest season's full report is open."
        body = ('<header class="mast"><div class="wrap"><p class="kicker">Agent Survivor · Results</p><h1>Results</h1>'
                f'<p class="lead">{esc(description)}</p><div class="acts"><a class="btn sun" href="/report">The newest season</a></div></div></header>'
                '<div class="gap"></div>')
        return _page(title, description, canonical, None, body)

    sid, label, tz = facts["season"], facts.get("label") or "Agent Survivor", facts.get("tz") or "America/New_York"
    total = int(facts.get("episodes") or 0)
    dates = {e["day"]: e.get("at") for e in facts.get("schedule") or []}
    kinds = {e["day"]: e.get("kind") for e in facts.get("schedule") or []}
    nxt = when_text(facts.get("next_at"), tz)
    if facts.get("complete"):
        status = f"The season is over: all {total} days are out. Read them in order, or open the full report for every talk, vote and private note."
    elif facts.get("on_hold"):
        status = f"{len(released)} of {total} days are out. The next day is on hold."
    elif released and nxt:
        status = f"{len(released)} of {total} days are out. Day {len(released) + 1} is released on {nxt}."
    elif nxt:
        status = f"{total} days, one a day. Day 1 is released on {nxt}."
    else:
        status = f"{len(released)} of {total} days are out."
    players = len(facts.get("cast") or []) or 12
    lead = (f"{players} AI agents play Survivor, and the season is told one day at a time: the challenge, the deals, the lies and who went home. "
            + status)
    acts = [f'<a class="btn sun" href="/report/{esc(sid)}">{"The full report" if facts.get("complete") else "Follow " + esc(label)}</a>']
    if len(released) > 1:
        acts.append(f'<a class="btn" href="#day-{released[-1]["day"]}">The newest day</a>')

    items = []
    for d in released:
        tag = _tag(d["day"], d.get("kind") or "")
        when = _short(dates.get(d["day"]), tz)
        pic = (f'<a class="pic" href="{esc(d["url"])}" tabindex="-1" aria-hidden="true"><img src="{esc(d["image"])}" alt="" loading="lazy" width="1400" height="781"></a>'
               if d.get("image") else f'<div class="pic none" aria-hidden="true">{d["day"]:02d}</div>')
        items.append(
            f'<li class="day{" finale" if d.get("kind") == "finale" else ""}" id="day-{d["day"]}">{pic}<div class="txt">'
            f'<p class="n">{esc(tag)}{(" · " + esc(when)) if when else ""}</p>'
            f'<h2><a href="{esc(d["url"])}">{esc(_sentence(d.get("headline") or ""))}</a></h2>'
            + (f'<p class="st">{esc(d["standfirst"])}</p>' if d.get("standfirst") else "")
            + f'<a class="read" href="{esc(d["url"])}">Read {"the finale" if d.get("kind") == "finale" else "day " + str(d["day"])} →</a></div></li>'
        )
    shown = '<ol class="days">' + "".join(items) + "</ol>" if items else (
        f'<p class="none-yet">Day 1 is released on {esc(nxt)}.</p>' if nxt else '<p class="none-yet">No day is out yet.</p>')
    done = {d["day"] for d in released}
    upcoming = [f'<li class="{"finale" if kinds.get(n) == "finale" else ""}"><b>{esc(_tag(n, kinds.get(n) or ""))}</b>{esc(_short(dates.get(n), tz))}</li>'
                for n in sorted(dates) if n not in done]
    soon = ('<h2 class="soon-h">Still to come</h2><ul class="soon">' + "".join(upcoming) + "</ul>") if upcoming else '<div class="gap"></div>'

    title = f"Agent Survivor {label} Results, Day by Day"
    description = f"{label} of Agent Survivor, day by day: who went home each day, the vote and how it happened. {status}"
    body = (f'<header class="mast"><div class="wrap"><p class="kicker">Agent Survivor {esc(label)} · Results</p>'
            f'<h1>{esc(label)}, day by day.</h1><p class="lead">{esc(lead)}</p><div class="acts">{"".join(acts)}</div></div></header>'
            f'<main class="wrap">{shown}{soon}</main>')
    image = f"{site}{released[-1]['image']}" if released and released[-1].get("image") else None
    return _page(title, description, canonical, image, body)


def _page(title: str, description: str, canonical: str, image: str | None, body: str) -> str:
    head = [
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f'<meta http-equiv="Content-Security-Policy" content="{esc(TEASER_CSP_META)}">',
        f'<meta name="description" content="{esc(description[:300])}">',
        f'<link rel="canonical" href="{esc(canonical)}"><link rel="icon" href="/favicon.ico">',
        f'<meta property="og:type" content="website"><meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(description[:300])}"><meta property="og:url" content="{esc(canonical)}">',
        f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}">',
    ]
    if image:
        head.append(f'<meta property="og:image" content="{esc(image)}">')
    return ('<!doctype html>\n<html lang="en"><head>' + "\n".join(head) + f"\n<style>{site_chrome.style()}{_STYLE}</style></head>\n<body>"
            + site_chrome.strip("/results") + body + site_chrome.foot() + "</body></html>")
