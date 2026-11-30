"""Pair up, the herd, contact, share or steal and the mole (rules v40)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database, party_games as pg, strategy_games
from backend import turn_controller as tc
from backend.tribes import EMBER, TIDE


class WordsTest(unittest.TestCase):
    def test_answers_are_matched_loosely_but_fairly(self) -> None:
        self.assertEqual(pg.norm_word("The Berries!"), "berry")
        self.assertEqual(pg.norm_word("apples"), "apple")
        self.assertEqual(pg.norm_word("Boxes"), "box")
        self.assertEqual(pg.norm_word("glass"), "glass")
        self.assertEqual(pg.norm_word("ice cream"), "ice cream")
        self.assertIsNone(pg.norm_word("  "))
        self.assertEqual(pg.clean_answers(["Snow", "fire", None]), ["snow", "fire", None])
        self.assertIsNone(pg.clean_answers(["one", "two"]))

    def test_pair_up_pays_for_one_match_most(self) -> None:
        self.assertEqual(pg.pair_up_points({"a": "snow", "b": "snow", "c": "ice", "d": "ice", "e": "ice", "f": None}),
                         {"a": 3, "b": 3, "c": 1, "d": 1, "e": 1, "f": 0})

    def test_the_herd_scores_the_largest_group_and_punishes_one_lone_answer(self) -> None:
        self.assertEqual(pg.herd_points({"a": "apple", "b": "apple", "c": "apple", "d": "pear"}), {"a": 1, "b": 1, "c": 1, "d": -1})
        self.assertEqual(pg.herd_points({"a": "apple", "b": "apple", "c": "pear", "d": "pear"}), {"a": 0, "b": 0, "c": 0, "d": 0})
        self.assertEqual(pg.herd_points({"a": "apple", "b": "apple", "c": "pear", "d": "fig"})["c"], 0)  # two alone: no penalty

    def test_a_tribe_word_game_compares_averages_per_member(self) -> None:
        answers = {"e1": ["a", "x", "y"], "e2": ["a", "x", "z"], "t1": ["b", "q", "r"], "t2": ["c", "q", "s"], "t3": ["d", "w", "t"]}
        tribe_of = {"e1": EMBER, "e2": EMBER, "t1": TIDE, "t2": TIDE, "t3": TIDE}
        out = pg.tribe_word_game(pg.PAIR_UP, answers, tribe_of, "k")
        self.assertEqual(out["points"]["e1"], 6)  # two cues matched with its one tribemate
        self.assertEqual(out["winner"], EMBER)

    def test_cues_are_fixed_by_the_seed(self) -> None:
        self.assertEqual(pg.draw_cues(pg.HERD, 5, 2), pg.draw_cues(pg.HERD, 5, 2))
        self.assertEqual(len(pg.draw_cues(pg.PAIR_UP, 5, 2)), pg.CUES_PER_GAME)


class ContactTest(unittest.TestCase):
    def test_a_clue_cannot_give_the_word_away(self) -> None:
        self.assertIsNone(pg.clean_clue("bridges", "bridge"))
        self.assertIsNone(pg.clean_clue("drawbridge", "bridge"))
        self.assertIsNone(pg.clean_clue("two words", "bridge"))
        self.assertEqual(pg.clean_clue("River", "bridge"), "river")

    def test_a_clue_scores_own_tribe_share_minus_the_other_tribes(self) -> None:
        tribe_of = {"e1": EMBER, "e2": EMBER, "e3": EMBER, "t1": TIDE, "t2": TIDE}
        setups = [{"tribe": EMBER, "giver": "e1", "word": "bridge", "clue": "river"}]
        guesses = {"e2": {"0": "bridge"}, "e3": {"0": "boat"}, "t1": {"0": "bridges"}, "t2": {"0": "dam"}}
        out = pg.contact(setups, guesses, tribe_of, "k")
        self.assertEqual(out["clues"][0]["own_share"], 0.5)
        self.assertEqual(out["clues"][0]["other_share"], 0.5)
        self.assertEqual(out["tribe_score"][EMBER], 0.0)

    def test_a_level_score_goes_to_the_tribe_that_read_its_own_clues(self) -> None:
        # rules v41: in its first live season Contact ended 0.0 to 0.0 and the seed decided
        tribe_of = {"e1": EMBER, "e2": EMBER, "e3": EMBER, "t1": TIDE, "t2": TIDE, "t3": TIDE}
        setups = [{"tribe": EMBER, "giver": "e1", "word": "window", "clue": "pane"}, {"tribe": TIDE, "giver": "t1", "word": "harbor", "clue": "grudge"}]
        guesses = {"e2": {"0": "window"}, "e3": {"0": "window"}, "t1": {"0": "window"}, "t2": {"0": "window"}, "t3": {"0": "window"}, "e1": {"1": "dock"}}
        out = pg.contact(setups, guesses, tribe_of, "k")
        self.assertEqual(out["tribe_score"], {EMBER: 0.0, TIDE: 0.0})
        self.assertEqual((out["winner"], out["decided_by"]), (EMBER, "a level score, then more of its own words guessed"))

    def test_givers_are_drawn_per_tribe_never_the_whole_tribe(self) -> None:
        setups = pg.contact_setup({EMBER: ["a", "b"], TIDE: ["c", "d", "e"]}, 3, 2)
        self.assertEqual(sum(1 for s in setups if s["tribe"] == EMBER), 1)  # one must be left to guess
        self.assertEqual(sum(1 for s in setups if s["tribe"] == TIDE), 2)
        self.assertEqual(len({s["word"] for s in setups}), len(setups))


class ShareOrStealTest(unittest.TestCase):
    def test_the_payoffs_and_the_tie_rule(self) -> None:
        out = pg.share_or_steal({"a": {"b": "steal", "c": "share"}, "b": {"a": "share", "c": "share"}, "c": {"a": "steal", "b": "share"}}, "k")
        self.assertEqual(out["points"], {"a": 3, "b": 2, "c": 5})
        self.assertEqual(out["winner"], "c")
        tie = pg.share_or_steal({"a": {"b": "share"}, "b": {"a": "share"}}, "k")
        self.assertEqual(tie["decided_by"], "a draw of lots")
        fewer = pg.share_or_steal({
            "a": {"b": "share", "c": "share", "d": "share"}, "b": {"a": "share", "c": "share", "d": "share"},
            "c": {"a": "share", "b": "share", "d": "steal"}, "d": {"a": "share", "b": "steal", "c": "steal"},
        }, "k")
        self.assertEqual((fewer["points"]["a"], fewer["points"]["d"]), (6, 6))
        self.assertEqual((fewer["winner"], fewer["decided_by"]), ("a", "fewer steals"))
        self.assertEqual(pg.share_or_steal({"a": {"b": "steal"}, "b": None}, "k")["points"], {"a": 0})  # b did not play

    def test_standings(self) -> None:
        shares = strategy_games.challenge_shares("share_or_steal", {"challenge": "share_or_steal", "entrants": ["a", "b"], "points": {"a": 3, "b": 0}, "steals": {"a": 1, "b": 0}})
        self.assertEqual(shares, {"a": 1.0, "b": 0.0})


class MoleTest(unittest.TestCase):
    def test_the_most_named_suspect_alone_at_the_top_is_caught(self) -> None:
        # rules v41: a plurality, not a majority (no mole of four was caught under v40's majority)
        self.assertTrue(pg.unmasked({"x": "m", "y": "m", "z": "q"}, "m"))
        self.assertTrue(pg.unmasked({"a": "m", "b": "m", "c": "q", "d": "r", "e": "s"}, "m"))  # 2 of 5
        self.assertFalse(pg.unmasked({"x": "m", "y": "q"}, "m"))  # level at the top
        self.assertFalse(pg.unmasked({"a": "q", "b": "q", "c": "m"}, "m"))
        self.assertFalse(pg.unmasked({"x": None}, "m"))

    def test_the_tribe_that_names_its_mole_wins_else_the_game_decides(self) -> None:
        moles = {EMBER: "e1", TIDE: "t1"}
        one = pg.mole_outcome(TIDE, moles, {EMBER: {"a": "e1", "b": "e1"}, TIDE: {"c": "t2"}})
        self.assertEqual((one["winner"], one["immune_mole"]), (EMBER, "t1"))  # Tide's mole escaped and Tide lost
        both = pg.mole_outcome(TIDE, moles, {EMBER: {"a": "e1"}, TIDE: {"c": "t1"}})
        self.assertEqual((both["winner"], both["immune_mole"]), (TIDE, None))  # caught moles are never immune
        neither = pg.mole_outcome(EMBER, moles, {EMBER: {"a": "e2"}, TIDE: {"c": "t2"}})
        self.assertEqual((neither["winner"], neither["immune_mole"]), (EMBER, "t1"))


class SeasonTest(unittest.TestCase):
    """A stubbed twelve-player season with the new games forced in turn."""

    def play(self, tribe_kind: str | None = None, individual: str | None = None) -> dict:
        from backend.tests.test_parallel_equivalence import _play_season

        patches = []
        if tribe_kind:
            patches.append(patch("backend.tribe_challenge.kind_for_round", return_value=tribe_kind))
        if individual:
            patches.append(patch("backend.strategy_games.individual_kind", return_value=individual))
        for p in patches:
            p.start()
        try:
            calls, dump, _ = _play_season(parallel=True)
        finally:
            for p in patches:
                p.stop()
        return {"calls": calls, "dump": dump}

    def results(self, run: dict) -> list[dict]:
        return [{"round": r[1], "type": r[3], "agent": r[4], "tribe": r[5], "immune": json.loads(r[6]), "payload": json.loads(r[8])} for r in run["dump"]["ChallengeResults"]]

    def test_each_word_game_plays_and_sends_one_tribe_to_council(self) -> None:
        for kind in pg.WORD_GAMES:
            with self.subTest(kind=kind):
                run = self.play(tribe_kind=kind)
                rows = [r for r in self.results(run) if r["type"] == f"tribe_{kind}"]
                self.assertTrue(rows)
                for row in rows:
                    self.assertIn(row["tribe"], (EMBER, TIDE))
                    self.assertTrue(row["payload"]["board"])
                self.assertFalse(any("tribe_huddle" in c and f"Tribe challenge, {kind.replace('_', ' ')}" in c for c in run["calls"]))

    def test_share_or_steal_after_the_merge(self) -> None:
        run = self.play(individual=pg.SHARE_OR_STEAL)
        rows = [r for r in self.results(run) if r["type"] == pg.SHARE_OR_STEAL]
        self.assertTrue(rows)
        self.assertTrue(all(r["agent"] for r in rows))
        self.assertTrue(rows[0]["payload"]["pairs"])

    def test_the_mole_round_names_moles_and_only_the_moles_were_told(self) -> None:
        run = self.play()
        mole_rows = [r for r in self.results(run) if r["payload"].get("mole")]
        self.assertEqual(len(mole_rows), 1)  # once a season
        row = mole_rows[0]
        mole = row["payload"]["mole"]
        self.assertEqual(set(mole["moles"]), {EMBER, TIDE})
        self.assertEqual(row["round"], min(r["round"] for r in self.results(run)) + 1)
        told = [c for c in run["calls"] if '"your_secret_role"' in c]
        self.assertTrue(told)
        for call in told:
            self.assertTrue(any(f'"agent_id": "{aid}"' in call[:400] for aid in mole["moles"].values()), call[:300])
        if mole["immune_mole"]:
            self.assertIn(mole["immune_mole"], row["immune"])


if __name__ == "__main__":
    unittest.main()


class TalkBeforeChallengesTest(SeasonTest):
    """Rules v42: challenge talk before every tribe challenge, messages before share or steal."""

    def test_every_tribe_round_opens_with_public_challenge_talk_both_tribes_hear(self) -> None:
        run = self.play()
        tribal = {r["round"] for r in self.results(run) if r["tribe"]}
        events = run["dump"]["StoryEvents"]
        talk_rounds = {row[2] for row in events if row[5] == "challenge_talk"}  # (id, season, round, sequence, turn, kind, ...)
        self.assertEqual(talk_rounds, tribal)
        # the lines reach players of both tribes: a later call carries them in its public timeline
        self.assertTrue(any('"kind": "challenge_talk"' in c and '"speaker_lines"' in c for c in run["calls"]))

    def test_share_or_steal_players_read_messages_sent_to_them_before_choosing(self) -> None:
        run = self.play(individual=pg.SHARE_OR_STEAL)
        sent = [c for c in run["calls"] if '"message_to"' in c and "Share or steal is next" in c]
        self.assertTrue(sent)
        choices = [c for c in run["calls"] if '"choices"' in c and "share or steal" in c]
        self.assertTrue(any("A private message before share or steal" in c or "Share or Steal |" in c for c in choices))


class ReviewFixesTest(unittest.TestCase):
    """Code review, 2026-11-30."""

    def test_a_tribe_puzzle_round_has_a_result_line(self) -> None:
        # the spotlight step once crashed here with KeyError: 'moves'
        payload = {"challenge": "tribe_ladder", "winning_tribe": EMBER, "losing_tribe": TIDE, "decided_by": "average correct",
                   "tribe_scores": {EMBER: {"average_correct": 3.5}, TIDE: {"average_correct": 2.0}}}
        line = tc._tribe_result_line_base(None, {"result_payload": payload})
        self.assertIn("Ember wins immunity, 3.5 to 2.0 puzzles right on average", line)

    def test_mole_naming_sees_the_moves_of_a_battlefields_round(self) -> None:
        payload = {"challenge": "battlefields", "winning_tribe": EMBER, "losing_tribe": TIDE, "fields_won": {EMBER: 2, TIDE: 1},
                   "moves": {EMBER: [6.0, 6.0, 0.0], TIDE: [4.0, 4.0, 4.0]},
                   "member_splits": {EMBER: {"a": [6, 6, 0]}, TIDE: {"b": [4, 4, 4], "c": None}}}
        with patch.object(tc, "_agent_name", side_effect=lambda conn, aid: aid.upper()):
            text = tc._mole_board_text(None, payload)
        self.assertIn("A 6-6-0", text)
        self.assertIn("B 4-4-4", text)
        self.assertIn("C no move", text)
        self.assertIn("Ember won 2 fields to 1", text)

    def test_the_moles_instruction_states_its_reward_plainly(self) -> None:
        self.assertIn("If they do not, and your tribe loses, you are immune", pg.MOLE_ROLE)
        self.assertNotIn("you and your tribe loses", pg.MOLE_ROLE)

    def test_a_re_asked_reply_carries_the_bill_of_both_requests(self) -> None:
        from backend import openrouter_client as oc

        total = oc._sum_usage({"cost": 0.002, "prompt_tokens": 100, "completion_tokens": 40}, {"cost": 0.003, "prompt_tokens": 90, "completion_tokens": 60})
        self.assertAlmostEqual(total["cost"], 0.005)
        self.assertEqual((total["prompt_tokens"], total["completion_tokens"], total["requests"]), (190, 100, 2))
        self.assertEqual(oc._sum_usage({"cost": 0.002}, None), {"cost": 0.002})
