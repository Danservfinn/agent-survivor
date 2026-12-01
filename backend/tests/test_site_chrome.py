"""The site's bar and footer are one design on every page: the Next pages
(frontend/src/app/site-nav.tsx) and the server-rendered ones (backend/site_chrome.py)
carry the same menu, and the server pages inline the same CSS file."""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

from backend import season_teaser, site_chrome

NAV_TSX = Path(__file__).resolve().parents[2] / "frontend" / "src" / "app" / "site-nav.tsx"


def tsx_menu() -> list[tuple[str, str]]:
    text = NAV_TSX.read_text()
    block = re.search(r"const MENU: \[string, string\]\[\] = \[(.*?)\];", text, re.S)
    assert block, "MENU not found in site-nav.tsx"
    return re.findall(r'\["(/[^"]*)", "([^"]+)"\]', block.group(1))


class MenuTest(unittest.TestCase):
    def test_next_and_server_menus_agree(self) -> None:
        self.assertEqual(tsx_menu(), list(site_chrome.MENU))

    def test_latest_season_fallback_agrees(self) -> None:
        text = NAV_TSX.read_text()
        self.assertIn(f'href: "{site_chrome.LATEST[0]}", label: "{site_chrome.LATEST[1]}"', text)

    def test_css_is_found_and_inlined(self) -> None:
        self.assertIn(".as-strip", site_chrome.chrome_css())
        self.assertIn("Zilla Slab", site_chrome.fonts_css())
        self.assertIn(".as-strip", site_chrome.style())


class StripTest(unittest.TestCase):
    def test_on_air_season_leads_the_menu(self) -> None:
        rec = {"season": "20261130-153509-top_tier_openrouter", "label": "Season 1", "status": "airing"}
        with mock.patch("backend.airing.active", return_value=rec):
            bar = site_chrome.strip("/index")
        self.assertIn('<a href="/report/20261130-153509-top_tier_openrouter" class="as-air">Season 1</a>', bar)
        self.assertIn('<a href="/index" aria-current="page">The Index</a>', bar)
        for href, label in site_chrome.MENU:
            self.assertIn(f'href="{href}"', bar)
            self.assertIn(f">{label}</a>", bar)

    def test_no_season_on_air_links_the_newest(self) -> None:
        with mock.patch("backend.airing.active", return_value=None):
            bar = site_chrome.strip()
        self.assertIn('<a href="/report">Latest season</a>', bar)
        self.assertNotIn("aria-current", bar)

    def test_a_season_page_links_itself_with_its_key(self) -> None:
        rec = {"season": "s1", "label": "Season 1"}
        with mock.patch("backend.airing.active", return_value=rec):
            bar = site_chrome.strip("/report/s1", ("/report/s1?k=abc", "Season 1"))
        self.assertIn('<a href="/report/s1?k=abc" class="as-air">Season 1</a>', bar)

    def test_labels_are_escaped(self) -> None:
        with mock.patch("backend.airing.active", return_value={"season": "s", "label": "<b>x</b>"}):
            self.assertIn("&lt;b&gt;x&lt;/b&gt;", site_chrome.strip())

    def test_a_broken_airing_record_never_breaks_a_page(self) -> None:
        with mock.patch("backend.airing.active", side_effect=OSError("vault gone")):
            self.assertIn("Latest season", site_chrome.strip())

    def test_foot_carries_the_menu_and_privacy(self) -> None:
        foot = site_chrome.foot("A note.")
        for href, _ in site_chrome.FOOT_MENU:
            self.assertIn(f'href="{href}"', foot)
        self.assertIn("<p>A note.</p>", foot)


class PagesTest(unittest.TestCase):
    def test_message_page_has_bar_and_foot(self) -> None:
        with mock.patch("backend.airing.active", return_value=None):
            page = season_teaser.message_page("Title", "Text", link=("/report", "Go"))
        self.assertIn('class="as-strip"', page)
        self.assertIn('class="as-foot"', page)
        self.assertIn(".as-strip", page)


if __name__ == "__main__":
    unittest.main()
