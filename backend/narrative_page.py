"""A whole season told in pages: a cover, one page for each day with its pictures,
and a page of the agents' stories. A bar at the top of every page leads to each day.

While a season is on air the pages are private: they are read with a password
(backend/page_password.py) and tell days that are not out yet. Once the season
is over they are the season's pages under Results (Danny, 2026-12-01), open to
anyone, with the daily pages' own rule: the open chapters for every visitor, the
rest for a reader who gave an email.

Nothing new is written here. A day is the daily page's own chapters
(backend/episode_story.py, drawn by backend/season_episode.py) and the agents'
stories are the reviewed ones the report carries (backend/story_pages.py), so
these pages say what those pages say. Server-rendered HTML with no script.

The pages tell the ending, so they are never built from one day's cut: the caller
(backend/api.py) hands them the complete season's report, after the password or
after the last day is out. The private pages' pictures are served from under
their own address, behind the same cookie; the public pages use the season's own.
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
.daynav{position:sticky;top:0;z-index:20;background:var(--ink);border-bottom:3px solid var(--ink)}
.daynav .wrap{display:flex;align-items:center;gap:5px;overflow-x:auto;padding-top:7px;padding-bottom:7px;scrollbar-width:none}
.daynav .wrap::-webkit-scrollbar{display:none}
.daynav a{flex:none;min-width:44px;padding:9px 9px 7px;border:2px solid transparent;color:var(--paper);text-decoration:none;text-align:center;font:900 20px/1 var(--slab)}
.daynav a.w{padding:11px 12px 10px;font:700 12px/1 var(--mono);letter-spacing:.14em;text-transform:uppercase}
.daynav a:hover{color:var(--sun);border-color:var(--sun)}
.daynav a[aria-current]{background:var(--sun);color:var(--ink);border-color:var(--sun)}
.daynav .l{flex:none;margin:0 2px 0 12px;font:700 11px/1 var(--mono);letter-spacing:.16em;text-transform:uppercase;color:#b9ad93}
.daynav .sp{flex:none;width:10px}
.rail{top:74px}
/* the text fills its column on these pages (Danny, 2026-12-01: "make the text fill the screen better") */
.ch p,.line p,.private p,.pull p,.marks li,.writer{max-width:none}.stand{max-width:62ch}
.hush{display:inline-block;margin:18px 0 0;padding:8px 12px;border:3px dashed var(--ink);font:12.5px/1.5 var(--mono);color:var(--ink);max-width:70ch}
.acts{display:flex;flex-wrap:wrap;gap:12px;margin:22px 0 0}
.toc{padding-top:54px;padding-bottom:30px}
.toc h2{margin:0 0 14px;font:800 14px/1 var(--slab);letter-spacing:.16em;text-transform:uppercase}
.toc ol{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:12px 18px}
.toc li{display:grid}
.toc a{display:grid;grid-template-columns:auto 1fr;gap:12px;align-items:baseline;padding:11px 13px;background:var(--card);border:3px solid var(--ink);
box-shadow:4px 4px 0 var(--ink);text-decoration:none;font:800 16.5px/1.25 var(--slab)}
.toc a:hover{transform:translate(2px,2px);box-shadow:2px 2px 0 var(--ink);color:var(--ink);background:var(--sun)}
.toc a b{font:900 26px/.9 var(--slab);color:var(--torch)}
.toc a.all{background:var(--ink);color:var(--paper)}.toc a.all b{color:var(--sun)}.toc a.all:hover{color:var(--ink)}
.names{list-style:none;margin:26px 0 0;padding:0;display:flex;flex-wrap:wrap;gap:8px 10px}
.names a{display:flex;gap:7px;align-items:center;padding:5px 9px 4px;border:2px solid var(--ink);background:var(--card);text-decoration:none;font:800 14px/1.2 var(--slab)}
.names a:hover{background:var(--sun);color:var(--ink)}
.agents .list{display:grid;gap:56px;padding-top:50px;padding-bottom:20px}
.agent{scroll-margin-top:70px;display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:0 54px;align-items:start}
.agent .body{min-width:0}
.agent>aside{position:sticky;top:74px}
.agent .box h3{margin:0 0 12px;font:800 14px/1 var(--slab);letter-spacing:.16em;text-transform:uppercase;color:var(--ink)}
.facts{list-style:none;margin:0;padding:0;display:grid;gap:8px;font-size:15px}
.facts li{display:flex;justify-content:space-between;gap:12px;border-bottom:2px dashed rgba(22,19,14,.22);padding-bottom:6px}
.facts li:last-child{border-bottom:0}.facts b{font:800 15px/1.3 var(--slab);text-align:right}
.agent>header{grid-column:1/-1;display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:0 0 12px;padding-bottom:10px;border-bottom:3px solid var(--ink)}
.agent .pl{font:900 44px/.8 var(--slab);color:var(--torch);min-width:1.7em}
.agent h2{margin:0;font:800 clamp(23px,2.8vw,31px)/1.1 var(--slab)}.agent h2 span{font-weight:600;color:var(--soft)}
.agent .fate{padding:2px 7px;border:2px solid var(--ink);font:700 10px/1.5 var(--mono);letter-spacing:.12em;text-transform:uppercase}
.agent .fate.win{background:var(--sun)}
.agent .first{margin:0 0 20px;font-size:19px;line-height:1.5;font-weight:600}
.agent section{margin:0 0 22px}
.agent h3{margin:0 0 10px;font:800 13px/1.2 var(--slab);letter-spacing:.14em;text-transform:uppercase;color:var(--jungle)}
.agent p{margin:0 0 14px}
.agent .body ol,.agent .body ul{margin:0 0 14px;padding:0;list-style:none;display:grid;gap:10px;counter-reset:st}
.agent .body ol li{position:relative;padding:11px 14px 11px 50px;background:var(--card);border:3px solid var(--ink);counter-increment:st}
.agent .body ol li::before{content:counter(st);position:absolute;left:12px;top:9px;font:900 26px/1 var(--slab);color:var(--torch)}
.agent .body ul li{position:relative;padding-left:22px}.agent .body ul li::before{content:"";position:absolute;left:0;top:.62em;width:11px;height:4px;background:var(--torch)}
.writer{margin:0 0 8px;padding:12px 14px;border:3px dashed var(--ink);font:12px/1.55 var(--mono);color:var(--soft);max-width:72ch}
.mails{display:grid;gap:26px;padding-top:44px;padding-bottom:30px}
.mailrow{background:var(--card);border:3px solid var(--ink);box-shadow:6px 6px 0 var(--ink);padding:18px 20px 16px}
.mailrow>header{display:flex;gap:14px;align-items:baseline;margin:0 0 8px}
.mailrow>header b{font:900 34px/.9 var(--slab);color:var(--torch)}
.mailrow h2{margin:0;font:800 clamp(20px,2.4vw,26px)/1.15 var(--slab)}
.mailrow p{margin:0 0 10px}.mailrow .pv{font-style:italic;color:var(--soft)}
.mailrow .st{font:700 12px/1.5 var(--mono);letter-spacing:.06em;text-transform:uppercase;color:var(--jungle)}
.mailrow nav{display:flex;flex-wrap:wrap;gap:10px;margin-top:12px}
.gate{max-width:640px;margin-top:34px}
.locked input[type=password]{width:100%;padding:12px 13px;border:3px solid var(--paper);background:var(--paper);color:var(--ink);font:17px/1.3 var(--mono);border-radius:0}
.locked input[type=password]:focus{outline:3px solid var(--torch);outline-offset:2px}
@media (max-width:900px){.daynav .wrap{flex-wrap:wrap;gap:0;overflow:visible;padding:3px 10px 5px}.daynav .l,.daynav .sp{display:none}
.daynav a{flex:1 1 0;min-width:0;padding:10px 0 8px;font-size:17px}
.daynav a.w{flex:1 0 50%;order:-1;padding:8px 0 6px;font-size:10.5px}
.agent{scroll-margin-top:96px;grid-template-columns:1fr}.agent>aside{position:static;margin:0 0 22px;order:-1}.agent>header{order:-2}}
@media print{.daynav,.toc,.next nav{display:none}}
"""

_STYLE_ALL = _STYLE + _EXTRA


def _name(label: str) -> str:
    return f"Agent Survivor {label}" if label and label != "Agent Survivor" else "Agent Survivor"


def base(season: str) -> str:
    """The address of a season's cover; its days and its agents' page hang under it."""
    return f"/report/{season}/narrative"


def share_base(season: str) -> str:
    return f"{base(season)}/share/"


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


def _public_head(site: str, canonical: str, title: str, description: str, image: str | None, index: bool = True) -> list[str]:
    head = [f'<meta name="description" content="{esc(description)}">', f'<link rel="canonical" href="{esc(site + canonical)}">',
            f'<meta property="og:type" content="article"><meta property="og:title" content="{esc(title)}">',
            f'<meta property="og:description" content="{esc(description)}"><meta property="og:url" content="{esc(site + canonical)}">',
            f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}">']
    if image:
        head.append(f'<meta property="og:image" content="{esc(site + image)}">')
    if not index:
        head.append('<meta name="robots" content="noindex">')
    return head


def _has_stories(report: dict[str, Any]) -> bool:
    return bool(story_pages._ordered(report))


def _bar(report: dict[str, Any], season: str, here: str | int) -> str:
    """The bar at the top of every page: the cover, each day by its number, the agents.
    `here` is "cover", "agents" or a day's number."""
    def link(href: str, text: str, mark: str | int, cls: str = "", label: str = "", tip: str = "") -> str:
        return (f'<a href="{esc(href)}"' + (f' class="{cls}"' if cls else "") + (' aria-current="page"' if mark == here else "")
                + (f' aria-label="{esc(label)}"' if label else "") + (f' title="{esc(tip)}"' if tip else "") + f">{esc(text)}</a>")

    home = base(season)
    items = [link(home, "Season", "cover", "w"), '<span class="l" aria-hidden="true">Day</span>']
    items += [link(f"{home}/day/{d['day']}", f"{d['day']:02d}", d["day"], label=f"Day {d['day']}", tip=f"Day {d['day']}: {d['headline']}") for d in days(report)]
    if _has_stories(report):
        items += ['<span class="sp" aria-hidden="true"></span>', link(f"{home}/agents", "Agents", "agents", "w")]
    return f'<nav class="daynav" aria-label="The season, day by day"><div class="wrap">{"".join(items)}</div></nav>'


def _top(report: dict[str, Any], season: str, label: str, here: str | int, current: str | None = None) -> str:
    return site_chrome.strip(current or f"/report/{season}", (f"/report/{season}", label)) + _bar(report, season, here)


_FOOT = ("Every sentence here is built from the season's record, and every quotation is a model's own words. "
         "The captions state the facts; the pictures do not.")


def _join(story: dict[str, Any], closed: list[dict[str, Any]], season: str, first: int, back: str, notice: str | None, label: str) -> str:
    """In place of a day's closed chapters, for a visitor who has given no email: what they hold, and the form."""
    items = "".join(f"<li><b>{first + i:02d}</b>{esc(c['title'])}</li>" for i, c in enumerate(closed))
    warn = f'<p class="notice" role="alert">{esc(notice)}</p>' if notice else ""
    return (
        '<section class="locked" id="rest">'
        f'<h2>The rest of day {int(story["day"])} is free with your email.</h2>'
        "<p>Every private talk, each player's playbook, every half-truth and lie beside the reason it gave, who spied on whom, "
        "and each vote with its reason. Give your email and every day opens at once.</p>"
        f"<ol>{items}</ol>{warn}"
        '<form method="post" action="/api/subscribe">'
        '<label class="f">Your email<input type="email" name="email" required autocomplete="email" maxlength="254" placeholder="you@example.com"></label>'
        '<div class="hp" aria-hidden="true"><label>Leave this empty<input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>'
        f'<input type="hidden" name="next" value="{esc(back)}"><input type="hidden" name="source" value="{esc(f"season/{season}/{story["day"]}")}">'
        f'<button type="submit">Follow {esc(label)}</button></form>'
        '<p class="fine">One email for each round. Unsubscribe with one click. <a href="/privacy">What we keep</a>.</p>'
        "</section>"
    )


def render_cover(report: dict[str, Any], *, label: str, on_air: bool = False, private: bool = True, site: str = "",
                 path: str | None = None, current: str | None = None) -> str | None:
    """The season's first page: its picture and a card for each day. None when the report has no day to tell.

    `private` is the password pages' cover. Otherwise it is the public cover of a season
    that is over, at `path` on `site` (/results shows it)."""
    season = str((report.get("season") or {}).get("season_id") or "")
    told = days(report)
    if not told:
        return None
    name = _name(label)
    home = base(season)
    page = _Page({"cast": []}, season, "", share_base(season) if private else None)
    roster = next((s for s in report.get("scenes") or [] if s.get("id") == "roster"), None)
    stories = _has_stories(report)
    cards = "".join(f'<li><a href="{home}/day/{d["day"]}"><b>{d["day"]:02d}</b><span>{esc(d["headline"])}</span></a></li>' for d in told)
    if stories:
        cards += f'<li><a class="all" href="{home}/agents"><b>+</b><span>Each agent\'s story</span></a></li>'
    stand = f"One page for each day, in order{', then the story of each agent' if stories else ''}."
    if private:
        note = ('<p class="hush">' + esc("These pages tell days that are not out yet, and the winner. Please keep the link and the password to yourself."
                                          if on_air else "These pages are read with a password.") + "</p>")
    else:
        note = f'<div class="acts"><a class="btn" href="{home}/day/1">Start at day 1</a><a class="btn" href="/report/{esc(season)}">The full report</a></div>'
    title = f"{name}: the whole season"
    public = None
    if not private:
        description = f"{label} of Agent Survivor in {len(told)} days: who went home each day, the vote and how it happened, with a picture for each day."
        public = _public_head(site, path or home, title, description,
                              f"/report/{season}/share/{roster['file']}?v={roster.get('key') or ''}" if roster else None)
    body = (
        _top(report, season, label, "cover", current)
        + '<header class="mast"><div class="wrap one"><div>'
        f'<p class="kicker">{esc(name)} · the whole season</p>'
        f"<h1>The season in {len(told)} days.</h1>"
        f'<p class="stand">{esc(stand)}</p>{note}</div>'
        f'{page.plate(roster, "lead") if roster else ""}'
        "</div></header>"
        f'<nav class="wrap toc" aria-label="The days"><h2>The days</h2><ol>{cards}</ol></nav>'
        + site_chrome.foot(_FOOT)
    )
    return _document(title, body, public)


def render_day(report: dict[str, Any], db: Any, day: int, *, label: str, private: bool = True, reader: bool = True,
               site: str = "", notice: str | None = None) -> str | None:
    """One day's page, from the complete season's report. `db` is that season's season.db
    (the round's schemes are read from it). None when the season has no such day.

    On the public page `reader` (an email was given) opens the closed chapters, as on a daily page."""
    season = str((report.get("season") or {}).get("season_id") or "")
    story = episode_story.build(report, day, db)
    if story is None:
        return None
    reader = reader or private
    name = _name(label)
    home = base(season)
    last = len(days(report))
    total = int(story.get("of") or last)
    page = _Page(story, season, "", share_base(season) if private else None)
    shown = [c for c in story["chapters"] if c.get("open") or reader]
    closed = [c for c in story["chapters"] if not (c.get("open") or reader)]
    chapters = _figures(story) + "".join(page.chapter(c, i) for i, c in enumerate(shown, start=1))
    if closed:
        chapters += _join(story, closed, season, len(shown) + 1, f"{home}/day/{day}", notice, label)
    lead = (story.get("plates") or {}).get("lead")
    kicker = f"{name} · {'the finale' if story['kind'] == 'finale' else 'round ' + str(story['round'])}"
    if story["kind"] == "finale":
        closing = "That was the season."
    else:
        closing = f"{story['left']} players are left." if story.get("left") else ""
    nav = []
    if day > 1:
        nav.append(f'<a class="btn" href="{home}/day/{day - 1}">← Day {day - 1}</a>')
    if day < last:
        nav.append(f'<a class="btn" href="{home}/day/{day + 1}">Day {day + 1} →</a>')
    elif _has_stories(report):
        nav.append(f'<a class="btn" href="{home}/agents">Each agent\'s story →</a>')
    title = f"{name}, Day {day} of {total}: {story['headline']}"
    public = None
    if not private:
        # the same story as the season's daily page, which is the address to find
        public = _public_head(site, f"/report/{season}/day/{day}", title, f"{story['headline']}. {story['standfirst']}"[:300],
                              f"/report/{season}/share/{lead['file']}?v={lead.get('key') or ''}" if lead else None)
    body = (
        _top(report, season, label, day)
        + '<header class="mast"><div class="wrap">'
        f'<div class="dayno"><small>Day</small><b>{day:02d}</b><span>of {total}</span></div>'
        f'<div><p class="kicker">{esc(kicker)}</p><h1>{_headline(story["headline"])}.</h1><p class="stand">{esc(story["standfirst"])}</p></div>'
        f'{("<div style=\"grid-column:1/-1\">" + page.plate(lead, "lead") + "</div>") if lead else ""}'
        "</div></header>"
        f'<div class="wrap cols"><main class="story">{chapters}</main>'
        f'<aside class="rail">{_count(page, story.get("count") or {})}{_deceit(page, story.get("deceit") or [])}{_cast_key(page)}</aside></div>'
        f'<div class="next"><div class="wrap"><p>{esc(closing)}</p><nav aria-label="Next">{"".join(nav)}</nav></div></div>'
        + site_chrome.foot(_FOOT)
    )
    return _document(title, body, public)


def render_agents(report: dict[str, Any], *, label: str, private: bool = True, site: str = "") -> str | None:
    """Each agent's story on one page, in finishing order. None when the season has no stories."""
    season = str((report.get("season") or {}).get("season_id") or "")
    stories = report.get("stories") or {}
    order = story_pages._ordered(report)
    if not order:
        return None
    name = _name(label)
    home = base(season)
    items, names = [], []
    total = len(report.get("models") or [])
    for m in order:
        aid = m["agent_id"]
        story = stories[aid]
        place = m.get("place")
        dot = f'<i class="dot" style="--tie:{story_pages._hex(report, aid)}"></i>'
        sections = "".join(f'<section><h3>{esc(sec.get("title"))}</h3>{story_pages._blocks(sec.get("blocks") or [])}</section>'
                           for sec in story.get("sections") or [])
        names.append(f'<li><a href="#story-{esc(aid)}">{dot}{esc(m.get("model"))}</a></li>')
        items.append(
            f'<article class="agent" id="story-{esc(aid)}"><header><span class="pl">{esc(story_pages._ordinal(place)) if place else "–"}</span>{dot}'
            f'<h2>{esc(m.get("model"))} <span>({esc(m.get("alias") or "")})</span></h2>'
            f'<span class="fate{" win" if m.get("is_winner") else ""}">{esc(m.get("fate") or "")}</span></header>'
            f'<div class="body"><p class="first">{esc(story_pages._first_line(story))}</p>{sections}</div>'
            f'<aside>{story_pages.record_box(m, total, "h3")}</aside></article>'
        )
    last = len(days(report))
    title = f"{name}: the agents' stories"
    public = None if private else _public_head(site, f"{home}/agents", title, "How each agent played the season, from its own record.", None, index=False)
    body = (
        _top(report, season, label, "agents")
        + '<header class="mast"><div class="wrap one"><div>'
        f'<p class="kicker">{esc(name)} · the agents\' stories</p>'
        f'<h1>How each of the {len(report.get("models") or [])} agents played.</h1>'
        '<p class="stand">One story per agent, in finishing order: the game it played, and how it won or how it went out.</p>'
        f'<ul class="names">{"".join(names)}</ul>'
        "</div></div></header>"
        f'<main class="wrap agents"><div class="list">{"".join(items)}</div>{story_pages._writer_note(stories)}</main>'
        f'<div class="next" style="margin-top:44px"><div class="wrap"><p>{len(items)} stories.</p><nav aria-label="Next">'
        + (f'<a class="btn" href="{home}/day/{last}">← Day {last}</a>' if last else "") + f'<a class="btn" href="{home}">The season</a></nav></div></div>'
        + site_chrome.foot("Every sentence here is built from the season's record.")
    )
    return _document(title, body, public)


def render_mail_index(season: str, *, label: str, rows: list[dict[str, Any]]) -> str:
    """The operator's list of the season's daily emails: each day's subject, its line of preview,
    where its hook comes from and what stops a written hook from being sent."""
    name = _name(label)
    home = base(season)
    items = []
    for row in rows:
        day = int(row["day"])
        if row.get("source") == "written":
            state = "Written hook, approved" if row.get("status") == "approved" else "Written hook, NOT approved: the rule-built one is sent"
        elif row.get("status"):
            state = "Rule-built: the written hook has problems" if row.get("problems") else "Rule-built"
        else:
            state = "Rule-built: no written hook"
        problems = "".join(f"<li>{esc(p)}</li>" for p in row.get("problems") or [])
        hook = "".join(f"<p>{esc(p)}</p>" for p in row.get("hook") or [])
        items.append(
            f'<article class="mailrow"><header><b>{day:02d}</b><h2>{esc(row.get("subject"))}</h2></header>'
            f'<p class="pv">{esc(row.get("preview"))}</p>{hook}'
            f'<p class="st">{esc(state)}</p>' + (f'<ul class="marks">{problems}</ul>' if problems else "")
            + f'<nav><a class="btn" href="{home}/mail/{day}">See this email</a><a class="btn" href="{home}/mail/{day}?v=rule">Rule-built version</a></nav></article>'
        )
    body = (
        site_chrome.strip(f"/report/{season}", (f"/report/{season}", label))
        + '<header class="mast"><div class="wrap one"><div>'
        f'<p class="kicker">{esc(name)} · the daily emails</p>'
        "<h1>What each day's email says.</h1>"
        '<p class="stand">One email goes out when a day is released. It sets the day up and does not say who went home. '
        "A written hook is sent only once it is marked approved and passes its checks; until then the rule-built one goes out.</p>"
        "</div></div></header>"
        f'<main class="wrap mails">{"".join(items)}</main>'
        + site_chrome.foot()
    )
    return _document(f"{name}: the daily emails", body)


def render_gate(season: str, *, label: str, notice: str | None = None, next_path: str | None = None) -> str:
    """What a visitor without the cookie gets: the form, and nothing of the season.
    `next_path` is the page they asked for, to go to after the password."""
    name = _name(label)
    warn = f'<p class="notice" role="alert">{esc(notice)}</p>' if notice else ""
    keep = f'<input type="hidden" name="next" value="{esc(next_path)}">' if next_path else ""
    body = (
        site_chrome.strip(f"/report/{season}", (f"/report/{season}", label)) +
        '<header class="mast"><div class="wrap one"><div>'
        f'<p class="kicker">{esc(name)} · the whole season</p>'
        "<h1>These pages need a password.</h1>"
        '<p class="stand">They tell the whole season, one page for each day, the ending included.</p>'
        "</div></div></header>"
        '<div class="wrap"><section class="locked gate">'
        f"<h2>Enter the password</h2>{warn}"
        f'<form method="post" action="{base(esc(season))}">{keep}'
        '<label class="f">Password<input type="password" name="password" required autocomplete="current-password" maxlength="200" autofocus></label>'
        '<button type="submit">Open the season</button></form>'
        '<p class="fine">Once opened, the pages stay open on this device for 30 days.</p>'
        "</section></div>"
        + site_chrome.foot()
    )
    return _document(f"{name}: the whole season", body)
