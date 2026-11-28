"""Every reply field has a strict type (rules v30)."""
from __future__ import annotations

import unittest

from backend import openrouter_client, reply_types
from backend import turn_controller as tc


def _field_sets() -> dict[str, dict[str, str]]:
    sets = {f"v3:{kind}": dict(fields) for kind, fields in openrouter_client.V3_REPLY_FIELDS.items()}
    for name in ("ROUND_PLAN_FIELDS", "GAME_PLAN_FIELDS", "PICK_FIELDS", "AUCTION_FIELDS", "FEELINGS_FIELDS", "RELAY_FIELDS", "BATTLE_FIELDS"):
        sets[name] = getattr(tc, name)
    sets["notebook"] = {"plan": "", "lessons": "", "image": "", "players": "object: each remaining player's name -> one line"}
    return sets


class ReplyTypesTest(unittest.TestCase):
    def test_every_object_or_list_field_has_a_type(self) -> None:
        for name, fields in _field_sets().items():
            for field in reply_types.object_fields(fields):
                self.assertIn(field, reply_types.FIELD_TYPES, f"{name}.{field} asks for an object or a list but has no type")

    def test_every_field_set_builds_a_strict_schema_with_its_hints(self) -> None:
        hints = {"ids": ["agent-01", "agent-02"], "vote_ids": ["agent-01"], "target_ids": ["agent-01"], "voters": ["agent-01", "agent-02"],
                 "names": ["Ash", "Fir"], "puzzles": ["p1"]}
        for name, fields in _field_sets().items():
            keys = ["summary", *fields, "confidence", "dialogue"] if name.startswith("v3:") else list(fields)
            schema = reply_types.schema_for(keys, hints)
            self.assertIsNotNone(schema, name)
            self.assertEqual(schema["required"], keys)
            self.assertFalse(schema["additionalProperties"])

    def test_no_schema_has_more_than_16_union_typed_values_in_a_full_game(self) -> None:
        # Claude's schema check allows 16; a full table has 12 players and 5 puzzles
        ids = [f"agent-{i:02d}" for i in range(1, 12)]
        names = [f"P{i}" for i in range(11)]
        hints = {"ids": ids, "vote_ids": ids, "target_ids": ids, "voters": ids, "names": names, "puzzles": [f"p{i}" for i in range(5)]}
        for name, fields in _field_sets().items():
            keys = ["summary", *fields, "confidence", "dialogue"] if name.startswith("v3:") else list(fields)
            schema = reply_types.schema_for(keys, hints)
            self.assertIsNotNone(schema, name)
            self.assertLessEqual(reply_types.unions(schema), reply_types.MAX_UNIONS, name)
        notebook = reply_types.schema_for(["plan", "lessons", "image", "players", "confessional", "strategy", "feelings", "mood"], hints)
        self.assertLessEqual(reply_types.unions(notebook), reply_types.MAX_UNIONS)
        puzzles = reply_types.schema_for(["answers", "thrown", "explanation"], hints)
        self.assertLessEqual(reply_types.unions(puzzles), reply_types.MAX_UNIONS)

    def test_a_map_without_its_keys_gives_no_strict_schema(self) -> None:
        self.assertIsNone(reply_types.schema_for(["players"], {}))
        self.assertIsNotNone(reply_types.schema_for(["players"], {"names": ["Ash"]}))

    def test_types(self) -> None:
        s = reply_types.schema_for(["pact", "pick", "split", "bids", "truth", "answers", "questions"], {"puzzles": ["p1"]})["properties"]
        self.assertEqual(s["pact"]["type"], "boolean")
        self.assertEqual(s["pick"]["type"], "integer")
        self.assertEqual(s["split"]["items"]["type"], "integer")
        self.assertEqual(s["bids"]["required"], ["extra_vote", "idol", "vote_peek"])
        self.assertIn("lie", s["truth"]["enum"])
        self.assertIn("anyOf", s["answers"]["properties"]["p1"])
        self.assertEqual(s["questions"]["items"]["required"], ["to", "question"])


if __name__ == "__main__":
    unittest.main()


class MoveCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        hints = {"ids": ["agent-01", "agent-03"], "vote_ids": ["agent-01", "agent-03"], "target_ids": ["agent-01", "agent-03"], "voters": ["agent-01", "agent-03"]}
        self.vote = reply_types.schema_for(["summary", "target_id", "play_idol", "predicted_votes", "expected_of_me", "confidence", "dialogue"], hints)

    def test_extras_never_cost_a_move(self) -> None:
        # Nova Micro's real vote, 2026-11-27: sentences in the prediction maps
        reply = {"target_id": "agent-01", "dialogue": "d", "expected_of_me": {"agent-01": "Elm expects me to vote for Oak."}}
        self.assertEqual(reply_types.move_problems(reply, self.vote), [])

    def test_the_move_itself_is_checked(self) -> None:
        self.assertIn("agent-09", reply_types.move_problems({"target_id": "agent-09", "dialogue": "d"}, self.vote)[0])
        self.assertEqual(reply_types.move_problems({"dialogue": "d"}, self.vote), ['missing key "target_id"'])

    def test_null_written_as_text_is_null(self) -> None:
        talk = reply_types.schema_for(["target_id", "dialogue"], {"target_ids": ["agent-01"]})
        self.assertEqual(reply_types.move_problems({"target_id": "null", "dialogue": "d"}, talk), [])
