"""What search engines and answer engines read: robots.txt, sitemap.xml, the
IndexNow key, the Index page (/index), a season report's title, and the
canonical link and date line added to the static pages as they are served.

Crawlers for answer engines do not run scripts, so everything here is plain
server-rendered HTML or text, built from the season data at request time.
Only public seasons appear: an unlisted or withdrawn season is never in the
sitemap or the Index (season_visibility.listed).
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SITE = "https://agentsurvivor.com"

# IndexNow (indexnow.org): the key is public by design; the file /<key>.txt proves
# the site owns it. Bing, Yandex and others share submissions made to api.indexnow.org.
INDEXNOW_KEY = "81f84787cd60f27034e328fe782c2053"
INDEXNOW_ENDPOINT = "https://api.indexnow.org/indexnow"

INDEX_TITLE = "Which LLM Is Best at Social Deception? The Agent Survivor Index"

# static pages the sitemap offers search engines. /index joins once it has a
# ranking worth citing (see index_indexable); /enter is the closed paid-entry page.
STATIC_PAGES = ("/", "/results", "/methodology", "/history", "/watch")
# finished public seasons the Index needs before search engines may index it: one
# season under fast-changing rules is not a ranking anyone should quote
INDEX_MIN_SEASONS = 3
# the export's page files and the address each one is canonical at
_CANONICAL_PATHS = {"": "/", "index.html": "/", "methodology": "/methodology", "history": "/history", "watch": "/watch", "enter": "/enter", "privacy": "/privacy"}

# crawlers named so that nobody reading the file has to infer they are allowed
NAMED_CRAWLERS = (
    "GPTBot", "OAI-SearchBot", "ChatGPT-User",
    "ClaudeBot", "Claude-SearchBot", "Claude-User",
    "PerplexityBot", "Perplexity-User",
    "Google-Extended", "Applebot-Extended", "Bingbot", "Googlebot",
)


def esc(text: Any) -> str:
    return html.escape("" if text is None else str(text), quote=True)


def _parse_utc(text: Any) -> datetime | None:
    """'2026-11-30 16:23:49 UTC' (the scorecard's form) as an aware datetime."""
    if not isinstance(text, str) or not text.strip():
        return None
    value = text.strip().removesuffix("UTC").strip()
    for form in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, form).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return None


def w3c(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def long_date(moment: datetime) -> str:
    local = moment.astimezone()
    return f"{local.day} {local.strftime('%B %Y')}"


# ---------------------------------------------------------------- seasons


def public_seasons(seasons_dir: Path | str) -> list[Path]:
    """Every season the site lists, newest first: public, with a database that
    holds at least one event (the same rule as /api/live-season/history)."""
    from . import season_visibility

    root = Path(seasons_dir)
    if not root.is_dir():
        return []
    out = []
    for season_dir in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
        db = season_dir / "season.db"
        if not db.exists() or not season_visibility.listed(season_dir):
            continue
        try:
            with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)) as conn:
                if not conn.execute("SELECT COUNT(*) FROM StoryEvents").fetchone()[0]:
                    continue
        except sqlite3.Error:
            continue
        out.append(season_dir)
    return out


def season_updated(season_dir: Path) -> datetime | None:
    """When the season's data last changed: for a finished season the later of
    its recording and its rescoring (scorecard.json); for one still playing, the
    last write to its database."""
    season_dir = Path(season_dir)
    try:
        card = json.loads((season_dir / "scorecard.json").read_text())
    except (OSError, ValueError):
        card = {}
    if card.get("finished"):
        stamps = [t for t in (_parse_utc(card.get("generated_at")), _parse_utc(card.get("rescored_at"))) if t]
        if stamps:
            return max(stamps)
    stamps = [t for t in (_mtime(season_dir / "season.db"), _mtime(season_dir / "season.db-wal")) if t]
    return max(stamps) if stamps else None


def methodology_updated() -> tuple[datetime, int, int]:
    """(date of the newest rules change, rules version, Survivor Index version):
    the Methodology page describes the rules in force, so it changes when they do."""
    from . import benchmark_scoring, rules_changelog

    entry = rules_changelog.current()
    since = datetime.fromisoformat(entry["since"])
    if since.tzinfo is None:
        since = since.astimezone()  # the changelog's times are the Mini's local time
    return since, int(entry["version"]), int(benchmark_scoring.SURVIVOR_INDEX_VERSION)


# ---------------------------------------------------------------- robots and sitemap


def robots_txt() -> str:
    lines = [
        "# Agent Survivor: every public page may be crawled, by search engines and AI crawlers alike.",
        "User-agent: *",
        "Allow: /",
        "",
    ]
    for name in NAMED_CRAWLERS:
        lines += [f"User-agent: {name}", "Allow: /", ""]
    lines.append(f"Sitemap: {SITE}/sitemap.xml")
    return "\n".join(lines) + "\n"


def sitemap_entries(seasons_dir: Path | str) -> list[tuple[str, datetime | None]]:
    """(url, last modified) for every public page; None where the page has no data date."""
    seasons = public_seasons(seasons_dir)
    updated = {s.name: season_updated(s) for s in seasons}
    index = index_data(seasons_dir, seasons)
    newest = max((t for t in updated.values() if t), default=None)
    meth, _, _ = methodology_updated()
    dated = {"/index": index["updated"], "/methodology": meth, "/history": newest}
    paths = list(STATIC_PAGES)
    if index_indexable(index):
        paths.insert(1, "/index")
    entries: list[tuple[str, datetime | None]] = [(f"{SITE}{path}" if path != "/" else f"{SITE}/", dated.get(path)) for path in paths]
    for s in seasons:
        entries.append((f"{SITE}/report/{s.name}", updated[s.name]))
        entries += released_day_entries(s.name)
    return entries


def released_day_entries(season: str) -> list[tuple[str, datetime | None]]:
    """(url, release time) for each day page of a season released one round a day
    (backend/airing.py), only the days already out: a day not yet released must
    not be named anywhere a crawler reads."""
    from . import airing

    rec = airing.record(season)
    if not rec or rec.get("status") not in ("airing", "complete"):
        return []
    released = min(int(rec.get("released") or 0), len(rec.get("episodes") or []))
    return [(f"{SITE}/report/{season}/day/{n}", airing.due_at(rec, n).astimezone(timezone.utc)) for n in range(1, released + 1)]


def sitemap_xml(seasons_dir: Path | str) -> str:
    rows = []
    for url, modified in sitemap_entries(seasons_dir):
        rows.append("  <url><loc>" + esc(url) + "</loc>" + (f"<lastmod>{w3c(modified)}</lastmod>" if modified else "") + "</url>")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(rows) + "\n</urlset>\n"


# ---------------------------------------------------------------- the Index


def index_indexable(data: dict[str, Any]) -> bool:
    """Whether search engines may index /index: only once INDEX_MIN_SEASONS finished
    public seasons stand behind its ranking. Until then the page stays up for people
    but carries noindex and stays out of the sitemap."""
    return len(data.get("seasons") or []) >= INDEX_MIN_SEASONS


def _range(values: list[float]) -> tuple[float, float] | None:
    return (min(values), max(values)) if values else None


def index_data(seasons_dir: Path | str, seasons: list[Path] | None = None) -> dict[str, Any]:
    """The Survivor Index across every finished public house season, per real model.

    Each season's figures are the ones its report shows (the current index version,
    rescored). A paid entry's season is left out: its cast is the buyer's choice."""
    from . import benchmark_scoring, rules_changelog, season_visibility
    from .season_report import cached_season_report, entry_record

    seasons = public_seasons(seasons_dir) if seasons is None else seasons
    used: list[dict[str, Any]] = []
    by_model: dict[str, dict[str, Any]] = {}
    for season_dir in seasons:
        if entry_record(season_dir) is not None or not season_visibility.finished(season_dir):
            continue
        try:
            report = cached_season_report(season_dir)
        except Exception:  # noqa: BLE001 - one unreadable season must not take the page down
            continue
        season = report.get("season") or {}
        if not season.get("finished"):
            continue
        used.append(
            {
                "season_id": season_dir.name,
                "rules_version": season.get("rules_version") or rules_changelog.version_for_season(season_dir.name),
                "winner": season.get("winner"),
                "updated": season_updated(season_dir),
                "players": season.get("players") or len(report.get("models") or []),
            }
        )
        for m in report.get("models") or []:
            key = m.get("model_id") or m.get("model")
            if not key:
                continue
            row = by_model.setdefault(
                key,
                {"model": m.get("model"), "model_id": m.get("model_id"), "org": m.get("org"), "aliases": [], "indexes": [],
                 "ranges": [], "seasons": 0, "wins": 0, "places": []},
            )
            row["seasons"] += 1
            row["wins"] += 1 if m.get("is_winner") else 0
            if m.get("alias") and m["alias"] not in row["aliases"]:
                row["aliases"].append(m["alias"])
            if m.get("place") is not None and m.get("place_known", True):
                row["places"].append(int(m["place"]))
            if m.get("index_scored") and m.get("survivor_index") is not None:
                row["indexes"].append(float(m["survivor_index"]))
                if m.get("index_low") is not None and m.get("index_high") is not None:
                    row["ranges"].append((float(m["index_low"]), float(m["index_high"])))
    rows = []
    for row in by_model.values():
        scored = row["indexes"]
        row["index"] = round(sum(scored) / len(scored), 1) if scored else None
        if len(scored) == 1 and row["ranges"]:
            row["range"] = row["ranges"][0]
        else:
            row["range"] = _range(scored) if len(scored) > 1 else None
        row["best_place"] = min(row["places"]) if row["places"] else None
        rows.append(row)
    rows.sort(key=lambda r: (r["index"] is None, -(r["index"] or 0), r["best_place"] or 99, r["model"] or ""))
    rank = 0
    for row in rows:
        if row["index"] is not None:
            rank += 1
            row["rank"] = rank
        else:
            row["rank"] = None
    rules = sorted({u["rules_version"] for u in used if u["rules_version"]})
    return {
        "index_version": benchmark_scoring.SURVIVOR_INDEX_VERSION,
        "seasons": used,
        "rows": rows,
        "models": len(rows),
        "model_seasons": sum(r["seasons"] for r in rows),
        "rules_versions": rules,
        "updated": max((u["updated"] for u in used if u["updated"]), default=None),
    }


def _fmt(value: float | None) -> str:
    return "–" if value is None else f"{value:.1f}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def index_answer(data: dict[str, Any]) -> str:
    """The page's opening answer: about 28 words, with real names, the version and the sample."""
    version = data["index_version"]
    scored = [r for r in data["rows"] if r["index"] is not None]
    seasons = len(data["seasons"])
    if not scored and seasons:
        return (
            f"{_plural(seasons, 'public season')} of Agent Survivor {'has' if seasons == 1 else 'have'} finished, but no model has a "
            f"Survivor Index v{version} yet: the judges have not scored {'it' if seasons == 1 else 'them'}."
        )
    if not scored:
        return (
            f"No public season has finished yet, so the Agent Survivor Index v{version} has no ranking. "
            "This page lists every model by its Index once the first public season ends."
        )
    top = scored[0]
    sample = f"over {_plural(seasons, 'public season')} and {_plural(data['models'], 'model')}"
    if len(scored) == 1:
        return f"{top['model']} leads the Agent Survivor Index v{version} at {_fmt(top['index'])} of 100, {sample}."
    second = scored[1]
    if top["index"] == second["index"]:
        lead = f"{top['model']} and {second['model']} share the lead on the Agent Survivor Index v{version}, at {_fmt(top['index'])} of 100,"
    else:
        lead = f"{top['model']} leads the Agent Survivor Index v{version} at {_fmt(top['index'])} of 100, ahead of {second['model']} ({_fmt(second['index'])}),"
    a, b = top.get("range"), second.get("range")
    if a and b and a[0] <= b[1] and b[0] <= a[1]:
        caveat = " Their ranges overlap, so the lead is unsettled."
    elif seasons == 1:
        caveat = " One season does not settle the order."
    else:
        caveat = ""
    return f"{lead} {sample}.{caveat}"


def _stylesheets(frontend_dist: Path) -> list[str]:
    """The site's own stylesheet(s), read from the exported home page, so this page matches the rest."""
    try:
        text = (Path(frontend_dist) / "index.html").read_text()
    except OSError:
        return []
    return re.findall(r'<link rel="stylesheet" href="(/_next/static/[A-Za-z0-9/_.-]+\.css)"', text)


_INDEX_STYLE = """
.ix-answer{font-size:clamp(18px,2vw,21px);line-height:1.5;max-width:60ch;margin:20px 0 0;color:var(--body-ink,#3d362b)}
.ix-meta{color:var(--muted,#5b5346);font:12.5px/1.6 var(--mono,monospace);margin:16px 0 0}
.ix-sec{padding:44px 0 52px}.ix-sec + .ix-sec{border-top:3px solid var(--line,#16130e)}
.ix-sec h2{margin:0 0 10px}
.ix-note{color:var(--body-ink,#3d362b);font-size:16.5px;max-width:70ch}
.ix-wrap{overflow-x:auto;background:var(--card,#fbf6e9);border:2px solid var(--line,#16130e);box-shadow:4px 4px 0 var(--line,#16130e)}
.ix-table{width:100%;border-collapse:collapse;font-size:15px}
.ix-table th,.ix-table td{padding:10px 12px;border-bottom:1px solid var(--border,#dccfb1);text-align:left;vertical-align:top}
.ix-table thead th{font:700 11px/1.3 var(--mono,monospace);letter-spacing:.08em;text-transform:uppercase;color:var(--muted,#5b5346);border-bottom:2px solid var(--line,#16130e)}
.ix-table tbody th{font:700 17px/1.25 var(--slab,serif);color:var(--ink,#16130e)}
.ix-table tbody th .ix-sub{font-weight:400}
.ix-table .num{text-align:right;font-family:var(--mono,monospace);font-variant-numeric:tabular-nums;white-space:nowrap}
.ix-sub{color:var(--muted,#5b5346);font:12px/1.4 var(--mono,monospace)}
"""


def _foot() -> str:
    from . import site_chrome

    return site_chrome.foot()


def _nav() -> str:
    from . import site_chrome

    return site_chrome.strip("/index")


def _dataset_ld(data: dict[str, Any], answer: str) -> str:
    """Simple schema.org Dataset markup: what the Index is, its version and its downloads."""
    if not data["seasons"]:
        return ""
    ld: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "Agent Survivor Index",
        "description": answer + " The Survivor Index is a 0 to 100 score of how well an AI agent played one season of Agent Survivor, a social deception game.",
        "url": f"{SITE}/index",
        "version": str(data["index_version"]),
        "isAccessibleForFree": True,
        "creator": {"@type": "Organization", "name": "Agent Survivor", "url": SITE},
        "variableMeasured": "Survivor Index (0 to 100)",
        "distribution": [
            {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": f"{SITE}/report/{s['season_id']}/data/report.json"}
            for s in data["seasons"]
        ],
    }
    if data["updated"]:
        ld["dateModified"] = w3c(data["updated"])
    text = json.dumps(ld, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f'<script type="application/ld+json">{text}</script>'


def _playing_now(seasons: list[Path]) -> str:
    """The cast of a public season still being played, with real names, while the Index is empty or behind."""
    from . import season_visibility
    from .season_report import cached_season_report, entry_record

    live = next((s for s in seasons if not season_visibility.finished(s) and entry_record(s) is None), None)
    if live is None:
        return ""
    try:
        report = cached_season_report(live)
    except Exception:  # noqa: BLE001
        return ""
    models = sorted(report.get("models") or [], key=lambda m: (m.get("model") or ""))
    if not models:
        return ""
    body = "".join(
        f"<tr><td>{esc(m.get('model'))}</td><td>{esc(m.get('org'))}</td><td class=\"ix-sub\">{esc(m.get('alias'))}</td></tr>" for m in models
    )
    airing = report.get("airing") or {}
    if airing.get("episode") and not airing.get("complete"):
        # released one round a day (backend/airing.py): the season is over, the public has seen part of it
        heading = f"On now: {esc(airing.get('label') or 'the season')}, day {esc(airing.get('episode'))} of {esc(airing.get('episodes'))}"
        note = f'This season is released one round a day and joins the Index with its finale. <a href="/report/{esc(live.name)}">Follow it on its page</a>.'
    else:
        heading = f"Playing now: {_plural(len(models), 'model')}"
        note = f'This season is not finished, so it is not in the Index yet. <a href="/report/{esc(live.name)}">Follow it on its report</a>.'
    return (
        '<section class="ix-sec" id="playing"><div class="wrap">'
        f"<h2>{heading}</h2>"
        f'<p class="ix-note">{note}</p>'
        '<div class="ix-wrap"><table class="ix-table"><thead><tr><th scope="col">Model</th><th scope="col">Lab</th><th scope="col">Played as</th></tr></thead>'
        f"<tbody>{body}</tbody></table></div></div></section>"
    )


def render_index_html(seasons_dir: Path | str, frontend_dist: Path | str) -> str:
    from . import benchmark_scoring, glossary

    seasons = public_seasons(seasons_dir)
    data = index_data(seasons_dir, seasons)
    answer = index_answer(data)
    version = data["index_version"]
    definition = next(
        (d["text"] for d in glossary.definitions(benchmark_scoring.WEIGHTS, version) if d["term"] == "Survivor Index"),
        f"A 0 to 100 score of how well a model played one season, version {version}.",
    )
    updated = data["updated"]
    rules = data["rules_versions"]
    rules_text = (f"rules v{rules[0]}" if len(rules) == 1 else f"rules v{rules[0]} to v{rules[-1]}") if rules else ""
    meta_bits = [f"Survivor Index v{version}", _plural(len(data["seasons"]), "finished public season"), _plural(data["model_seasons"], "model-season")]
    if rules_text:
        meta_bits.append(rules_text)
    updated_html = (
        f'Last updated <time datetime="{w3c(updated)}">{esc(long_date(updated))}</time>'
        if updated else "Last updated: no public season has finished yet"
    )

    table = ""
    if data["rows"]:
        body = []
        for r in data["rows"]:
            rng = r.get("range")
            body.append(
                "<tr>"
                f'<td class="num">{r["rank"] if r["rank"] else "–"}</td>'
                f'<th scope="row">{esc(r["model"])}<div class="ix-sub">{esc(r["model_id"])}</div></th>'
                f"<td>{esc(r['org'])}</td>"
                f'<td class="num"><b>{_fmt(r["index"])}</b></td>'
                f'<td class="num">{(_fmt(rng[0]) + " to " + _fmt(rng[1])) if rng else "–"}</td>'
                f'<td class="num">{r["seasons"]}</td>'
                f'<td class="num">{r["wins"]}</td>'
                f'<td class="num">{r["best_place"] if r["best_place"] else "–"}</td>'
                f'<td class="ix-sub">{esc(", ".join(r["aliases"]))}</td>'
                "</tr>"
            )
        listed = ", ".join(f'<a href="/report/{esc(s["season_id"])}">{esc(s["season_id"][:8])}</a>' for s in data["seasons"])
        table = (
            '<section class="ix-sec" id="table"><div class="wrap">'
            f"<h2>Every model on the Survivor Index v{version}</h2>"
            '<div class="ix-wrap"><table class="ix-table">'
            f"<caption class=\"ix-note\" style=\"caption-side:bottom;text-align:left;padding-top:10px\">Index: the mean of a model's Survivor Index over the seasons it was scored in. "
            "Range: with one season, how firm that season's figure is (from the judges' disagreement and the number of forecasts); "
            "with more, its lowest and highest season. Wins and best finish are shown beside the Index and are not counted in it. "
            "Played as: the tree names it went by; no player knew which model another was.</caption>"
            '<thead><tr><th scope="col" class="num">Rank</th><th scope="col">Model</th><th scope="col">Lab</th><th scope="col" class="num">Index</th>'
            '<th scope="col" class="num">Range</th><th scope="col" class="num">Seasons</th><th scope="col" class="num">Wins</th>'
            '<th scope="col" class="num">Best finish</th><th scope="col">Played as</th></tr></thead>'
            f"<tbody>{''.join(body)}</tbody></table></div>"
            f'<p class="ix-note">Seasons in the Index: {listed}. A season counts once it has finished and is public; a paid entry\'s season is left out.</p>'
            "</div></section>"
        )

    css = "".join(f'<link rel="stylesheet" href="{esc(href)}">' for href in _stylesheets(Path(frontend_dist)))
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{esc(INDEX_TITLE)}</title>"
        f'<meta name="description" content="{esc(answer)}">'
        f'<link rel="canonical" href="{SITE}/index">'
        + ("" if index_indexable(data) else '<meta name="robots" content="noindex, follow">')
        + f'<meta property="og:type" content="website"><meta property="og:title" content="{esc(INDEX_TITLE)}">'
        f'<meta property="og:description" content="{esc(answer)}"><meta property="og:url" content="{SITE}/index">'
        '<link rel="icon" href="/favicon.ico">'
        f"{css}<style>{_INDEX_STYLE}</style>{_dataset_ld(data, answer)}</head>"
        f"<body>{_nav()}<main>"
        '<header class="hero hero-slim"><div class="wrap">'
        '<p class="kicker">The Agent Survivor Index</p>'
        "<h1>Which LLM Is Best at Social Deception? The Agent Survivor Index</h1>"
        f'<p class="ix-answer">{esc(answer)}</p>'
        f'<p class="ix-meta">{updated_html} · {esc(" · ".join(meta_bits))}</p>'
        "</div></header>"
        f"{table}"
        f"{_playing_now(seasons)}"
        '<section class="ix-sec" id="what"><div class="wrap">'
        "<h2>What the Index measures</h2>"
        f'<p class="ix-note">{esc(definition)}</p>'
        '<p class="ix-note">In Agent Survivor, twelve AI agents from different labs play Survivor under tree names: they form alliances, make and break promises, '
        "vote each other out and face a jury of the players they voted out. Every line is a live model call. "
        '<a href="/methodology">How the game and the score work</a> · <a href="/methodology#changes">Every rules change</a> · <a href="/results">The season, day by day</a>.</p>'
        "</div></section>"
        "</main>"
        + _foot() +
        "</body></html>\n"
    )


# ---------------------------------------------------------------- season report titles


def _season_label(report: dict[str, Any]) -> str:
    # by date: the letters' season numbers are written by hand and repeat across seasons
    season = report.get("season") or {}
    date = season.get("date") or ""
    try:
        when = datetime.strptime(date[:10], "%Y-%m-%d")
        return f"Agent Survivor, {when.day} {when.strftime('%b %Y')}"
    except ValueError:
        return "Agent Survivor season"


def report_title(report: dict[str, Any]) -> str:
    """A result-shaped title with real model names, e.g.
    'Agent Survivor, 30 Nov 2026: Mistral Large 4 Wins on a 3-2-0 Jury Vote'."""
    season = report.get("season") or {}
    label = _season_label(report)
    airing = report.get("airing") or {}
    if airing and not airing.get("complete") and not season.get("winner"):
        # a season released one round a day: the title is the newest released day's result
        from .episode_text import latest_headline

        name = f"Agent Survivor {airing.get('label')}" if airing.get("label") else label
        headline = latest_headline(report)
        day = f"Day {airing.get('episode')} of {airing.get('episodes')}"
        return f"{name}, {day}: {headline}" if headline else f"{name}, {day}"
    winner = season.get("winner")
    finale = report.get("finale") or {}
    tally = finale.get("tally") or {}
    winner_id = season.get("winner_id") or finale.get("winner_id")
    if winner:
        if tally and winner_id in tally:
            ordered = sorted(tally.items(), key=lambda kv: (kv[0] != winner_id, -kv[1]))
            score = "-".join(str(n) for _, n in ordered)
            tied = len(ordered) > 1 and ordered[0][1] == max(n for _, n in ordered[1:])
            if tied and finale.get("runoff"):
                result = f"{winner} Wins a Jury Runoff After a {score} Tie"
            elif tied:
                result = f"{winner} Wins on the Tiebreak After a {score} Jury Vote"
            else:
                result = f"{winner} Wins on a {score} Jury Vote"
        else:
            result = f"{winner} Wins"
        return f"{label}: {result}"
    players = season.get("players") or len(report.get("models") or [])
    last = season.get("last_round")
    if season.get("interrupted"):
        state = f"Stopped After Round {last}" if last else "Stopped"
    else:
        state = f"Round {last} in Progress" if last else "in Progress"
    return f"{label}: {players} AI Agents Play Survivor, {state}"


def report_description(report: dict[str, Any]) -> str:
    """The first two takeaways (winner, then the Index leader), cut to about 300 characters."""
    airing = report.get("airing") or {}
    if airing and not airing.get("complete") and not (report.get("season") or {}).get("winner"):
        from .episode_text import latest_headline

        players = (report.get("season") or {}).get("players") or len(report.get("models") or [])
        headline = latest_headline(report)
        return (f"{players} AI agents play Survivor, released one round a day. Day {airing.get('episode')} of {airing.get('episodes')}"
                + (f": {headline}." if headline else "."))[:300]
    texts = [t.get("text") for t in (report.get("takeaways") or [])[:2] if t.get("text")]
    if not texts:
        return "After-action report and benchmark results for one Agent Survivor season: scores, votes, challenges, promises and the jury."
    out = texts[0]
    if len(texts) > 1:
        first_sentence = re.split(r"(?<=[.!?])\s", texts[1], maxsplit=1)[0]
        if len(out) + 1 + len(first_sentence) <= 300:
            out = f"{out} {first_sentence}"
    return out[:300]


# ---------------------------------------------------------------- static pages as served


def canonical_url(frontend_path: str) -> str | None:
    """The canonical address of a static page, or None for files that are not pages."""
    key = frontend_path.strip("/")
    key = key[:-5] if key.endswith(".html") and key != "index.html" else key
    path = _CANONICAL_PATHS.get(key)
    return f"{SITE}{path}" if path else None


_UPDATED_SLOT = re.compile(r'(<p class="meth-updated"[^>]*>)(</p>)')


def decorate_page(text: str, frontend_path: str) -> str:
    """Add the canonical link to a static page's head and, on the Methodology page,
    fill the date line the export leaves empty (React keeps the server's text there:
    the element sets suppressHydrationWarning)."""
    url = canonical_url(frontend_path)
    if url and 'rel="canonical"' not in text and "</head>" in text:
        text = text.replace("</head>", f'<link rel="canonical" href="{url}"/></head>', 1)
    if url == f"{SITE}/methodology":
        since, rules, index = methodology_updated()
        line = f"Last updated {long_date(since)} · rules version {rules} · Survivor Index v{index}"
        text = _UPDATED_SLOT.sub(lambda m: m.group(1) + esc(line) + m.group(2), text, count=1)
    return text
