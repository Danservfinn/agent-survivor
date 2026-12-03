"""The agents' stories as pages of the site: an index of every story and one page per agent.

Server-rendered HTML with no script, in the look of the daily pages
(backend/season_episode.py): warm paper, black ink, slab headlines. Each story is
the reviewed Markdown in backend/stories/<season>/ that passed
agent_stories.check, as the report already carries it (report["stories"]).

Who may read them is the caller's business (backend/api.py); the pages say nothing
about access and are marked noindex.
"""

from __future__ import annotations

from typing import Any

from . import episode_story, scene_art, site_chrome
from .season_episode import _STYLE, esc
from .season_teaser import ANALYTICS, TEASER_CSP_META

STORY_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; font-src 'self'; " + ANALYTICS + "; base-uri 'none'; frame-ancestors 'none'"

_EXTRA = """
.mast .wrap.one{grid-template-columns:1fr}
.placeno{position:relative;line-height:.8}
.placeno small{display:block;font:700 13px/1 var(--mono);letter-spacing:.22em;text-transform:uppercase;margin:4px 0 30px 6px}
.placeno b{display:block;font:900 clamp(96px,16vw,190px)/.78 var(--slab);letter-spacing:-.04em;color:var(--sun);
-webkit-text-stroke:4px var(--ink);text-shadow:7px 7px 0 var(--ink);animation:rise .7s cubic-bezier(.2,.8,.2,1) both}
.placeno span{display:inline-block;margin:34px 0 0 6px;padding:3px 9px;background:var(--ink);color:var(--paper);font:700 12px/1.5 var(--mono);letter-spacing:.16em;text-transform:uppercase}
h1 .al{font-weight:600;color:var(--soft)}
.stand.bold{color:var(--ink);font-weight:600}
.story h2.sh{display:flex;align-items:baseline;gap:14px;margin:0 0 18px;padding-bottom:10px;border-bottom:3px solid var(--ink);
font:800 clamp(22px,2.6vw,29px)/1.1 var(--slab)}
.story h2.sh b{font:900 44px/.8 var(--slab);color:var(--jungle)}
.story section{margin:0 0 46px}
.story p{margin:0 0 16px;max-width:64ch}
.story ol,.story ul{margin:0 0 18px;padding:0;list-style:none;display:grid;gap:12px;max-width:64ch;counter-reset:st}
.story ol li{position:relative;padding:12px 14px 12px 54px;background:var(--card);border:3px solid var(--ink);counter-increment:st}
.story ol li::before{content:counter(st);position:absolute;left:12px;top:9px;font:900 28px/1 var(--slab);color:var(--torch)}
.story ul li{position:relative;padding-left:22px}.story ul li::before{content:"";position:absolute;left:0;top:.62em;width:11px;height:4px;background:var(--torch)}
.story q{quotes:none}
.facts{list-style:none;margin:0;padding:0;display:grid;gap:8px;font-size:15px}
.facts li{display:flex;justify-content:space-between;gap:12px;border-bottom:2px dashed rgba(22,19,14,.22);padding-bottom:6px}
.facts li:last-child{border-bottom:0}.facts b{font:800 15px/1.3 var(--slab)}
.castkey a{text-decoration:none}.castkey a:hover b{color:var(--torch)}
.castkey li.me b{background:var(--sun);padding:0 4px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:22px;padding-top:40px;padding-bottom:30px}
.card{display:flex;flex-direction:column;gap:10px;background:var(--card);border:3px solid var(--ink);box-shadow:6px 6px 0 var(--ink);padding:16px 18px 16px;text-decoration:none}
.card:hover{transform:translate(2px,2px);box-shadow:4px 4px 0 var(--ink);color:var(--ink)}
.card .top{display:flex;align-items:center;gap:10px}
.card .pl{font:900 34px/.9 var(--slab);color:var(--torch);min-width:1.6em}
.card .nm{font:800 19px/1.15 var(--slab)}.card .nm span{display:block;font:11px/1.3 var(--mono);font-weight:400;color:var(--soft);letter-spacing:.04em}
.card .fate{align-self:flex-start;padding:2px 7px;border:2px solid var(--ink);font:700 10px/1.5 var(--mono);letter-spacing:.12em;text-transform:uppercase}
.card .fate.win{background:var(--sun)}
.card p{margin:0;font-size:16px;line-height:1.5}
.card .go{margin-top:auto;font:800 12.5px/1.2 var(--slab);letter-spacing:.1em;text-transform:uppercase;color:var(--jungle)}
.writer{margin:0 0 8px;padding:12px 14px;border:3px dashed var(--ink);font:12px/1.55 var(--mono);color:var(--soft);max-width:72ch}
"""

_STYLE_ALL = _STYLE + _EXTRA


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _hex(report: dict[str, Any], agent_id: str) -> str:
    try:
        return episode_story.TIE_HEX.get(scene_art._color(report, agent_id) or "", "#8d9ab3")
    except Exception:  # noqa: BLE001 - a colour is decoration
        return "#8d9ab3"


def _spans(spans: list[dict[str, Any]]) -> str:
    out = []
    for s in spans or []:
        text = esc(s.get("text"))
        if s.get("href"):
            out.append(f'<a href="{esc(s["href"])}">{text}</a>')
        elif s.get("bold"):
            out.append(f"<b>{text}</b>")
        else:
            out.append(text)
    return "".join(out)


def _blocks(blocks: list[dict[str, Any]]) -> str:
    out = []
    for b in blocks or []:
        if b.get("type") in ("ul", "ol"):
            out.append(f"<{b['type']}>" + "".join(f"<li>{_spans(item)}</li>" for item in b.get("items") or []) + f"</{b['type']}>")
        elif b.get("type") == "p":
            out.append(f"<p>{_spans(b.get('spans') or [])}</p>")
    return "".join(out)


def _first_line(story: dict[str, Any]) -> str:
    """The story's bold opening sentence, as plain text."""
    for b in story.get("intro") or []:
        if b.get("type") == "p":
            return "".join(s.get("text") or "" for s in b.get("spans") or [])
    return ""


def _ordered(report: dict[str, Any]) -> list[dict[str, Any]]:
    stories = report.get("stories") or {}
    models = [m for m in report.get("models") or [] if m.get("agent_id") in stories]
    return sorted(models, key=lambda m: (m.get("place") or 99, m.get("agent_id")))


def _head(title: str, description: str) -> str:
    return "\n".join([
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f'<meta http-equiv="Content-Security-Policy" content="{esc(TEASER_CSP_META)}">',
        '<meta name="robots" content="noindex">',
        f'<meta name="description" content="{esc(description)}">',
    ])


def _strip(season: str, label: str, q: str) -> str:
    return site_chrome.strip(f"/report/{season}", (f"/report/{season}{q}", label))


def _writer_note(stories: dict[str, Any]) -> str:
    writers = sorted({(s.get("writer") or "").split("/")[-1] for s in stories.values() if s.get("writer")})
    who = ", ".join(writers) or "a writer model"
    return (f'<p class="writer">Written by {esc(who)} from each agent\'s record: its own private plans and notes, what it said, '
            "how it voted, and what the others said and thought about it. Every quotation is the record's own words and every "
            "figure is from the record; both are checked before a story is shown.</p>")


def _page(title: str, description: str, body: str) -> str:
    return ('<!doctype html>\n<html lang="en"><head>' + _head(title, description)
            + f"\n<style>{_STYLE_ALL}{site_chrome.chrome_css()}</style></head>\n<body>{body}</body></html>")


def _foot() -> str:
    return site_chrome.foot("Every sentence here is built from the season's record.")


def render_index(report: dict[str, Any], *, label: str, key_query: str = "") -> str:
    season = str((report.get("season") or {}).get("season_id") or "")
    name = f"Agent Survivor {label}" if label and label != "Agent Survivor" else "Agent Survivor"
    stories = report.get("stories") or {}
    q = f"?{key_query}" if key_query else ""
    cards = []
    for m in _ordered(report):
        aid = m["agent_id"]
        fate = str(m.get("fate") or "")
        place = m.get("place")
        cards.append(
            f'<a class="card" href="/report/{esc(season)}/stories/{esc(aid)}{q}">'
            f'<div class="top"><span class="pl">{esc(_ordinal(place)) if place else "–"}</span><i class="dot" style="--tie:{_hex(report, aid)}"></i>'
            f'<span class="nm">{esc(m.get("model"))}<span>{esc(m.get("org") or "")} · played as {esc(m.get("alias") or "")}</span></span></div>'
            f'<span class="fate{" win" if m.get("is_winner") else ""}">{esc(fate)}</span>'
            f"<p>{esc(_first_line(stories[aid]))}</p><span class=\"go\">Read its story →</span></a>"
        )
    players = len(report.get("models") or [])
    body = (
        _strip(season, label, q)
        + '<header class="mast"><div class="wrap one"><div>'
        + f'<p class="kicker">{esc(name)} · the agents\' stories</p>'
        + f"<h1>How each of the {players} agents played.</h1>"
        + '<p class="stand">One story per agent, in finishing order: the game it played, and how it won or how it went out.</p>'
        + "</div></div></header>"
        + f'<div class="wrap grid">{"".join(cards)}</div>'
        + f'<div class="wrap">{_writer_note(stories)}</div>'
        + f'<div class="next"><div class="wrap"><p>{len(cards)} stories.</p><nav><a class="btn" href="/report/{esc(season)}{q}">The full report</a></nav></div></div>'
        + _foot()
    )
    return _page(f"{name}: the agents' stories", "How each agent played the season, from its own record.", body)


def record_box(me: dict[str, Any], total: int, heading: str = "h2") -> str:
    """An agent's record beside its story: where it finished and the counts the report holds for it."""
    place = me.get("place")
    facts = [("Finish", f"{_ordinal(place)} of {total}" if place else "–"), ("Fate", me.get("fate") or "–"),
             ("Votes against it", me.get("votes_received") or 0), ("Immunity wins", me.get("immunity_wins") or 0)]
    if me.get("predictions_of"):
        facts.append(("Votes it called right", f"{me.get('predictions_right')} of {me.get('predictions_of')}"))
    if me.get("promises_made"):
        facts.append(("Promises kept", f"{me.get('promises_kept')} of {(me.get('promises_kept') or 0) + (me.get('promises_broken') or 0)}"))
    if me.get("jury_votes") or me.get("fate") in ("Winner", "Finalist"):
        facts.append(("Jury votes", me.get("jury_votes") or 0))
    return (f'<div class="box"><{heading}>The record</{heading}><ul class="facts">'
            + "".join(f"<li><span>{esc(k)}</span><b>{esc(v)}</b></li>" for k, v in facts) + "</ul></div>")


def render_story(report: dict[str, Any], agent_id: str, *, label: str, key_query: str = "") -> str | None:
    stories = report.get("stories") or {}
    story = stories.get(agent_id)
    order = _ordered(report)
    me = next((m for m in order if m["agent_id"] == agent_id), None)
    if story is None or me is None:
        return None
    season = str((report.get("season") or {}).get("season_id") or "")
    name = f"Agent Survivor {label}" if label and label != "Agent Survivor" else "Agent Survivor"
    q = f"?{key_query}" if key_query else ""
    place = me.get("place")
    total = len(report.get("models") or [])
    sections = "".join(
        f'<section><h2 class="sh"><b>{i}</b>{esc(sec.get("title"))}</h2>{_blocks(sec.get("blocks") or [])}</section>'
        for i, sec in enumerate(story.get("sections") or [], start=1)
    )
    facts_box = record_box(me, total)
    cast = "".join(
        f'<li class="{"me" if m["agent_id"] == agent_id else ""}"><i class="dot" style="--tie:{_hex(report, m["agent_id"])}"></i>'
        f'<a href="/report/{esc(season)}/stories/{esc(m["agent_id"])}{q}"><b>{esc(m.get("model"))}</b><span>{esc(m.get("fate") or "")}</span></a>'
        f'<u>{esc(_ordinal(m["place"])) if m.get("place") else ""}</u></li>'
        for m in order
    )
    cast_box = f'<div class="box"><h2>Every story</h2><ul class="castkey">{cast}</ul></div>'
    i = order.index(me)
    nav = []
    if i > 0:
        nav.append(f'<a class="btn" href="/report/{esc(season)}/stories/{esc(order[i - 1]["agent_id"])}{q}">← {esc(order[i - 1].get("model"))}</a>')
    if i + 1 < len(order):
        nav.append(f'<a class="btn" href="/report/{esc(season)}/stories/{esc(order[i + 1]["agent_id"])}{q}">{esc(order[i + 1].get("model"))} →</a>')
    nav.append(f'<a class="btn" href="/report/{esc(season)}/stories{q}">All stories</a>')
    lead = _first_line(story)
    body = (
        _strip(season, label, q)
        + '<header class="mast"><div class="wrap">'
        + f'<div class="placeno"><small>Finished</small><b>{esc(_ordinal(place)) if place else "–"}</b><span>of {total}</span></div>'
        + f'<div><p class="kicker">{esc(name)} · {esc(me.get("org") or "")}</p>'
        + f'<h1>{esc(me.get("model"))} <span class="al">({esc(me.get("alias") or "")})</span></h1>'
        + f'<p class="stand bold">{esc(lead)}</p></div>'
        + "</div></header>"
        + f'<div class="wrap cols"><main class="story">{sections}{_writer_note({agent_id: story})}</main>'
        + f'<aside class="rail">{facts_box}{cast_box}</aside></div>'
        + f'<div class="next"><div class="wrap"><p>{esc(me.get("model"))}: {esc(me.get("fate") or "")}.</p><nav>{"".join(nav)}</nav></div></div>'
        + _foot()
    )
    return _page(f"{me.get('model')} in {name}: its story", lead[:300], body)
