"""The relay and three-battlefields tribe challenges: rules only."""

from __future__ import annotations

import unittest

from backend import tribe_challenge as tch
from backend.tribes import EMBER, TIDE


class RotationTest(unittest.TestCase):
    def test_all_three_kinds_come_round_in_a_seeded_order(self) -> None:
        n = len(tch.kinds())  # four since rules v37 (the vault)
        kinds = [tch.kind_for_round(7, r, 1) for r in range(1, 2 * n + 1)]
        self.assertEqual(sorted(kinds[:n]), sorted(tch.kinds()))
        self.assertEqual(kinds[:n], kinds[n:])
        self.assertGreater(len({tuple(tch.kind_for_round(s, r, 1) for r in (1, 2, 3)) for s in range(12)}), 1)


class RelayTest(unittest.TestCase):
    def test_the_smaller_tribe_sets_the_number_of_puzzles(self) -> None:
        self.assertEqual(tch.relay_size({EMBER: 6, TIDE: 6}, 5), 5)
        self.assertEqual(tch.relay_size({EMBER: 5, TIDE: 4}, 5), 4)

    def test_claims(self) -> None:
        self.assertEqual(tch.clean_claim("3", 5), 3)
        self.assertEqual(tch.clean_claim(2.0, 5), 2)
        for bad in (0, 6, "sit", None):
            self.assertIsNone(tch.clean_claim(bad, 5))

    def test_claims_are_honoured_in_seat_order_and_gaps_are_filled(self) -> None:
        members = ["a", "b", "c", "d", "e", "f"]
        claims = {"a": 5, "b": 5, "c": 1, "d": None, "e": 2, "f": None}
        assigned = tch.assign_relay(members, claims, 5)
        self.assertEqual(assigned[5], "a")  # first in seat order keeps the contested puzzle
        self.assertEqual((assigned[1], assigned[2]), ("c", "e"))
        self.assertEqual(assigned[3], "b")  # b claimed something, so it plays before the sit-outs
        self.assertEqual(assigned[4], "d")
        self.assertNotIn("f", assigned.values())  # one member sits out
        self.assertEqual(len(set(assigned.values())), 5)

    def test_a_small_tribe_fills_what_it_can(self) -> None:
        assigned = tch.assign_relay(["a", "b"], {}, 2)
        self.assertEqual(assigned, {1: "a", 2: "b"})

    def test_winner(self) -> None:
        self.assertEqual(tch.relay_winner({EMBER: 3, TIDE: 4}, {EMBER: 1, TIDE: 9}, "k"), (TIDE, "puzzles solved"))
        # equal counts: the harder puzzles (difficulty-weighted), never time
        self.assertEqual(tch.relay_winner({EMBER: 3, TIDE: 3}, {EMBER: 9, TIDE: 12}, "k"), (TIDE, "harder puzzles"))
        winner, why = tch.relay_winner({EMBER: 3, TIDE: 3}, {EMBER: 5, TIDE: 5}, "k")
        self.assertEqual(why, "a draw of lots")
        self.assertEqual(winner, tch.relay_winner({EMBER: 3, TIDE: 3}, {EMBER: 5, TIDE: 5}, "k")[0])


class BattlefieldsTest(unittest.TestCase):
    def test_splits_must_be_three_whole_numbers_adding_to_twelve(self) -> None:
        self.assertEqual(tch.clean_split([6, 4, 2]), [6, 4, 2])
        self.assertEqual(tch.clean_split(["12", 0, 0.0]), [12, 0, 0])
        self.assertEqual(tch.clean_split({"a": 4, "b": 4, "c": 4}), [4, 4, 4])
        for bad in ([6, 6, 6], [13, -1, 0], [6, 6], "6,6,6", "six four two", None, [1, 2, "x"]):
            self.assertIsNone(tch.clean_split(bad))
        # rules v37: a split written as text is read as the list it means
        self.assertEqual(tch.clean_split("6,4,2"), [6, 4, 2])
        self.assertEqual(tch.clean_split("6-4-2"), [6, 4, 2])

    def test_the_tribe_move_is_the_average(self) -> None:
        self.assertEqual(tch.tribe_move([[12, 0, 0], [0, 12, 0]]), [6.0, 6.0, 0.0])
        self.assertIsNone(tch.tribe_move([]))

    def test_two_fields_win(self) -> None:
        result = tch.battle({EMBER: [[5, 5, 2]], TIDE: [[8, 2, 2]]}, "k")
        self.assertEqual(result["fields_won"], {EMBER: 1, TIDE: 1})  # third field tied
        result = tch.battle({EMBER: [[5, 5, 2]], TIDE: [[4, 4, 4]]}, "k")
        self.assertEqual((result["winner"], result["decided_by"]), (EMBER, "fields won"))

    def test_an_even_battle_goes_to_the_tribe_that_agreed_more(self) -> None:
        united = [[4, 4, 4], [4, 4, 4]]
        split = [[8, 0, 4], [0, 8, 4]]  # the same average, reached by disagreeing
        result = tch.battle({EMBER: united, TIDE: split}, "k")
        self.assertEqual((result["winner"], result["decided_by"]), (EMBER, "the tribe that agreed more"))
        same = tch.battle({EMBER: united, TIDE: united}, "k")
        self.assertEqual(same["decided_by"], "a draw of lots")

    def test_a_tribe_with_no_usable_split_forfeits(self) -> None:
        result = tch.battle({EMBER: [], TIDE: [[4, 4, 4]]}, "k")
        self.assertEqual((result["winner"], result["decided_by"]), (TIDE, "the other tribe made no move"))
        self.assertEqual(tch.battle({EMBER: [], TIDE: []}, "k")["decided_by"], "a draw of lots")


if __name__ == "__main__":
    unittest.main()
