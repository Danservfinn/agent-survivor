"""A whole season on one page: every day's story in order, each with its pictures,
then each agent's story.

While a season is on air the page is private: it is read with a password
(backend/page_password.py) and tells days that are not out yet. Once the season
is over it is the season's page under Results (Danny, 2026-12-01), open to
anyone, with the daily pages' own rule: the open chapters for every visitor, the
rest for a reader who gave an email.

Nothing new is written here. The days are the daily pages' own chapters
(backend/episode_story.py, drawn by backend/season_episode.py) and the agents'
stories are the reviewed ones the report carries (backend/story_pages.py), so
this page says what those pages say. Server-rendered HTML with no script.

The page tells the ending, so it is never built from one day's cut: the caller
(backend/api.py) hands it the complete season's report, after the password or
after the last day is out. The private page's pictures are served from under its
own address, behind the same cookie; the public page uses the season's own.
"""

from __future__ import annotations

from typing import Any

from . import episode_story, site_chrome, story_pages
from .episode_text import days
from .season_episode import _STYLE, _Page, _cast_key, _count, _deceit, _figures, _headline, esc
from .season_teaser import TEASER_CSP, TEASER_CSP_META

NARRATIVE_CSP = TEASER_CSP

_EXTRA = """
.mast .wrap.one{grid-template-columns:1fr}
.hush{display:inline-block;margin:18px 0 0;padding:8px 12px;border:3px dashed var(--ink);font:12.5px/1.5 var(--mono);color:var(--ink);max-width:70ch}
.toc{padding-top:44px}
.toc h2{margin:0 0 14px;font:800 14px/1 var(--slab);letter-spacing:.16em;text-transform:uppercase}
.toc ol{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:10px 18px}
.toc li{display:grid}
.toc a{display:grid;grid-template-columns:auto 1fr;gap:12px;align-items:baseline;padding:10px 13px;background:var(--card);border:3px solid var(--ink);
box-shadow:4px 4px 0 var(--ink);text-decoration:none;font:800 16.5px/1.25 var(--slab)}
.toc a:hover{transform:translate(2px,2px);box-shadow:2px 2px 0 var(--ink);color:var(--ink);background:var(--sun)}
.toc a b{font:900 26px/.9 var(--slab);color:var(--torch)}
.toc a.all{background:var(--ink);color:var(--paper)}.toc a.all b{color:var(--sun)}.toc a.all:hover{color:var(--ink)}
.day{margin-top:64px;border-top:8px solid var(--ink);scroll-margin-top:8px}
.day .mast{padding-top:40px}
h2.dh{margin:0 0 14px;font:900 clamp(30px,4.4vw,52px)/1.05 var(--slab);letter-spacing:-.015em;text-wrap:balance}
.day .dayno b{font-size:clamp(96px,15vw,170px)}
.day .cols{padding-bottom:0}
.dayend{display:flex;flex-wrap:wrap;gap:12px 22px;align-items:center;justify-content:space-between;padding-top:6px;padding-bottom:10px}
.dayend p{margin:0;font:800 clamp(18px,2vw,22px)/1.25 var(--slab)}
.dayend nav{display:flex;gap:10px;flex-wrap:wrap}
.agents{margin-top:64px;border-top:8px solid var(--ink);scroll-margin-top:8px}
.agents .list{display:grid;gap:44px;padding-top:44px;padding-bottom:20px;max-width:860px;margin:0}
.agent{scroll-margin-top:12px}
.agent>header{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:0 0 12px;padding-bottom:10px;border-bottom:3px solid var(--ink)}
.agent .pl{font:900 44px/.8 var(--slab);color:var(--torch);min-width:1.7em}
.agent h3{margin:0;font:800 clamp(23px,2.8vw,31px)/1.1 var(--slab)}.agent h3 span{font-weight:600;color:var(--soft)}
.agent .fate{padding:2px 7px;border:2px solid var(--ink);font:700 10px/1.5 var(--mono);letter-spacing:.12em;text-transform:uppercase}
.agent .fate.win{background:var(--sun)}
.agent .first{margin:0 0 20px;max-width:64ch;font-size:19px;line-height:1.5;font-weight:600}
.agent section{margin:0 0 22px}
.agent h4{margin:0 0 10px;font:800 13px/1.2 var(--slab);letter-spacing:.14em;text-transform:uppercase;color:var(--jungle)}
.agent p{margin:0 0 14px;max-width:64ch}
.agent ol,.agent ul{margin:0 0 14px;padding:0;list-style:none;display:grid;gap:10px;max-width:64ch;counter-reset:st}
.agent ol li{position:relative;padding:11px 14px 11px 50px;background:var(--card);border:3px solid var(--ink);counter-increment:st}
.agent ol li::before{content:counter(st);position:absolute;left:12px;top:9px;font:900 26px/1 var(--slab);color:var(--torch)}
.agent ul li{position:relative;padding-left:22px}.agent ul li::before{content:"";position:absolute;left:0;top:.62em;width:11px;height:4px;background:var(--torch)}
.writer{margin:0 0 8px;padding:12px 14px;border:3px dashed var(--ink);font:12px/1.55 var(--mono);color:var(--soft);max-width:72ch}
.lockline{margin:-22px 0 54px;padding:12px 14px;border:3px dashed var(--ink);max-width:64ch;font-size:16px;line-height:1.5}
.lockline b{font:800 15px/1.3 var(--slab)}.lockline a{font-weight:600}
.join{margin-top:44px;margin-bottom:0;scroll-margin-top:12px}
.acts{display:flex;flex-wrap:wrap;gap:12px;margin:22px 0 0}
.gate{max-width:640px;margin-top:34px}
.locked input[type=password]{width:100%;padding:12px 13px;border:3px solid var(--paper);background:var(--paper);color:var(--ink);font:17px/1.3 var(--mono);border-radius:0}
.locked input[type=password]:focus{outline:3px solid var(--torch);outline-offset:2px}
@media (max-width:900px){.day .dayno b{font-size:clamp(84px,26vw,130px)}}
@media print{.toc,.dayend nav{display:none}.day,.agents{break-before:page}}
"""

_STYLE_ALL = _STYLE + _EXTRA


def _name(label: str) -> str:
    return f"Agent Survivor {label}" if label and label != "Agent Survivor" else "Agent Survivor"


def _document(title: str, body: str, public: list[str] | None = None) -> str:
    """`public` is the head of a page anyone may find (its address, description and picture);
    without it the page is kept out of search and names itself to no other site."""
    head = "\n".join([
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f'<meta http-equiv="Content-Security-Policy" content="{esc(TEASER_CSP_META)}">',
    # same-origin, not no-referrer: under no-referrer a browser posts the password form with "Origin: null",
    # and the form is then refused as sent from elsewhere (2026-12-01)
    ] + (public if public is not None else ['<meta name="robots" content="noindex, nofollow">', '<meta name="referrer" content="same-origin">']))
    return f'<!doctype html>\n<html lang="en"><head>{head}\n<style>{_STYLE_ALL}{site_chrome.chrome_css()}</style></head>\n<body>{body}</body></html>'


def share_base(season: str) -> str:
    return f"/report/{season}/narrative/share/"


def _day(story: dict[str, Any], season: str, last: int, *, base: str | None, reader: bool) -> str:
    day, total = int(story["day"]), int(story.get("of") or last)
    page = _Page(story, season, "", base)
    shown = [c for c in story["chapters"] if c.get("open") or reader]
    closed = [c for c in story["chapters"] if not (c.get("open") or reader)]
    # a chapter's id is its name on a daily page; ten days on one page need ten of each
    chapters = _figures(story) + "".join(page.chapter({**c, "id": f"day-{day}-{c['id']}"}, i) for i, c in enumerate(shown, start=1))
    if closed:
        chapters += (f'<p class="lockline"><b>{len(closed)} more {"chapter" if len(closed) == 1 else "chapters"} of day {day}:</b> '
                     f'{esc("; ".join(c["title"] for c in closed))}. <a href="#join">Free with your email</a>.</p>')  # a title may hold a comma
    lead = (story.get("plates") or {}).get("lead")
    kicker = "the finale" if story["kind"] == "finale" else f"round {story['round']}"
    if story["kind"] == "finale":
        closing = "That was the season."
    else:
        closing = f"{story['left']} players are left." if story.get("left") else ""
    nav = []
    if day > 1:
        nav.append(f'<a class="btn" href="#day-{day - 1}">← Day {day - 1}</a>')
    if day < last:
        nav.append(f'<a class="btn" href="#day-{day + 1}">Day {day + 1} →</a>')
    nav.append('<a class="btn" href="#days">All days</a>')
    return (
        f'<article class="day" id="day-{day}"><header class="mast"><div class="wrap">'
        f'<div class="dayno"><small>Day</small><b>{day:02d}</b><span>of {total}</span></div>'
        f'<div><p class="kicker">{esc(kicker)}</p><h2 class="dh">{_headline(story["headline"])}.</h2><p class="stand">{esc(story["standfirst"])}</p></div>'
        f'{("<div style=\"grid-column:1/-1\">" + page.plate(lead, "lead") + "</div>") if lead else ""}'
        "</div></header>"
        f'<div class="wrap cols"><div class="story">{chapters}</div>'
        f'<aside class="rail">{_count(page, story.get("count") or {})}{_deceit(page, story.get("deceit") or [])}{_cast_key(page)}</aside></div>'
        f'<div class="wrap dayend"><p>{esc(closing)}</p><nav aria-label="Day {day}">{"".join(nav)}</nav></div>'
        "</article>"
    )


def _agents(report: dict[str, Any]) -> str:
    stories = report.get("stories") or {}
    order = story_pages._ordered(report)
    if not order:
        return ""
    items = []
    for m in order:
        aid = m["agent_id"]
        story = stories[aid]
        place = m.get("place")
        sections = "".join(f'<section><h4>{esc(sec.get("title"))}</h4>{story_pages._blocks(sec.get("blocks") or [])}</section>'
                           for sec in story.get("sections") or [])
        items.append(
            f'<article class="agent" id="story-{esc(aid)}"><header><span class="pl">{esc(story_pages._ordinal(place)) if place else "–"}</span>'
            f'<i class="dot" style="--tie:{story_pages._hex(report, aid)}"></i>'
            f'<h3>{esc(m.get("model"))} <span>({esc(m.get("alias") or "")})</span></h3>'
            f'<span class="fate{" win" if m.get("is_winner") else ""}">{esc(m.get("fate") or "")}</span></header>'
            f'<p class="first">{esc(story_pages._first_line(story))}</p>{sections}</article>'
        )
    return (
        '<section class="agents" id="agents"><header class="mast"><div class="wrap one"><div>'
        '<p class="kicker">The agents\' stories</p>'
        f'<h2 class="dh">How each of the {len(report.get("models") or [])} agents played.</h2>'
        '<p class="stand">One story per agent, in finishing order: the game it played, and how it won or how it went out.</p>'
        "</div></div></header>"
        f'<div class="wrap"><div class="list">{"".join(items)}</div>{story_pages._writer_note(stories)}</div></section>'
    )


def _join(season: str, back: str, notice: str | None) -> str:
    """The sign-up form of the public page, once, for a visitor who has given no email."""
    warn = f'<p class="notice" role="alert">{esc(notice)}</p>' if notice else ""
    return (
        '<div class="wrap"><section class="locked join" id="join">'
        "<h2>The rest of every day is free with your email.</h2>"
        "<p>Every private talk, each player's playbook, every half-truth and lie beside the reason it gave, who spied on whom, "
        f"and each vote with its reason. Give your email and it opens at once.</p>{warn}"
        '<form method="post" action="/api/subscribe">'
        '<label class="f">Your email<input type="email" name="email" required autocomplete="email" maxlength="254" placeholder="you@example.com"></label>'
        '<div class="hp" aria-hidden="true"><label>Leave this empty<input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>'
        f'<input type="hidden" name="next" value="{esc(back)}"><input type="hidden" name="source" value="{esc(f"season/{season}")}">'
        '<button type="submit">Open the whole season</button></form>'
        '<p class="fine">One email for each round. Unsubscribe with one click. <a href="/privacy">What we keep</a>.</p>'
        "</section></div>"
    )


def render(report: dict[str, Any], db: Any, *, label: str, on_air: bool = False, private: bool = True, reader: bool = True,
           site: str = "", path: str | None = None, current: str | None = None, notice: str | None = None) -> str | None:
    """The page, from the complete season's report. `db` is that season's season.db
    (the rounds' schemes are read from it). None when the report has no day to tell.

    `private` is the password page: every chapter, its own pictures, kept from search.
    Otherwise it is the public page of a season that is over, at `path` on `site`:
    `reader` (an email was given) opens the closed chapters, as on a daily page."""
    season = str((report.get("season") or {}).get("season_id") or "")
    told = [story for story in (episode_story.build(report, item["day"], db) for item in days(report)) if story]
    if not told:
        return None
    reader = reader or private
    base = share_base(season) if private else None
    name = _name(label)
    last = int(told[-1]["day"])
    page = _Page(told[0], season, "", base)
    roster = next((s for s in report.get("scenes") or [] if s.get("id") == "roster"), None)
    agents = _agents(report)
    contents = "".join(f'<li><a href="#day-{int(s["day"])}"><b>{int(s["day"]):02d}</b><span>{esc(s["headline"])}</span></a></li>' for s in told)
    if agents:
        contents += '<li><a class="all" href="#agents"><b>+</b><span>Each agent\'s story</span></a></li>'
    stand = f"Every day of the season on one page, in order{', then the story of each agent' if agents else ''}."
    if private:
        note = ('<p class="hush">' + esc("This page tells days that are not out yet, and the winner. Please keep the link and the password to yourself."
                                          if on_air else "This page is read with a password.") + "</p>")
    else:
        note = f'<div class="acts"><a class="btn" href="/report/{esc(season)}">The full report</a></div>'
    own = path or f"/report/{season}/narrative"
    title = f"{name}: the whole season"
    public = None
    if not private:
        description = f"{label} of Agent Survivor in {last} days: who went home each day, the vote and how it happened, with a picture for each day."
        public = [f'<meta name="description" content="{esc(description)}">', f'<link rel="canonical" href="{esc(site + own)}">',
                  f'<meta property="og:type" content="article"><meta property="og:title" content="{esc(title)}">',
                  f'<meta property="og:description" content="{esc(description)}"><meta property="og:url" content="{esc(site + own)}">',
                  f'<meta name="twitter:card" content="{"summary_large_image" if roster else "summary"}">']
        if roster:
            public.append(f'<meta property="og:image" content="{esc(site)}/report/{esc(season)}/share/{esc(roster["file"])}?v={esc(roster.get("key") or "")}">')
    body = (
        site_chrome.strip(current or f"/report/{season}", (f"/report/{season}", label)) +
        '<header class="mast"><div class="wrap one"><div>'
        f'<p class="kicker">{esc(name)} · the whole season</p>'
        f"<h1>The season in {last} days.</h1>"
        f'<p class="stand">{esc(stand)}</p>{note}</div>'
        f'{page.plate(roster, "lead") if roster else ""}'
        "</div></header>"
        f'<nav class="wrap toc" id="days" aria-label="The days"><h2>The days</h2><ol>{contents}</ol></nav>'
        + ("" if reader else _join(season, own, notice))
        + "".join(_day(story, season, last, base=base, reader=reader) for story in told)
        + agents
        + '<div class="next" style="margin-top:54px"><div class="wrap"><p>That was the season.</p><nav><a class="btn" href="#days">Back to the days</a></nav></div></div>'
        + site_chrome.foot("Every sentence here is built from the season's record, and every quotation is a model's own words. "
                           "The captions state the facts; the pictures do not.")
    )
    return _document(title, body, public)


def render_gate(season: str, *, label: str, notice: str | None = None) -> str:
    """What a visitor without the cookie gets: the form, and nothing of the season."""
    name = _name(label)
    warn = f'<p class="notice" role="alert">{esc(notice)}</p>' if notice else ""
    body = (
        site_chrome.strip(f"/report/{season}", (f"/report/{season}", label)) +
        '<header class="mast"><div class="wrap one"><div>'
        f'<p class="kicker">{esc(name)} · the whole season</p>'
        "<h1>This page needs a password.</h1>"
        '<p class="stand">It tells the whole season on one page, the ending included.</p>'
        "</div></div></header>"
        '<div class="wrap"><section class="locked gate">'
        f"<h2>Enter the password</h2>{warn}"
        f'<form method="post" action="/report/{esc(season)}/narrative">'
        '<label class="f">Password<input type="password" name="password" required autocomplete="current-password" maxlength="200" autofocus></label>'
        '<button type="submit">Open the season</button></form>'
        '<p class="fine">Once opened, the page stays open on this device for 30 days.</p>'
        "</section></div>"
        + site_chrome.foot()
    )
    return _document(f"{name}: the whole season", body)
