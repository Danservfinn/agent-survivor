"""scripts/airing_watch.py: the noon check that tells Danny whether a day went out."""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location("airing_watch", Path(__file__).resolve().parents[2] / "scripts" / "airing_watch.py")
watch = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(watch)  # type: ignore[union-attr]

S = "20261130-153509-top_tier_openrouter"
NOON_DAY1 = datetime(2026, 12, 2, 17, 3, tzinfo=timezone.utc)  # 12:03 ET


def _rec(released: int, mailed: int, hold: bool = False) -> dict:
    return {"season": S, "label": "Season 1", "status": "airing", "start_date": "2026-12-02", "time": "12:00",
            "tz": "America/New_York", "every_days": 1, "episodes": [{"episode": n} for n in range(1, 11)],
            "released": released, "mailed": mailed, "hold": hold}


def _day_page(day: int) -> str:
    return (f'<meta property="og:title" content="Agent Survivor Season 1, Day {day} of 10: It begins.">'
            '<meta property="og:image" content="https://agentsurvivor.com/season-teaser.jpg">')


class AiringWatchTest(unittest.TestCase):
    owned = True

    def run_check(self, rec: dict, pages: dict[int, tuple[int, str]], sends: dict | None = None, alerts: list[str] | None = None):
        def fetch(path: str):
            return pages[int(path.rsplit("/", 1)[1])]
        with mock.patch.object(watch, "fetch", fetch), mock.patch.object(watch, "sends_for", lambda s, d: sends or {}), \
                mock.patch.object(watch.subscribers, "stats", lambda: {"confirmed": 3, "pending": 1}), \
                mock.patch.object(watch.airing, "owns_here", lambda r: self.owned):
            return watch.check(rec, NOON_DAY1, alerts=alerts or [])

    def test_a_good_day_has_no_problems(self) -> None:
        problems, facts = self.run_check(_rec(1, 1), {1: (200, _day_page(1)), 2: (303, "")}, {"sent": 3})
        self.assertEqual(problems, [])
        self.assertIn("day 1 of 10 is released", facts)
        self.assertTrue(any("3 sent" in f for f in facts))
        self.assertIn("all good", watch.message(_rec(1, 1), problems, facts, NOON_DAY1))

    def test_a_missed_release_is_a_problem(self) -> None:
        problems, _ = self.run_check(_rec(0, 0), {1: (303, ""), 2: (303, "")})
        self.assertTrue(any("day 1 is due but only 0" in p for p in problems), problems)
        self.assertTrue(any("public day 1 page answers 303" in p for p in problems), problems)
        self.assertIn("PROBLEM", watch.message(_rec(0, 0), problems, [], NOON_DAY1))

    def test_tomorrow_public_is_flagged_as_a_spoiler(self) -> None:
        problems, _ = self.run_check(_rec(1, 1), {1: (200, _day_page(1)), 2: (200, _day_page(2))}, {"sent": 1})
        self.assertTrue(any("TOMORROW" in p for p in problems), problems)

    def test_an_unsent_email_and_a_card_that_gives_the_result_are_flagged(self) -> None:
        spoiled = '<meta property="og:title" content="Season 1, Day 1 of 10: X is voted out"><meta property="og:image" content="https://a/scene-round-1.jpg">'
        problems, _ = self.run_check(_rec(1, 0), {1: (200, spoiled), 2: (303, "")}, {"failed": 2})
        text = " ".join(problems)
        self.assertIn("not marked sent", text)
        self.assertIn("not the teaser picture", text)
        self.assertIn("2 day 1 emails failed", text)

    def test_hold_and_site_alerts_are_reported(self) -> None:
        problems, _ = self.run_check(_rec(1, 1, hold=True), {1: (200, _day_page(1)), 2: (303, "")}, {"sent": 1}, ["release failed: OSError"])
        self.assertTrue(any("ON HOLD" in p for p in problems))
        self.assertTrue(any("release failed" in p for p in problems))

    def test_the_text_is_escaped_for_the_alert_commands_curl_config(self) -> None:
        self.assertEqual(watch.for_alert_cmd('card "x"\nnext \\ line'), 'card \\"x\\"\\nnext \\\\ line')
        self.assertNotIn("\n", watch.for_alert_cmd("a\nb"))

    def test_a_mini_that_does_not_own_the_airing_is_flagged_before_noon(self) -> None:
        self.owned = False
        early = _rec(0, 0)
        with mock.patch.object(watch.airing, "owns_here", lambda r: False):
            problems, _ = watch.check(early, datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc), alerts=[])
        self.assertTrue(any("does NOT own the airing" in p for p in problems), problems)

    def test_new_alerts_reads_only_lines_added_since_last_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log, state = Path(tmp) / "alerts.log", Path(tmp) / "seen"
            log.write_text("old\n")
            self.assertEqual(watch.new_alerts(state, log), ["old"])
            log.write_text("old\nnew one\n")
            self.assertEqual(watch.new_alerts(state, log), ["new one"])
            self.assertEqual(watch.new_alerts(state, log), [])


if __name__ == "__main__":
    unittest.main()
