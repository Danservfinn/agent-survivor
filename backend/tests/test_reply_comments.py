"""Replies with comments in their JSON (Mistral Nemo's ballots, 2026-11-26)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from backend.openrouter_client import _parse_json_content, _strip_json_comments

FIXTURE = Path(__file__).with_name("fixtures") / "nemo_ballot_with_comments.txt"


class ReplyCommentsTest(unittest.TestCase):
    def test_nemos_real_ballot_with_comments_is_read(self) -> None:
        # a real reply: each entry of its vote maps carries a // comment
        text = FIXTURE.read_text()
        with self.assertRaises(json.JSONDecodeError):
            json.loads(text.strip().strip("`").removeprefix("json"))
        data = _parse_json_content(text)
        self.assertEqual(data["target_id"], "agent-12")
        self.assertEqual(data["predicted_votes"]["agent-05"], "agent-03")
        self.assertEqual(data["expected_of_me"]["agent-12"], "agent-10")
        self.assertTrue(data["dialogue"].startswith("Cedar, you"))

    def test_slashes_inside_strings_are_kept(self) -> None:
        text = '{"dialogue": "see https://example.com // not a comment", "n": 1, // a comment\n "m": 2,}'
        data = _parse_json_content(text)
        self.assertEqual(data["dialogue"], "see https://example.com // not a comment")
        self.assertEqual((data["n"], data["m"]), (1, 2))

    def test_block_comments_and_trailing_commas(self) -> None:
        text = '{\n  "a": [1, 2,], /* why */\n  "b": {"x": "y",},\n}'
        self.assertEqual(_parse_json_content(text), {"a": [1, 2], "b": {"x": "y"}})

    def test_escaped_quotes_do_not_end_a_string(self) -> None:
        text = '{"dialogue": "He said \\"// stay\\" twice", // note\n "k": 1}'
        self.assertEqual(_strip_json_comments(text).count("//"), 1)
        self.assertEqual(_parse_json_content(text)["dialogue"], 'He said "// stay" twice')

    def test_a_stray_quote_after_a_bare_value(self) -> None:
        # Ling 3.0 Flash's real tribe-huddle reply, 2026-11-26
        text = '{\n  "summary": "s",\n  "truth": "true",\n  "lie_purpose": null",\n  "lie_goal_vote": null,\n  "confidence": 0.9",\n  "dialogue": "I am with Willow."\n}'
        data = _parse_json_content(text)
        self.assertIsNone(data["lie_purpose"])
        self.assertEqual(data["confidence"], 0.9)
        self.assertEqual(data["dialogue"], "I am with Willow.")

    def test_a_quoted_value_ending_in_null_is_not_touched(self) -> None:
        self.assertEqual(_parse_json_content('{"a": "null", "b": "x: 5"}'), {"a": "null", "b": "x: 5"})

    def test_bare_quotes_inside_a_text_value(self) -> None:
        # Mistral Nemo's real round plan, 2026-11-26 (one entry of a list)
        text = (
            '{\n  "threats": [\n    {\n      "id": "agent-07",\n      "name": "Laurel",\n'
            '      "why": "Their reputation as a "flawless performer" makes them a target, but they\u2019re also an ally."\n'
            '    }\n  ],\n  "confidence": "0.6"\n}'
        )
        data = _parse_json_content(text)
        self.assertEqual(data["threats"][0]["why"], 'Their reputation as a "flawless performer" makes them a target, but they\u2019re also an ally.')
        self.assertEqual(data["threats"][0]["name"], "Laurel")
        self.assertEqual(data["confidence"], "0.6")

    def test_escaped_quotes_stay_escaped(self) -> None:
        text = '{\n  "a": "she said \\"go\\" and a "b" too",\n  "n": 1\n}'
        self.assertEqual(_parse_json_content(text)["a"], 'she said "go" and a "b" too')

    def test_valid_json_that_is_not_an_object_is_unreadable_not_a_crash(self) -> None:
        # Qwen3.8 Omni Flash's real game plan under a loose schema, 2026-11-26
        with self.assertRaisesRegex(ValueError, "JSON list, not an object"):
            _parse_json_content('[{"identity": "the quiet strategist", "how_to_win": "x", "change_if": "y"}]')
        with self.assertRaisesRegex(ValueError, "not an object"):
            _parse_json_content('"just a string"')

    def test_valid_json_is_untouched(self) -> None:
        self.assertEqual(_parse_json_content('{"a": "b, }"}'), {"a": "b, }"})


if __name__ == "__main__":
    unittest.main()
