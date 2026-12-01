"""Rules v38: fire at the final four, fire when nobody can draw rocks, and a
runoff when the jury ties (backend/fire.py, turn_controller)."""

from __future__ import annotations

import json
import unittest
from collections import Counter
from pathlib import Path

from backend import fire
from backend import turn_controller as tc
from backend.challenge_bank import LADDER_LEVELS, ladder_for_round
from backend.openrouter_client import AgentAction
from backend.tests.test_model_failures import ROUND, _Base


class DuelRulesTest(unittest.TestCase):
    def test_fewest_right_then_the_harder_puzzles(self) -> None:
        scores = fire.set_scores({"a": [0, 1, 2], "b": [0, 1, 4], "c": [3]})
        self.assertEqual(scores["a"], {"right": 3, "weighted": 6})
        self.assertEqual(scores["b"], {"right": 3, "weighted": 8})
        self.assertEqual(fire.lowest(scores), ["c"])
        # level on right: the harder puzzles separate them
        self.assertEqual(fire.lowest({k: scores[k] for k in ("a", "b")}), ["a"])
        # level on both: both go on to the next set
        self.assertEqual(fire.lowest(fire.set_scores({"a": [4], "b": [4]})), ["a", "b"])

    def test_each_set_is_one_step_up_and_climbs_past_the_top(self) -> None:
        # rules v48: past the top ladder level the fire goes on into master+N puzzles
        # (through v47 it stayed at the top, and two players level on all ten went to a draw)
        self.assertEqual(fire.duel_level(1, 1), 2)
        self.assertEqual(fire.duel_level(len(LADDER_LEVELS) - 1, 1), len(LADDER_LEVELS))

    def test_duel_puzzles_are_new_and_fixed_by_the_seed(self) -> None:
        duel = fire.duel_puzzles(7, 9, 0, 1)
        self.assertEqual(len(duel), 5)
        self.assertEqual(duel, fire.duel_puzzles(7, 9, 0, 1))
        used = {p["puzzle_id"] for rn in range(1, 30) for p in ladder_for_round(7, rn, 1)}
        self.assertFalse(used & {p["puzzle_id"] for p in duel})
        self.assertNotEqual([p["puzzle_id"] for p in duel], [p["puzzle_id"] for p in fire.duel_puzzles(7, 9, 1, 1)])

    def test_draws_are_fixed_by_the_seed(self) -> None:
        self.assertEqual(fire.seeded_draw(["a", "b"], 3, 9), fire.seeded_draw(["b", "a"], 3, 9))
        pair = fire.pick_fire_pair(["a", "b", "c", "d"], 3, 9)
        self.assertEqual(len(set(pair)), 2)
        self.assertEqual(pair, fire.pick_fire_pair(["d", "c", "b", "a"], 3, 9))


class FinalFourTest(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.four = self.players[:4]
        gone = self.players[4:]
        # out before this round (ROUND is 1 here, so round 0)
        self.conn.execute(
            f"UPDATE Agents SET status = 'eliminated', elimination_round = 0 WHERE agent_id IN ({','.join('?' * len(gone))})", gone
        )
        self.conn.execute("UPDATE Agents SET team_id = 'merged'")  # the final four come after the merge

    def _choice(self, target):
        holder, *rest = self.four
        self.conn.execute("UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?", (holder,))
        self._live(lambda **kwargs: AgentAction(dialogue="I take you.", inner_thought="", model_id="m", target_id=target(rest)))
        return holder, rest, tc._fire_choice_event(self.conn, ROUND, 1)["payload"]

    def test_four_players_after_the_merge_make_fire_and_do_not_vote(self) -> None:
        self.assertTrue(fire.is_fire_round(self.conn, ROUND))
        steps = tc._phase_steps(self.conn, {**self.state, "phase": "round"})
        self.assertIn("fire_choice", steps)
        self.assertFalse([s for s in steps if s.startswith("vote_booth_") or s in ("tribal_council", "challenge_gift")])
        # still the fire round once the loser is out (the step list must not change mid-round)
        self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = ? WHERE agent_id = ?", (ROUND, self.four[0]))
        self.assertTrue(fire.is_fire_round(self.conn, ROUND))
        self.assertFalse(fire.is_fire_round(self.conn, ROUND + 1))

    def test_the_immunity_holder_takes_one_and_the_other_two_make_fire(self) -> None:
        holder, rest, choice = self._choice(lambda rest: rest[1])
        self.assertEqual(choice["chooser_id"], holder)
        self.assertEqual(choice["taken_id"], rest[1])
        self.assertEqual(choice["fire_ids"], sorted([rest[0], rest[2]]))
        self.assertEqual(choice["chosen_by"], "choice")

    def test_an_unusable_choice_goes_to_the_seed(self) -> None:
        holder, rest, choice = self._choice(lambda rest: "agent-nobody")
        self.assertEqual(choice["chosen_by"], "draw")
        self.assertIn(choice["taken_id"], rest)
        self.assertEqual(len(choice["fire_ids"]), 2)

    def test_the_final_four_immunity_is_always_the_puzzle_ladder(self) -> None:
        # rules v39: a game such as lowest unique number can end with nobody immune
        from backend import strategy_games

        self.assertIsNone(tc._individual_kind(self.conn, ROUND))
        if not strategy_games.puzzles_enabled():
            self.conn.execute("UPDATE Agents SET status = 'active', elimination_round = NULL WHERE agent_id = ?", (self.players[4],))
            self.assertIsNotNone(tc._individual_kind(self.conn, ROUND))  # five left: a game as usual

    def test_nobody_right_at_the_final_four_still_gives_one_player_immunity(self) -> None:
        ladder = tc._round_ladder(self.conn, ROUND)
        self.conn.executemany(
            "INSERT INTO ChallengeAttempts (round, puzzle_id, agent_id, provider, answer, is_correct, response_ms, rung_index)"
            " VALUES (?, ?, ?, 'deterministic', '\"x\"', 0, 100, ?)",
            [(ROUND, puzzle["puzzle_id"], aid, rung) for aid in self.four for rung, puzzle in enumerate(ladder)],
        )
        result = tc._ensure_challenge_result(self.conn, ROUND)
        self.assertIn(result["winning_agent_id"], self.four)
        self.assertNotEqual(result["status"], "no_winner")
        held = [r[0] for r in self.conn.execute("SELECT agent_id FROM Agents WHERE has_immunity = 1")]
        self.assertEqual(held, [result["winning_agent_id"]])

    def test_with_nobody_immune_the_seed_draws_the_pair(self) -> None:
        choice = tc._fire_choice_event(self.conn, ROUND, 1)["payload"]
        self.assertIsNone(choice["chooser_id"])
        self.assertEqual(choice["fire_ids"], fire.pick_fire_pair(self.four, tc._season_seed(), ROUND))

    def test_the_fire_loser_leaves_and_no_council_is_recorded(self) -> None:
        from backend import council_record, season_report

        self.conn.execute("UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?", (self.four[0],))
        choice = tc._fire_choice_event(self.conn, ROUND, 1)["payload"]  # no models: takes the weakest record
        duel = tc._fire_duel_event(self.conn, ROUND, 1)["payload"]
        self.assertIn(duel["loser_id"], choice["fire_ids"])
        out = tc._fire_elimination_event(self.conn, ROUND, 1)
        self.assertEqual(out["kind"], "elimination")
        row = self.conn.execute("SELECT status, elimination_round FROM Agents WHERE agent_id = ?", (duel["loser_id"],)).fetchone()
        self.assertEqual((row["status"], row["elimination_round"]), ("eliminated", ROUND))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM Votes WHERE round = ?", (ROUND,)).fetchone()[0], 0)
        self.conn.commit()
        db = self.conn.execute("PRAGMA database_list").fetchone()[2]
        councils = council_record.councils(season_report._load(Path(db)))
        self.assertNotIn(ROUND, councils)



class JuryRunoffTest(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.finalists = self.players[:3]
        self.jurors = self.players[3:8]
        gone = self.players[3:]
        self.conn.execute(
            f"UPDATE Agents SET status = 'eliminated', elimination_round = 1 WHERE agent_id IN ({','.join('?' * len(gone))})", gone
        )

    def _votes(self, picks: list[int]) -> None:
        for juror, pick in zip(self.jurors, picks):
            self.conn.execute(
                "INSERT INTO JuryVotes (round, juror_id, finalist_id, rationale, provider, model_id) VALUES (?, ?, ?, '', 'x', 'm')",
                (ROUND, juror, self.finalists[pick]),
            )

    def test_no_runoff_without_a_tie(self) -> None:
        self._votes([0, 0, 0, 1, 2])
        self.assertIsNone(tc._jury_runoff_event(self.conn, ROUND, 1))

    def test_the_juror_whose_finalist_cannot_win_decides_a_tie(self) -> None:
        a, b, c = self.finalists
        self._votes([0, 0, 1, 1, 2])  # 2-2-1: the fifth juror voted for c
        asked = []

        def action(**kwargs):
            asked.append((kwargs["actor"]["agent_id"], {t["agent_id"] for t in kwargs["allowed_targets"]}))
            return AgentAction(dialogue="b", inner_thought="", model_id="m", target_id=b)

        self._live(action)
        event = tc._jury_runoff_event(self.conn, ROUND, 1)
        self.assertEqual(asked, [(self.jurors[4], {a, b})])
        self.assertEqual(event["payload"]["ballots"], {self.jurors[4]: b})
        votes = [dict(r) for r in self.conn.execute("SELECT * FROM JuryVotes WHERE round = ?", (ROUND,))]
        rows = tc._active_agent_rows(self.conn)
        # without the runoff the challenge record (here: the agent id) would pick a
        self.assertEqual(tc._resolve_winner(self.conn, rows, votes), a)
        self.assertEqual(tc._resolve_winner(self.conn, rows, votes, tc._runoff_counts(self.conn, ROUND)), b)
        self.assertEqual(json.loads(self.conn.execute(
            "SELECT payload FROM StoryEvents WHERE kind = 'jury_runoff'").fetchone()[0])["tied_ids"], [a, b])

    def test_with_nobody_to_ask_the_record_decides(self) -> None:
        self.jurors = self.jurors[:4]
        self._votes([0, 0, 1, 1])
        self.assertIsNone(tc._jury_runoff_event(self.conn, ROUND, 1))
        self.assertEqual(tc._runoff_counts(self.conn, ROUND), Counter())


if __name__ == "__main__":
    unittest.main()
