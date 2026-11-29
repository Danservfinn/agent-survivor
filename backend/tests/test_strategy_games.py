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
            # rules v36: lowest unique number replaced tribe two thirds of the average; v37: the vault
            # rules v40: the word games
            self.assertEqual(tribe_challenge.kinds(), ("battlefields", "lowest_unique", "minority", "vault", "pair_up", "herd", "contact"))
        with patch.dict(os.environ, {"SURVIVOR_PUZZLES": "1"}, clear=True):
            self.assertTrue(sg.puzzles_enabled())
            self.assertEqual(tribe_challenge.kinds(), tribe_challenge.KINDS)
        with patch.dict(os.environ, {"SURVIVOR_STRATEGY_CHALLENGES": "0"}, clear=True):
            self.assertTrue(sg.puzzles_enabled())

    def test_each_individual_game_comes_round_in_a_seeded_order(self) -> None:
        n = len(sg.INDIVIDUAL_KINDS)
        kinds = [sg.individual_kind(7, rn, 1) for rn in range(5, 5 + 2 * n)]
        self.assertEqual(set(kinds[:n]), set(sg.INDIVIDUAL_KINDS))
        self.assertEqual(kinds[:n], kinds[n:])
        self.assertEqual(kinds, [sg.individual_kind(7, rn, 1) for rn in range(5, 5 + 2 * n)])

    def test_no_puzzle_rule_is_left_for_the_players(self) -> None:
        from backend import llm_context

        with patch.dict(os.environ, {}, clear=True):
            rules = "\n".join(llm_context.game_rules())
        self.assertIn("there are no puzzles", rules)
        # rules v38: the final four's fire is a puzzle duel, the one place puzzles are left
        self.assertIn(llm_context.FIRE_RULE, rules)
        rules = rules.replace(llm_context.FIRE_RULE, "")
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
        for bad in ([4, 4, 5], [12, 0], [6, 6.5, -0.5], [13, -1, 0], "4-4-5", "four each", "12"):
            self.assertIsNone(sg.clean_split(bad))

    def test_a_split_written_as_text_plays(self) -> None:
        # rules v37: GLM-5.3 Flash wrote "1-2-9" twice and lost the move (2026-11-28)
        from backend import reply_types

        for text in ("1-2-9", "1, 2, 9", "[1 2 9]", "1/2/9"):
            self.assertEqual(sg.clean_split(text), [1, 2, 9], text)
            self.assertEqual(tribe_challenge.clean_split(text), [1, 2, 9], text)
        schema = {"type": "object", "properties": {"split": {"type": "array", "items": {"type": "integer"}}}, "required": ["split"]}
        self.assertEqual(reply_types.move_problems({"split": "1-2-9"}, schema), [])
        self.assertTrue(reply_types.move_problems({"split": "a lopsided one"}, schema))
        self.assertIsNone(reply_types.numbers_from_text("12"))  # one number is not a list

    def test_predictions_are_read_leniently_and_never_cost_a_move(self) -> None:
        from backend import reply_types

        self.assertEqual(sg.clean_number("33.5", 0, 100), 33.5)
        self.assertEqual(sg.clean_number(7, 1, 24), 7.0)
        for bad in (101, -1, "about a third", None, True):
            self.assertIsNone(sg.clean_number(bad, 0, 100), bad)
        self.assertEqual(sg.clean_expected_split([4, 4.5, 3.5]), [4.0, 4.5, 3.5])
        self.assertEqual(sg.clean_expected_split("5-5-2"), [5.0, 5.0, 2.0])
        for bad in ([4, 4], [13, 0, 0], "no idea", None):
            self.assertIsNone(sg.clean_expected_split(bad), bad)
        self.assertLessEqual({"expect", "expect_split"}, reply_types.OPTIONAL_KEYS)
        for fields in (sg.GUESS_FIELDS, sg.LOW_PICK_FIELDS, sg.SIDE_FIELDS):
            self.assertIn("expect", fields)
        self.assertIn("expect_split", sg.SPLIT_FIELDS)
        self.assertNotIn("expect", sg.VAULT_FIELDS)  # the vault's guess is itself the reading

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
            {"a": "B", "c": "A", "d": "A", "e": "B"},            # level; b made no pick
        ]
        out = sg.minority(rounds, tribe_of, "k")
        # rules v36: a level round goes to the seeded draw, which picks the side that scores
        drawn = sg.draw(["A", "B"], sg.minority_round_key("k", 3))
        self.assertEqual([r["minority"] for r in out["rounds"]], ["A", "B", drawn])
        self.assertEqual([r["level"] for r in out["rounds"]], [False, False, True])
        third = {aid for aid, side in rounds[2].items() if side == drawn}
        base = {"a": 1, "b": 0, "c": 1, "d": 0, "e": 2}
        self.assertEqual(out["points"], {aid: n + (1 if aid in third else 0) for aid, n in base.items()})
        self.assertEqual(out["picks_made"]["b"], 2)
        ember = 1 + len(third & {"a", "b"})
        tide = 3 + len(third & {"c", "d", "e"})
        self.assertEqual(out["tribe_share"], {EMBER: round(ember / 5, 4), TIDE: round(tide / 9, 4)})

    def test_a_level_round_is_drawn_the_same_way_every_time(self) -> None:
        level = {"a": "A", "b": "B", "c": "A", "d": "B"}
        sides = {sg.minority_side(level, f"k:{n}") for n in range(40)}
        self.assertEqual(sides, {"A", "B"})  # the draw is not one-sided
        self.assertEqual(sg.minority_side(level, "k:7"), sg.minority_side(level, "k:7"))
        self.assertIsNone(sg.minority_side(level))  # no key: level scores nobody (replays)
        self.assertIsNone(sg.minority_side({}, "k"))  # nobody picked
        self.assertEqual(sg.minority_side({"a": "A", "b": "B", "c": "B"}, "k"), "A")

    def test_the_task_says_how_a_level_round_is_settled(self) -> None:
        earlier = [{"counts": {"A": 2, "B": 2}, "minority": "B", "level": True, "picks": {"x": "A"}}]
        task = sg.minority_task(4, 2, earlier)
        self.assertIn("If the sides are level, a draw fixed by the season seed picks the side that scores", task)
        self.assertIn("the draw gave the point to B", task)


class VaultTest(unittest.TestCase):
    tribe_of = {"a": EMBER, "b": EMBER, "c": EMBER, "d": TIDE, "e": TIDE, "f": TIDE}

    def test_every_clue_is_true_and_fixed_by_the_seed(self) -> None:
        for n in range(200):
            key = f"vault:{n}:3"
            code = sg.vault_code(key)
            self.assertTrue(1 <= code <= sg.VAULT_TOP)
            for aid in self.tribe_of:
                low, high = sg.vault_clue(code, key, aid)
                self.assertTrue(1 <= low <= code <= high <= sg.VAULT_TOP, (code, low, high))
                self.assertLessEqual(high - low + 1, sg.VAULT_WIDTH)
                self.assertEqual(sg.vault_clue(code, key, aid), [low, high])
        self.assertGreater(len({sg.vault_code(f"vault:{n}:3") for n in range(200)}), 50)

    def test_the_code_is_equally_likely_anywhere_in_a_clue(self) -> None:
        # the range is placed with equal chance wherever it holds the code, so
        # the middle of an overlap of true clues is the right guess
        where = [code - sg.vault_clue(code, f"k{n}", "a")[0] for n in range(4000) for code in (50,)]
        self.assertEqual((min(where), max(where)), (0, sg.VAULT_WIDTH - 1))
        self.assertAlmostEqual(sum(where) / len(where), (sg.VAULT_WIDTH - 1) / 2, delta=1.0)

    def test_the_closer_middle_guess_wins_and_a_stray_guess_cannot_move_it(self) -> None:
        out = sg.vault({"a": 40, "b": 42, "c": 100, "d": 30, "e": 31, "f": 33}, self.tribe_of, 41, "k")
        self.assertEqual(out["tribe_guess"], {EMBER: 42, TIDE: 31})
        self.assertEqual((out["winner"], out["decided_by"]), (EMBER, "the closer tribe guess"))
        self.assertEqual(out["distance"]["c"], 59)

    def test_level_tribes_go_to_the_closer_members_then_the_draw(self) -> None:
        out = sg.vault({"a": 40, "b": 40, "c": 40, "d": 39, "e": 40, "f": 70}, self.tribe_of, 41, "k")
        self.assertEqual(out["tribe_distance"], {EMBER: 1, TIDE: 1})
        self.assertEqual((out["winner"], out["decided_by"]), (EMBER, "level tribe guesses; its members were closer on average"))
        out = sg.vault({"a": 40, "d": 40}, self.tribe_of, 41, "k")
        self.assertEqual((out["winner"], out["decided_by"]), (sg.draw([EMBER, TIDE], "k"), "a draw of lots"))
        out = sg.vault({"d": 90}, self.tribe_of, 41, "k")
        self.assertEqual((out["winner"], out["decided_by"]), (TIDE, "the other tribe made no usable guess"))

    def test_guesses_are_whole_numbers_in_range(self) -> None:
        self.assertEqual(sg.clean_vault_guess("57"), 57)
        for bad in (0, 101, 41.5, "around forty", None):
            self.assertIsNone(sg.clean_vault_guess(bad), bad)

    def test_standing_is_each_players_own_distance(self) -> None:
        payload = {"challenge": "tribe_vault", "entrants": ["a", "b", "c", "d"], "distance": {"a": 0, "b": 4, "c": 9}}
        self.assertEqual(sg.challenge_shares("tribe_vault", payload), {"a": 1.0, "b": round(2 / 3, 4), "c": round(1 / 3, 4), "d": 0.0})

    def test_the_task_gives_the_player_its_own_clue_and_the_rules_do_not(self) -> None:
        self.assertIn("Your clue: the code is from 12 to 51.", sg.vault_task(10, [12, 51]))
        self.assertNotIn("Your clue", sg.vault_rules(10))
        self.assertIn("the middle one of its members' guesses", sg.vault_rules(10))


class PredictionTest(unittest.TestCase):
    def test_the_closest_prediction_stands_first_and_none_stands_last(self) -> None:
        record = sg.prediction_record(["a", "b", "c", "d"], {"a": 0.5, "b": 6.0, "c": 6.0}, 31.4)
        self.assertEqual(sg.prediction_shares({"prediction": record}), {"a": 1.0, "b": 0.5, "c": 0.5, "d": 0.0})

    def test_nothing_to_predict_against_scores_nobody(self) -> None:
        # no unique number, or the other tribe made no move
        record = sg.prediction_record(["a", "b"], {"a": 1.0}, None)
        self.assertEqual(record["errors"], {})
        self.assertEqual(sg.prediction_shares({"prediction": record}), {})
        self.assertEqual(sg.prediction_shares({}), {})  # seasons before rules v37

    def test_a_split_prediction_is_off_by_the_points_misplaced(self) -> None:
        self.assertEqual(sg.split_error([4, 4, 4], [5, 5, 2]), 4)
        self.assertEqual(sg.average_split([[6, 6, 0], [4, 4, 4]]), [5.0, 5.0, 2.0])
        self.assertIsNone(sg.average_split([]))

    def test_the_players_are_told_and_the_public_introduction_is_not(self) -> None:
        for task in (sg.two_thirds_task(8, False), sg.solo_battlefields_task(8), sg.tribe_lowest_unique_task(10), sg.minority_task(10, 1, [])):
            self.assertIn(sg.PREDICT_LINE, task)
        self.assertIn("private for good", sg.PREDICT_LINE)


class TribeLowestUniqueTest(unittest.TestCase):
    tribe_of = {"a": EMBER, "b": EMBER, "c": EMBER, "d": TIDE, "e": TIDE, "f": TIDE}

    def test_the_tribe_holding_the_lowest_unique_number_wins(self) -> None:
        # 1 is shared by a and d; 2 is d's tribemate e's alone
        out = sg.tribe_lowest_unique({"a": 1, "b": 3, "c": 5, "d": 1, "e": 2, "f": 4}, self.tribe_of, "k")
        self.assertEqual((out["lowest_unique"], out["holder"], out["winner"]), (2, "e", TIDE))
        self.assertEqual(out["decided_by"], "the lowest unique number")

    def test_tribemates_who_pick_alike_knock_each_other_out(self) -> None:
        out = sg.tribe_lowest_unique({"a": 1, "b": 1, "d": 2, "e": 3}, self.tribe_of, "k")
        self.assertEqual(out["winner"], TIDE)
        self.assertEqual(out["holder"], "d")

    def test_no_unique_number_goes_to_the_draw_or_to_the_tribe_that_picked(self) -> None:
        out = sg.tribe_lowest_unique({"a": 1, "d": 1, "b": 2, "e": 2}, self.tribe_of, "k")
        self.assertEqual(out["winner"], sg.draw([EMBER, TIDE], "k"))
        self.assertEqual(out["decided_by"], "no unique number, a draw of lots")
        out = sg.tribe_lowest_unique({"a": 1, "b": 1}, self.tribe_of, "k")
        self.assertEqual(out["winner"], EMBER)
        self.assertEqual(out["decided_by"], "the other tribe made no usable pick")
        self.assertIn(sg.tribe_lowest_unique({}, self.tribe_of, "k")["winner"], (EMBER, TIDE))

    def test_picks_run_from_one_to_twice_the_players(self) -> None:
        self.assertEqual(sg.lowest_top(12), 24)
        self.assertEqual(sg.clean_low_pick("24", 24), 24)
        self.assertEqual(sg.clean_low_pick(7.0, 24), 7)
        for bad in (0, 25, 2.5, "two", None, -1):
            self.assertIsNone(sg.clean_low_pick(bad, 24), bad)

    def test_standing_ranks_unique_numbers_low_first_and_shared_ones_last(self) -> None:
        payload = {"challenge": "tribe_lowest_unique", "entrants": ["a", "b", "c", "d", "e"], "picks": {"a": 3, "b": 1, "c": 1, "d": 5}}
        shares = sg.challenge_shares("tribe_lowest_unique", payload)
        self.assertEqual(shares["a"], 1.0)
        self.assertGreater(shares["d"], shares["b"])
        self.assertEqual(shares["b"], shares["c"])
        self.assertEqual(shares["e"], 0.0)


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
