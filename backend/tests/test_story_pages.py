"""The agents' stories as site pages (backend/story_pages.py) and who may open them (backend/api.py)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from backend import api, story_pages


def _report() -> dict:
    story = {"writer": "anthropic/Claude Opus 5.5",
             "intro": [{"type": "p", "spans": [{"text": "Won on a jury runoff <after> a split.", "bold": True}]}],
             "sections": [{"title": "The game it played", "blocks": [{"type": "p", "spans": [{"text": "It kept its word."}]}]},
                          {"title": "How it won", "blocks": [{"type": "ol", "items": [[{"text": "Round 7.", "bold": True}, {"text": " The idol."}],
                                                                                     [{"text": "Round 8."}]]}]}]}
    other = {"writer": "anthropic/Claude Opus 5.5", "intro": [{"type": "p", "spans": [{"text": "Voted out 5-1 in round 1.", "bold": True}]}],
             "sections": []}
    return {
        "season": {"season_id": "s1"},
        "models": [
            {"agent_id": "agent-10", "model": "Model Ten", "alias": "Larch", "org": "Lab B", "place": 12, "fate": "Voted out, round 1", "votes_received": 5},
            {"agent_id": "agent-02", "model": "Model Two", "alias": "Ash", "org": "Lab A", "place": 1, "fate": "Winner", "is_winner": True,
             "votes_received": 3, "immunity_wins": 3, "jury_votes": 2, "promises_made": 21, "promises_kept": 21, "promises_broken": 0},
        ],
        "stories": {"agent-02": story, "agent-10": other},
    }


class RenderTest(unittest.TestCase):
    def test_the_index_lists_every_story_in_finishing_order_and_keeps_the_key(self):
        html = story_pages.render_index(_report(), label="Season 1", key_query="k=abc12345")
        self.assertLess(html.index("Model Two"), html.index("Model Ten"))
        self.assertIn('/report/s1/stories/agent-02?k=abc12345', html)
        self.assertIn("Won on a jury runoff &lt;after&gt; a split.", html)
        self.assertIn('name="robots" content="noindex"', html)
        self.assertNotIn("<script", html)

    def test_a_story_page_has_its_sections_numbered_steps_and_record(self):
        html = story_pages.render_story(_report(), "agent-02", label="Season 1")
        self.assertIn("<ol><li><b>Round 7.</b> The idol.</li><li>Round 8.</li></ol>", html)
        self.assertIn("How it won", html)
        self.assertIn("1st", html)
        self.assertIn("21 of 21", html)
        self.assertIn("Written by Claude Opus 5.5", html)
        self.assertIn('href="/report/s1/stories/agent-10"', html)

    def test_an_agent_with_no_story_has_no_page(self):
        self.assertIsNone(story_pages.render_story(_report(), "agent-05", label="Season 1"))


class AccessTest(unittest.TestCase):
    def test_on_air_only_the_key_to_the_complete_season_opens_the_stories(self):
        full = Path("/vault/full/s1")
        day = Path("/vault/episodes/ep-03/s1")
        with mock.patch("backend.airing.record", return_value={"status": "airing"}):
            with mock.patch("backend.airing.private_dir", return_value=None):
                self.assertIsNone(api._stories_season_dir("s1", None))
                self.assertIsNone(api._stories_season_dir("s1", "wrongkey1"))
            with mock.patch("backend.airing.private_dir", return_value=day):
                self.assertIsNone(api._stories_season_dir("s1", "rightkey-ep03"))
            with mock.patch("backend.airing.private_dir", return_value=full):
                self.assertEqual(api._stories_season_dir("s1", "rightkey1"), full)

    def test_a_bad_season_id_opens_nothing(self):
        self.assertIsNone(api._stories_season_dir("../etc", "rightkey1"))


if __name__ == "__main__":
    unittest.main()
