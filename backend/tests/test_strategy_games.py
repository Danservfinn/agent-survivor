"""The game-theory challenges (rules v35): scoring, ties, bad moves, and each
player's standing for the Survivor Index (v8)."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from backend import strategy_games as sg
from backend import tribe_challenge
from backend.tribes import EMBER, TIDE


class ScheduleTest(unittest.TestCase):
    def test_no_puzzles_by_default(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(sg.puzzles_enabled())
            self.assertEqual(tribe_challenge.kinds(), ("battlefields", "two_thirds", "minority"))
        with patch.dict(os.environ, {"SURVIVOR_PUZZLES": "1"}, clear=True):
            self.assertTrue(sg.puzzles_enabled())
            self.assertEqual(tribe_challenge.kinds(), tribe_challenge.KINDS)
        with patch.dict(os.environ, {"SURVIVOR_STRATEGY_CHALLENGES": "0"}, clear=True):
            self.assertTrue(sg.puzzles_enabled())

    def test_each_individual_game_comes_round_in_a_seeded_order(self) -> None:
        kinds = [sg.individual_kind(7, rn, 1) for rn in range(5, 11)]
        self.assertEqual(set(kinds[:3]), set(sg.INDIVIDUAL_KINDS))
        self.assertEqual(kinds[:3], kinds[3:])
        self.assertEqual(kinds, [sg.individual_kind(7, rn, 1) for rn in range(5, 11)])

    def test_no_puzzle_rule_is_left_for_the_players(self) -> None:
        from backend import llm_context

        with patch.dict(os.environ, {}, clear=True):
            rules = "\n".join(llm_context.game_rules())
        self.assertIn("there are no puzzles", rules)
        self.assertNotIn("five puzzles", rules)
        self.assertNotIn("per puzzle solved", rules)
        self.assertNotIn("answer puzzles wrong", rules)
        with patch.dict(os.environ, {"SURVIVOR_PUZZLES": "1"}, clear=True):
            self.assertIn("five puzzles", "\n".join(llm_context.game_rules()))


class CleaningTest(unittest.TestCase):
    def test_guesses(self) -> None:
        self.assertEqual(sg.clean_guess("33"), 33)
        self.assertEqual(sg.clean_guess(0), 0)
        self.assertEqual(sg.clean_guess(100.0), 100)
        for bad in (101, -1, 22.5, "lots", None):
            self.assertIsNone(sg.clean_guess(bad))

    def test_splits(self) -> None:
        self.assertEqual(sg.clean_split([4, 4, 4]), [4, 4, 4])
        self.assertEqual(sg.clean_split({"A": 6, "B": 6, "C": 0}), [6, 6, 0])
        for bad in ([4, 4, 5], [12, 0], [6, 6.5, -0.5], [13, -1, 0], "4-4-4"):
            self.assertIsNone(sg.clean_split(bad))

    def test_sides(self) -> None:
        self.assertEqual(sg.clean_side("a"), "A")
        self.assertEqual(sg.clean_side(" B. "), "B")
        self.assertIsNone(sg.clean_side("C"))
        self.assertIsNone(sg.clean_side(None))


class TwoThirdsTest(unittest.TestCase):
    def test_closest_to_two_thirds_of_the_average_wins(self) -> None:
        out = sg.two_thirds({"a": 0, "b": 30, "c": 60}, "k")
        self.assertEqual(out["target"], 20.0)
        self.assertEqual(out["winner"], "b")
        self.assertEqual(out["decided_by"], "closest to the target")

    def test_a_tie_goes_to_the_seeded_draw(self) -> None:
        out = sg.two_thirds({"a": 10, "b": 10, "c": 25}, "k")
        self.assertEqual(out["tied"], ["a", "b"])
        self.assertEqual(out["winner"], sg.two_thirds({"a": 10, "b": 10, "c": 25}, "k")["winner"])
        self.assertIn(out["winner"], ("a", "b"))

    def test_the_tribe_closer_on_average_wins(self) -> None:
        tribe_of = {"a": EMBER, "b": EMBER, "c": TIDE, "d": TIDE}
        out = sg.tribe_two_thirds({"a": 20, "b": 30, "c": 60, "d": 90}, tribe_of, "k")
        self.assertEqual(out["target"], 33.33)
        self.assertEqual(out["winner"], EMBER)
        self.assertEqual(sg.tribe_two_thirds({"a": 20}, tribe_of, "k")["winner"], EMBER)


class SoloBattlefieldsTest(unittest.TestCase):
    def test_every_split_meets_every_other(self) -> None:
        out = sg.solo_battlefields({"a": [6, 6, 0], "b": [4, 4, 4], "c": [0, 0, 12]}, "k")
        # a beats b (2 fields to 1); b beats c (2 to 1); a and c: 2 fields to 1, a wins
        self.assertEqual(out["match_points"], {"a": 2.0, "b": 1.0, "c": 0.0})
        self.assertEqual(out["winner"], "a")
        self.assertEqual(out["matches_each"], 2)

    def test_level_matches_are_half_a_win_and_ties_go_to_fields_then_the_draw(self) -> None:
        out = sg.solo_battlefields({"a": [4, 4, 4], "b": [4, 4, 4]}, "k")
        self.assertEqual(out["match_points"], {"a": 0.5, "b": 0.5})
        self.assertEqual(out["decided_by"], "a draw of lots")
        self.assertIn(out["winner"], ("a", "b"))


class MinorityTest(unittest.TestCase):
    def test_the_smaller_side_scores_and_the_higher_share_wins(self) -> None:
        tribe_of = {"a": EMBER, "b": EMBER, "c": TIDE, "d": TIDE, "e": TIDE}
        rounds = [
            {"a": "A", "b": "B", "c": "B", "d": "B", "e": "A"},  # A is the minority: a and e score
            {"a": "A", "b": "A", "c": "B", "d": "A", "e": "B"},  # B: c and e
            {"a": "B", "c": "A", "d": "A", "e": "B"},            # level: nobody; b made no pick
        ]
        out = sg.minority(rounds, tribe_of, "k")
        self.assertEqual([r["minority"] for r in out["rounds"]], ["A", "B", None])
        self.assertEqual(out["points"], {"a": 1, "b": 0, "c": 1, "d": 0, "e": 2})
        self.assertEqual(out["picks_made"]["b"], 2)
        self.assertEqual(out["tribe_share"], {EMBER: round(1 / 5, 4), TIDE: round(3 / 9, 4)})
        self.assertEqual(out["winner"], TIDE)


class StandingTest(unittest.TestCase):
    def test_best_is_one_worst_is_zero_and_no_move_is_last(self) -> None:
        payload = {"challenge": "two_thirds", "entrants": ["a", "b", "c", "d"], "distance": {"a": 1.0, "b": 5.0, "c": 5.0}}
        self.assertEqual(sg.challenge_shares("two_thirds", payload), {"a": 1.0, "b": 0.5, "c": 0.5, "d": 0.0})

    def test_lowest_unique(self) -> None:
        shares = sg.challenge_shares("lowest_unique", {"challenge": "lowest_unique", "picks": {"a": 1, "b": 1, "c": 2, "d": 5}})
        self.assertEqual(shares, {"c": 1.0, "d": round(2 / 3, 4), "a": round(0.5 / 3, 4), "b": round(0.5 / 3, 4)})

    def test_puzzle_rounds_from_earlier_seasons(self) -> None:
        payload = {"scores": {"a": {"correct": 5, "weighted": 15}, "b": {"correct": 3, "weighted": 6}, "c": {"correct": 3, "weighted": 9}}}
        self.assertEqual(sg.challenge_shares("individual", payload), {"a": 1.0, "c": 0.5, "b": 0.0})

    def test_a_tribe_battle_ranks_each_split_against_the_other_tribe(self) -> None:
        payload = {
            "challenge": "battlefields",
            "moves": {EMBER: [4, 4, 4], TIDE: [6, 6, 0]},
            "member_splits": {EMBER: {"a": [0, 0, 12], "b": [7, 5, 0]}, TIDE: {"c": [6, 6, 0], "d": None}},
        }
        shares = sg.challenge_shares("tribe_battlefields", payload)
        # fields won against the other tribe's move: a 1, b 1, c 2, d no split
        self.assertEqual(shares, {"c": 1.0, "a": 0.5, "b": 0.5, "d": 0.0})


if __name__ == "__main__":
    unittest.main()
