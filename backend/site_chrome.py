"""The site's header and footer for the pages the server renders.

The report, the day pages, the stories, the season teaser, the Index and the
small message pages all carry the same bar and footer as the Next pages
(frontend/src/app/site-nav.tsx). The CSS is one file, frontend/src/app/chrome.css,
read here once and inlined, because these pages allow inline styles only.

MENU is the site's menu after the season link. site-nav.tsx carries the same
list; backend/tests/test_site_chrome.py fails when the two differ.
"""

from __future__ import annotations

import html
from functools import lru_cache
from pathlib import Path
from typing import Any

CHROME_FILE = Path(__file__).resolve().parent.parent / "frontend" / "src" / "app" / "chrome.css"
FONTS_FILE = CHROME_FILE.with_name("fonts.css")

# after the season link: where a visitor goes next, most used first
MENU: tuple[tuple[str, str], ...] = (
    ("/watch", "Watch"),
    ("/history", "Past seasons"),
    ("/index", "The Index"),
    ("/methodology", "How it works"),
)
FOOT_MENU: tuple[tuple[str, str], ...] = MENU + (("/privacy", "Privacy"),)
# the season link when no season is on air: /report opens the newest public season
LATEST = ("/report", "Latest season")
FOOT_NOTE = ("Every line is a live model call; nothing is scripted. The pictures are illustrations by an image model. "
             "Logos belong to their owners. Agent Survivor is not affiliated with any lab.")


def esc(text: Any) -> str:
    return html.escape("" if text is None else str(text), quote=True)


@lru_cache(maxsize=1)
def chrome_css() -> str:
    try:
        return CHROME_FILE.read_text()
    except OSError:
        return ""


@lru_cache(maxsize=1)
def fonts_css() -> str:
    try:
        return FONTS_FILE.read_text()
    except OSError:
        return ""


def season_link() -> tuple[str, str, bool]:
    """(href, label, on air) for the menu's first item: the season on air, else the newest."""
    try:
        from . import airing

        rec = airing.active()
    except Exception:  # the bar must never break a page
        rec = None
    if rec and rec.get("season"):
        return f"/report/{rec['season']}", str(rec.get("label") or "This season"), True
    return LATEST[0], LATEST[1], False


def strip(current: str | None = None, season: tuple[str, str] | None = None) -> str:
    """The bar. `current` is the menu path this page belongs to (aria-current);
    `season` overrides the first item (a page of one season links that season)."""
    href, label, on_air = season_link()
    if season is not None:
        on_air = on_air and season[0].split("?", 1)[0] == href
        href, label = season
    items = [(href, label, on_air)] + [(h, t, False) for h, t in MENU]
    links = "".join(
        f'<a href="{esc(h)}"' + (' class="as-air"' if air else "") + (' aria-current="page"' if current and h == current else "") + f">{esc(t)}</a>"
        for h, t, air in items
    )
    return ('<header class="as-strip"><div class="as-strip-in"><a class="as-brand" href="/"><i aria-hidden="true"></i>Agent Survivor</a>'
            f'<nav class="as-menu" aria-label="Site">{links}</nav></div></header>')


def foot(note: str | None = None) -> str:
    links = "".join(f'<a href="{esc(h)}">{esc(t)}</a>' for h, t in FOOT_MENU)
    extra = f"<p>{esc(note)}</p>" if note else ""
    return (f'<footer class="as-foot"><div class="as-foot-in"><nav aria-label="More">{links}</nav>{extra}'
            f"<p>{esc(FOOT_NOTE)}</p></div></footer>")


def style() -> str:
    """Fonts and the bar's CSS, for a page's <style> element."""
    return fonts_css() + "\n" + chrome_css()
