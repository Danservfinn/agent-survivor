"""Results: the season on air, day by day (backend/results_page.py, /results)."""

from __future__ import annotations

import unittest
from unittest import mock

from backend import results_page

SITE = "https://agentsurvivor.com"


def state(released: int = 0, *, complete: bool = False, on_hold: bool = False) -> dict:
    schedule = [{"day": n, "kind": "finale" if n == 4 else "round", "at": f"2026-12-0{n + 1}T12:00-05:00"} for n in range(1, 5)]
    days = [{"day": n, "kind": schedule[n - 1]["kind"], "headline": f"Player {n} <goes> home 5-1", "url": f"/report/s1/day/{n}",
             "standfirst": f"{13 - n} players began the day.", "image": f"/report/s1/share/day-{n:02d}-lead.jpg?v=k" if n != 2 else None}
            for n in range(1, released + 1)]
    return {"ok": True, "reader": False, "numbers": [], "days": days,
            "airing": {"season": "s1", "label": "Season 1", "episode": released, "episodes": 4, "complete": complete, "on_hold": on_hold,
                       "next_at": None if complete else f"2026-12-0{released + 2}T12:00-05:00", "start_at": "2026-12-02T12:00-05:00",
                       "tz": "America/New_York", "cast": [{"name": f"P{i}"} for i in range(12)], "schedule": schedule}}


def render(st: dict) -> str:
    with mock.patch("backend.airing.active", return_value={"season": "s1", "label": "Season 1"}):
        return results_page.render(st, site=SITE)


class ResultsPageTest(unittest.TestCase):
    def test_before_day_one_it_names_the_start_and_lists_every_day_to_come(self) -> None:
        page = render(state(0))
        self.assertIn("Season 1, day by day.", page)
        self.assertIn("Day 1 is released on Wednesday 2 December at 12:00 ET.", page)
        self.assertNotIn('<ol class="days">', page)
        for tag in ("Day 01", "Day 02", "Day 03", "The finale"):
            self.assertIn(tag, page)
        self.assertIn('href="/report/s1">Follow Season 1</a>', page)

    def test_released_days_come_in_order_with_their_pages_and_pictures(self) -> None:
        page = render(state(3))
        positions = [page.index(f'id="day-{n}"') for n in (1, 2, 3)]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('href="/report/s1/day/3"', page)
        self.assertIn('src="/report/s1/share/day-03-lead.jpg?v=k"', page)
        self.assertIn('class="pic none"', page)  # day 2 has no picture
        self.assertIn("10 players began the day.", page)
        self.assertIn("Player 3 &lt;goes&gt; home 5-1.", page)  # escaped, ends as a sentence
        self.assertIn('href="#day-3">The newest day</a>', page)
        self.assertIn("3 of 4 days are out. Day 4 is released on", page)
        self.assertIn('<meta property="og:image" content="https://agentsurvivor.com/report/s1/share/day-03-lead.jpg?v=k">', page)
        # only the days not yet out are listed as still to come
        soon = page[page.index("Still to come"):]
        self.assertIn("The finale", soon)
        self.assertNotIn("Day 03", soon)

    def test_a_finished_season_points_at_the_full_report(self) -> None:
        page = render(state(4, complete=True))
        self.assertIn("The season is over", page)
        self.assertIn('href="/report/s1">The full report</a>', page)
        self.assertIn('class="day finale"', page)
        self.assertIn("Read the finale →", page)
        self.assertNotIn("Still to come", page)

    def test_a_hold_is_said_plainly(self) -> None:
        self.assertIn("The next day is on hold.", render(state(2, on_hold=True)))

    def test_no_season_on_air(self) -> None:
        page = render({"ok": True, "days": [], "airing": None})
        self.assertIn("No season is on air right now.", page)
        self.assertIn('href="/report">The newest season</a>', page)

    def test_page_carries_the_site_bar_with_results_current_and_no_script(self) -> None:
        page = render(state(1))
        self.assertIn('<a href="/results" aria-current="page">Results</a>', page)
        self.assertIn('class="as-foot"', page)
        self.assertIn('<link rel="canonical" href="https://agentsurvivor.com/results">', page)
        self.assertNotIn("<script", page)


class ResultsRouteTest(unittest.TestCase):
    def test_route_serves_the_page_with_policy_and_etag(self) -> None:
        from backend import api

        class Req:
            headers: dict = {}

        with mock.patch.object(api, "_airing_state", return_value=state(1)), mock.patch("backend.airing.active", return_value=None):
            res = api.results_page(Req())
            self.assertEqual(res.status_code, 200)
            self.assertIn("default-src 'none'", res.headers["content-security-policy"])
            self.assertEqual(res.headers["cache-control"], api.PAGE_CACHE_CONTROL)

            class Again:
                headers = {"if-none-match": res.headers["etag"]}

            self.assertEqual(api.results_page(Again()).status_code, 304)


if __name__ == "__main__":
    unittest.main()
