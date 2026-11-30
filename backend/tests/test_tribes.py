"""Two tribes before the merge: the draw, who goes to council, what each
tribe can see, and the merge."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database, tribes
from backend import turn_controller as tc
from backend.llm_context import build_agent_episode_context
from backend.tests.test_model_failures import _Base


class RulesTest(unittest.TestCase):
    def test_the_merge_comes_at_two_thirds_of_the_cast(self) -> None:
        self.assertEqual([tribes.merge_at(n) for n in (12, 10, 9)], [8, 7, 6])


class _Drawn(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.split = tribes.ensure_round(self.conn, 1, 77)
        self.ember, self.tide = self.split[tribes.EMBER], self.split[tribes.TIDE]
        self.names = {r["agent_id"]: r["pseudonym"] for r in self.conn.execute("SELECT agent_id, pseudonym FROM Agents")}

    def _result(self, round_number: int, winner: str) -> None:
        self.conn.execute(
            "INSERT INTO ChallengeResults (round, puzzle_id, challenge_type, winning_tribe_id, result_payload) VALUES (?, 'p', 'tribe_ladder', ?, '{}')",
            (round_number, winner),
        )


class DrawTest(_Base):
    def test_an_undrawn_season_is_one_group(self) -> None:
        self.assertEqual(tribes.phase(self.conn), tribes.MERGED)
        self.assertEqual(sorted(tribes.camp_ids(self.conn, self.players[0])), sorted(self.players))
        self.assertEqual(sorted(tribes.council_ids(self.conn, 1)), sorted(self.players))
        self.assertTrue(tribes.attended(self.conn, self.players[0], 1))
        self.assertIsNone(tribes.jury_ids(self.conn))

    def test_the_draw_is_even_fixed_by_the_seed_and_recorded(self) -> None:
        split = tribes.ensure_round(self.conn, 1, 77)
        sizes = sorted(len(ids) for ids in split.values())
        self.assertEqual(sum(sizes), len(self.players))
        self.assertLessEqual(sizes[1] - sizes[0], 1)
        self.assertEqual(tribes.phase(self.conn), "tribes")
        self.assertIsNone(tribes.ensure_round(self.conn, 1, 77))  # drawn once
        recorded = {r["agent_id"]: r["tribe"] for r in self.conn.execute("SELECT agent_id, tribe FROM TribeRounds WHERE round = 1")}
        self.assertEqual(recorded, {a: t for t, ids in split.items() for a in ids})
        # another seed, another draw (over a few seeds at least one differs)
        other = []
        for seed in (1, 2, 3, 4):
            self.conn.execute("DELETE FROM TribeEvents"); self.conn.execute("DELETE FROM TribeRounds")
            other.append(tribes.ensure_round(self.conn, 1, seed)[tribes.EMBER])
        self.assertGreater(len({tuple(ids) for ids in other}), 1)

    @patch.dict(os.environ, {"SURVIVOR_TRIBES": "0"})
    def test_switched_off_there_is_no_draw(self) -> None:
        self.assertIsNone(tribes.ensure_round(self.conn, 1, 77))
        self.assertEqual(tribes.phase(self.conn), tribes.MERGED)

    def test_no_draw_once_the_season_is_under_way(self) -> None:
        self.conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (1, 0, ?, ?, 1)", tuple(self.players[:2]))
        self.assertIsNone(tribes.ensure_round(self.conn, 2, 77))


class CouncilTest(_Drawn):
    def test_only_the_losing_tribe_votes_and_only_for_its_own(self) -> None:
        self.assertEqual(sorted(tc._round_voter_ids(self.conn, 1)), sorted(self.players))  # undecided: nobody is safe yet
        self._result(1, tribes.EMBER)
        self.assertEqual(sorted(tc._round_voter_ids(self.conn, 1)), sorted(self.tide))
        voter = self.tide[0]
        targets = {t["agent_id"] for t in tc._eligible_targets(self.conn, voter)}
        self.assertEqual(targets, set(self.tide) - {voter})
        self.assertTrue(tribes.attended(self.conn, voter, 1))
        self.assertFalse(tribes.attended(self.conn, self.ember[0], 1))

    def test_talk_partners_stay_inside_the_tribe(self) -> None:
        me = self.ember[0]
        self.assertEqual({a["agent_id"] for a in tc._camp_rows(self.conn, me)}, set(self.ember))

    def test_the_other_tribe_sees_nothing_of_a_council_but_who_left(self) -> None:
        self._result(1, tribes.EMBER)
        speaker, out = self.tide[0], self.tide[1]
        tc._insert_story_event(
            self.conn, turn_id=1, round_number=1, phase="tribal", kind="tribal_council", scene="tribal", shot="x",
            actor_ids=["host"], target_ids=[], visibility="audience", title="Tribal Council", dialogue="x",
            payload={"speaker_lines": [{"agent_id": speaker, "text": "SECRET COUNCIL SPEECH"}]},
        )
        self.conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (1, 0, ?, ?, 1)", (speaker, out))
        self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = 1 WHERE agent_id = ?", (out,))
        tc._tribe_shuffle_events(self.conn, 1, 1)
        event = dict(self.conn.execute("SELECT payload FROM StoryEvents WHERE kind = 'tribal_council'").fetchone())
        self.assertEqual(sorted(json.loads(event["payload"])["visible_to"]), sorted(self.tide))

        inside = json.dumps(build_agent_episode_context(self.conn, actor_id=self.tide[2], round_number=2, current_step="x"))
        outside = build_agent_episode_context(self.conn, actor_id=self.ember[0], round_number=2, current_step="x")
        self.assertIn("SECRET COUNCIL SPEECH", inside)
        text = json.dumps(outside)
        self.assertNotIn("SECRET COUNCIL SPEECH", text)
        self.assertEqual(outside["vote_history"], [])  # no tally of the other tribe's vote
        self.assertIn(f"{self.names[out]} was voted out", text)  # only the news

    def test_the_brief_tells_a_player_where_its_tribe_stands(self) -> None:
        me = self.ember[0]
        brief = build_agent_episode_context(self.conn, actor_id=me, round_number=1, current_step="x")["situation_brief"]
        self.assertEqual(brief["tribes"]["your_tribe"], tribes.EMBER)
        self.assertEqual(sorted(brief["tribes"]["other_tribe"]["members"]), sorted(self.names[a] for a in self.tide))
        self.assertIn("loses today's challenge", brief["tonight"]["council"])
        self._result(1, tribes.EMBER)
        safe = build_agent_episode_context(self.conn, actor_id=me, round_number=1, current_step="x")["situation_brief"]["tonight"]
        self.assertIn("won immunity", safe["council"])
        self.assertNotIn("can_be_voted_out", safe)
        at_council = build_agent_episode_context(self.conn, actor_id=self.tide[0], round_number=1, current_step="x")["situation_brief"]["tonight"]
        self.assertEqual(at_council["voters"], len(self.tide))
        self.assertEqual(sorted(at_council["can_be_voted_out"]), sorted(self.names[a] for a in self.tide))
        self.assertNotIn("immune", at_council)
        # an uncaught mole is immune at its tribe's council: the brief must not list it as a target
        mole = self.tide[1]
        self.conn.execute("UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?", (mole,))
        with_mole = build_agent_episode_context(self.conn, actor_id=self.tide[0], round_number=1, current_step="x")["situation_brief"]["tonight"]
        self.assertEqual(with_mole["immune"], [self.names[mole]])
        self.assertNotIn(self.names[mole], with_mole["can_be_voted_out"])


class TribeLadderTest(_Drawn):
    def _scores(self, ember: int, tide: int) -> dict:
        return {a: {"correct": ember if a in self.ember else tide, "weighted": 0} for a in self.players}

    def test_the_higher_average_wins_and_ties_fall_to_the_seed_not_time(self) -> None:
        winner, payload = tc._tribe_ladder_result(self.conn, 1, self._scores(4, 3), {a: 1000 for a in self.players})
        self.assertEqual((winner, payload["decided_by"]), (tribes.EMBER, "average correct"))
        # rules v16: a faster tribe gains nothing; the seeded draw settles it
        fast_tide = {a: (1000 if a in self.tide else 9000) for a in self.players}
        fast_ember = {a: (9000 if a in self.tide else 1000) for a in self.players}
        first, payload = tc._tribe_ladder_result(self.conn, 1, self._scores(3, 3), fast_tide)
        second, _ = tc._tribe_ladder_result(self.conn, 1, self._scores(3, 3), fast_ember)
        self.assertEqual(payload["decided_by"], "a draw of lots")
        self.assertEqual(first, second)
        self.assertEqual(payload["tribe_scores"][tribes.EMBER]["members"], sorted(self.ember))


class ChallengeIntroTest(_Drawn):
    """The host opens each tribe round by naming the challenge that round really is."""

    def _intro(self, kind: str) -> dict:
        with patch.object(tc, "_tribe_kind", return_value=kind):
            return tc._challenge_intro_event(self.conn, 1, 1)

    def test_the_intro_names_the_rounds_own_challenge(self) -> None:
        ladder = self._intro("ladder")
        self.assertEqual(ladder["payload"]["challenge_type"], "tribe_ladder")
        self.assertIn("higher average", ladder["dialogue"])
        relay = self._intro("relay")
        self.assertEqual(relay["payload"]["challenge_type"], "tribe_relay")
        self.assertIn("a relay over 5 puzzles", relay["dialogue"])
        self.assertNotIn("higher average", relay["dialogue"])
        self.assertEqual(len(relay["payload"]["puzzle_ids"]), 5)
        battle = self._intro("battlefields")
        self.assertEqual(battle["payload"]["challenge_type"], "tribe_battlefields")
        self.assertIn("three battlefields", battle["dialogue"])
        self.assertEqual(battle["payload"]["puzzle_ids"], [])


class MergeTest(_Drawn):
    def test_the_merge_comes_when_two_thirds_remain_and_only_later_boots_are_jurors(self) -> None:
        cast = len(self.players)
        gone = self.players[: cast - tribes.merge_at(cast)]
        for rnd, agent_id in enumerate(gone, start=1):
            self.assertFalse(tribes.merge_due(self.conn))
            self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = ? WHERE agent_id = ?", (rnd, agent_id))
        self.assertTrue(tribes.merge_due(self.conn))
        events = tc._tribe_shuffle_events(self.conn, len(gone), 1)
        self.assertEqual(events[-1]["kind"], "merge")
        self.assertEqual(tribes.phase(self.conn), tribes.MERGED)
        self.assertEqual(tribes.jury_ids(self.conn), [])  # nobody voted out before the merge is a juror
        late = self.players[-1]
        self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = ? WHERE agent_id = ?", (len(gone) + 1, late))
        self.assertEqual(tribes.jury_ids(self.conn), [late])


class SwapTest(_Drawn):
    def _seed(self, round_number: int, chance: bool) -> int:
        import random

        return next(s for s in range(500) if (random.Random(f"swap:{s}:{round_number}").random() < tribes.SWAP_CHANCE) == chance)

    def test_a_two_player_lead_forces_a_swap_into_even_tribes(self) -> None:
        for agent_id in self.tide[:2]:
            self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = 1 WHERE agent_id = ?", (agent_id,))
        self.assertEqual(tribes.swap_reason(self.conn, 1, self._seed(1, chance=False)), "lopsided")
        split = tribes.swap(self.conn, 1, 5, "lopsided")
        sizes = sorted(len(ids) for ids in split.values())
        self.assertLessEqual(sizes[1] - sizes[0], 1)
        self.assertEqual(sum(sizes), len(self.players) - 2)
        self.assertEqual(sorted(tribes.members(self.conn, tribes.EMBER)), split[tribes.EMBER])

    def test_chance_swaps_follow_the_seed_and_stop_at_two(self) -> None:
        self.assertIsNone(tribes.swap_reason(self.conn, 1, self._seed(1, chance=False)))
        lucky = self._seed(1, chance=True)
        self.assertEqual(tribes.swap_reason(self.conn, 1, lucky), "chance")
        tribes.swap(self.conn, 1, lucky, "chance")
        tribes.swap(self.conn, 2, lucky, "chance")
        self.assertEqual(len(tribes.events(self.conn, "swap")), tribes.MAX_CHANCE_SWAPS)
        self.assertIsNone(tribes.swap_reason(self.conn, 1, lucky))  # the cap

    def test_the_swap_is_announced_and_idols_travel_with_their_holders(self) -> None:
        holder = self.ember[0]
        self.conn.execute("UPDATE Agents SET idol_held = 1 WHERE agent_id = ?", (holder,))
        with patch.object(tc, "_season_seed", return_value=self._seed(1, chance=True)):
            events = tc._tribe_shuffle_events(self.conn, 1, 1)
        self.assertEqual(events[-1]["kind"], "tribe_swap")
        self.assertEqual(events[-1]["visibility"], "audience")
        self.assertEqual(self.conn.execute("SELECT idol_held FROM Agents WHERE agent_id = ?", (holder,)).fetchone()[0], 1)

    def test_no_swap_after_the_merge(self) -> None:
        tribes.merge(self.conn, 1)
        self.assertIsNone(tribes.swap_reason(self.conn, 2, self._seed(2, chance=True)))


class MergeTimingTest(_Drawn):
    def test_the_auction_and_the_second_game_plan_come_in_the_first_merged_round(self) -> None:
        from backend import auction

        self.assertFalse(auction.auction_due(self.conn, 2, 5))
        self.conn.execute("INSERT INTO GamePlans (round, agent_id, plan, provider) VALUES (1, ?, '{}', 'x')", (self.players[0],))
        self.assertFalse(tc._game_plan_round(self.conn, 3))
        tribes.merge(self.conn, 3)
        self.assertTrue(auction.auction_due(self.conn, 4, 8))
        self.assertFalse(auction.auction_due(self.conn, 5, 7))
        self.assertTrue(tc._game_plan_round(self.conn, 4))
        self.assertFalse(tc._game_plan_round(self.conn, 5))


class CampIdolTest(_Drawn):
    def _search(self, searchers: list[str], lucky: bool, round_number: int = 1) -> list[dict]:
        import random

        seed = next(
            s for s in range(2000)
            if all((random.Random(f"camp-idol:{s}:{round_number}:{a}").random() < tc.CAMP_IDOL_FIND_CHANCE) == lucky for a in searchers)
        )
        with patch.object(tc, "_season_seed", return_value=seed), patch.object(tc, "_season_first_round", return_value=1):
            return tc._idol_search_events(self.conn, round_number, 1, searchers)

    def test_each_camp_has_one_idol_found_once(self) -> None:
        a, b = self.ember[0], self.ember[1]
        self._search([a], lucky=True)  # round 1: open from the start
        self.assertEqual(self.conn.execute("SELECT idol_held FROM Agents WHERE agent_id = ?", (a,)).fetchone()[0], 1)
        self._search([b], lucky=True, round_number=2)
        self.assertEqual(self.conn.execute("SELECT idol_held FROM Agents WHERE agent_id = ?", (b,)).fetchone()[0], 0)  # Ember's is gone
        other = self.tide[0]
        self._search([other], lucky=True, round_number=2)
        self.assertEqual(self.conn.execute("SELECT idol_held FROM Agents WHERE agent_id = ?", (other,)).fetchone()[0], 1)  # Tide's was not
        self.assertEqual({e["tribe"] for e in tribes.events(self.conn, "idol_found")}, set(tribes.TRIBES))

    def test_an_unlucky_search_finds_no_idol(self) -> None:
        self._search([self.ember[0]], lucky=False)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM Agents WHERE idol_held = 1").fetchone()[0], 0)

    def test_no_gift_idol_in_a_season_with_tribes(self) -> None:
        winner = self.ember[0]
        self.conn.execute(
            "INSERT INTO ChallengeResults (round, puzzle_id, challenge_type, winning_agent_id, result_payload) VALUES (1, 'p', 'individual', ?, '{}')",
            (winner,),
        )
        self.assertEqual(tc._challenge_gift_events(self.conn, 1, 1), [])


class SeasonTest(unittest.TestCase):
    """A whole stubbed season: the tribe phase, the merge and the individual game."""

    @classmethod
    def setUpClass(cls) -> None:
        from backend.tests.test_parallel_equivalence import _Stub

        stub = _Stub()
        cls.tmp = tempfile.TemporaryDirectory()
        db = Path(cls.tmp.name) / "season.db"
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "stub", "LLM_PROVIDER": "openrouter", "AGENT_SURVIVOR_FAST_BENCHMARK": "1",
                                     "SURVIVOR_SEASON_SEED": "4242", "SURVIVOR_PARALLEL_CALLS": "0"}), \
             patch.object(tc, "request_agent_action", side_effect=stub.agent), patch.object(tc, "request_challenge_solution", side_effect=stub.challenge), \
             patch.object(tc, "request_private_writing", side_effect=stub.private), patch.object(tc, "request_host_event_text", side_effect=stub.host_text), \
             patch.object(tc, "request_host_narration", side_effect=stub.host_narration), patch.object(tc, "request_host_questions", side_effect=stub.host_questions), patch.object(tc, "request_host_fact_check", side_effect=stub.host_fact_check), \
             patch.object(tc, "get_pricing_table", return_value=None), patch.object(tc, "_assert_live_roster_compatible", return_value=None), patch("builtins.print"):
            original = database.DATABASE_PATH
            database.DATABASE_PATH = db
            try:
                database.seed_demo(reset=True, roster_preset="lab_mix_openrouter")
                cls.result = tc.auto_run_to_end(max_rounds=30, max_turns=4000, max_live_calls=20000, max_estimated_cost_cents=1e9)
            finally:
                database.DATABASE_PATH = original
        cls.conn = sqlite3.connect(db)
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.tmp.cleanup()

    def test_the_season_finishes(self) -> None:
        self.assertTrue(self.result["state"]["game"]["winner"])

    def test_before_the_merge_only_the_losing_tribe_votes_within_itself(self) -> None:
        tribal_rounds = [r[0] for r in self.conn.execute("SELECT DISTINCT round FROM TribeRounds WHERE tribe != 'merged' ORDER BY round")]
        self.assertGreaterEqual(len(tribal_rounds), 2)
        for rnd in tribal_rounds:
            tribe_of = {r["agent_id"]: r["tribe"] for r in self.conn.execute("SELECT agent_id, tribe FROM TribeRounds WHERE round = ?", (rnd,))}
            winner = self.conn.execute("SELECT winning_tribe_id, winning_agent_id FROM ChallengeResults WHERE round = ?", (rnd,)).fetchone()
            self.assertIn(winner["winning_tribe_id"], tribes.TRIBES)
            self.assertIsNone(winner["winning_agent_id"])
            loser = tribes.other_tribe(winner["winning_tribe_id"])
            for vote in self.conn.execute("SELECT voter_id, target_id FROM Votes WHERE round = ? AND voter_id != 'host'", (rnd,)):
                self.assertEqual(tribe_of[vote["voter_id"]], loser)
                self.assertEqual(tribe_of[vote["target_id"]], loser)
            out = self.conn.execute("SELECT agent_id FROM Agents WHERE elimination_round = ?", (rnd,)).fetchone()
            self.assertEqual(tribe_of[out["agent_id"]], loser)
            # talks never cross tribes
            for talk in self.conn.execute("SELECT payload FROM StoryEvents WHERE round = ? AND kind = 'conversation'", (rnd,)):
                members = json.loads(talk["payload"]).get("participant_ids") or []
                self.assertEqual(len({tribe_of[m] for m in members}), 1)

    def test_all_three_tribe_games_are_played_with_no_puzzle(self) -> None:
        kinds = {r[0] for r in self.conn.execute("SELECT challenge_type FROM ChallengeResults WHERE winning_tribe_id IS NOT NULL")}
        every = {"tribe_lowest_unique", "tribe_minority", "tribe_battlefields", "tribe_vault", "tribe_pair_up", "tribe_herd", "tribe_contact"}
        self.assertTrue(kinds and kinds <= every, kinds)
        self.assertEqual(len(kinds), len(list(self.conn.execute("SELECT 1 FROM ChallengeResults WHERE winning_tribe_id IS NOT NULL"))))  # no repeats
        # every tribe game opens with a huddle in each tribe, except the word games (rules v40)
        huddled = {r[0] for r in self.conn.execute("SELECT DISTINCT round FROM StoryEvents WHERE kind = 'tribe_huddle'")}
        tribal = {r[0] for r in self.conn.execute(
            "SELECT round FROM ChallengeResults WHERE winning_tribe_id IS NOT NULL AND challenge_type NOT IN ('tribe_pair_up', 'tribe_herd', 'tribe_contact')")}
        self.assertEqual(huddled, tribal)
        # rules v39: puzzles only at the final four, for its immunity
        puzzle_rounds = {r[0] for r in self.conn.execute("SELECT DISTINCT round FROM ChallengeAttempts")}
        self.assertEqual({self._players_in(rnd) for rnd in puzzle_rounds}, {4} if puzzle_rounds else set())
        # the minority game is three sealed rounds, each move public with the result
        minority = self.conn.execute("SELECT round, result_payload FROM ChallengeResults WHERE challenge_type = 'tribe_minority'").fetchone()
        # a game may not be drawn in a season (six tribe games since rules v40; the minority game only in replays); test_strategy_games covers each
        if minority is not None:
            kinds_stored = {r[0] for r in self.conn.execute("SELECT DISTINCT kind FROM TribeMoves WHERE round = ?", (minority["round"],))}
            self.assertEqual(kinds_stored, {f"minority:{n}" for n in range(1, 6)})  # five rounds since rules v37
            self.assertEqual(len(json.loads(minority["result_payload"])["rounds"]), 5)
        # rules v36: tribe lowest unique number, picks from 1 to twice the players
        low = self.conn.execute(
            "SELECT round, winning_tribe_id, result_payload FROM ChallengeResults WHERE challenge_type = 'tribe_lowest_unique'"
        ).fetchone()
        if low is None:
            return
        payload = json.loads(low["result_payload"])
        top = 2 * len(payload["entrants"])
        self.assertTrue(all(1 <= n <= top for n in payload["picks"].values()))
        if payload["holder"]:
            holder_tribe = self.conn.execute(
                "SELECT tribe FROM TribeRounds WHERE round = ? AND agent_id = ?", (low["round"], payload["holder"])
            ).fetchone()[0]
            self.assertEqual(low["winning_tribe_id"], holder_tribe)

    def test_the_vault_gives_each_player_a_true_clue_and_the_closer_tribe_wins(self) -> None:
        # rules v37
        row = self.conn.execute(
            "SELECT round, winning_tribe_id, result_payload FROM ChallengeResults WHERE challenge_type = 'tribe_vault'"
        ).fetchone()
        payload = json.loads(row["result_payload"])
        code = payload["code"]
        self.assertEqual(sorted(payload["clues"]), payload["entrants"])
        for low, high in payload["clues"].values():
            self.assertTrue(low <= code <= high)
        off = payload["tribe_distance"]
        # in the mole round (rules v40) unmasking may decide immunity; the game's own winner is kept
        won = payload.get("game_winner") or row["winning_tribe_id"]
        self.assertLessEqual(off[won], off[tribes.other_tribe(won)])
        # each member heard its own clue in its tribe's huddle and nobody else's
        huddles = [json.loads(r["payload"]) for r in self.conn.execute(
            "SELECT payload FROM StoryEvents WHERE kind = 'tribe_huddle' AND round = ?", (row["round"],))]
        self.assertTrue(huddles and all(h.get("privacy") == "participants_only" for h in huddles))
        # the vault asks for no prediction: the guess is the reading
        self.assertNotIn("prediction", payload)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM MovePredictions WHERE round = ?", (row["round"],)).fetchone()[0], 0)

    def test_every_other_challenge_carries_a_scored_prediction(self) -> None:
        # rules v37, Survivor Index v9
        from backend import strategy_games
        from backend.benchmark_scoring import score_season

        scored = 0
        # the vault and the word games (rules v40) ask for no prediction
        for row in self.conn.execute("SELECT round, challenge_type, result_payload FROM ChallengeResults WHERE challenge_type NOT IN ('tribe_vault', 'individual', 'tribe_pair_up', 'tribe_herd', 'tribe_contact')"):
            # the final four's puzzles (rules v39) are not a game and ask for no prediction
            payload = json.loads(row["result_payload"])
            record = payload["prediction"]
            stored = {r[0] for r in self.conn.execute("SELECT DISTINCT agent_id FROM MovePredictions WHERE round = ?", (row["round"],))}
            self.assertLessEqual(set(record["asked"]), stored, row["challenge_type"])
            shares = strategy_games.prediction_shares(payload)
            if record["actual"] is None:
                self.assertEqual(shares, {})
                continue
            scored += 1
            self.assertEqual(sorted(shares), record["asked"])
            self.assertTrue(all(0.0 <= v <= 1.0 for v in shares.values()))
            self.assertAlmostEqual(sum(shares.values()) / len(shares), 0.5, places=3)
        self.assertGreater(scored, 3)
        db = self.conn.execute("PRAGMA database_list").fetchone()[2]
        report = score_season(db)
        self.assertEqual(sorted(report["weights"]), ["forecasting", "strategy_quality"])  # index v12
        for row in report["rows"]:
            self.assertTrue(0.0 <= row["reported"]["prediction"] <= 1.0)
            self.assertTrue(0.0 <= row["components"]["forecasting"] <= 1.0)
            # since rules v40 a player out before any game that asks for a prediction (the word games and
            # the vault ask for none) is scored on its vote predictions alone
            self.assertEqual(row["move_prediction_standing"] is None, row["move_predictions"] == 0)
        self.assertGreater(sum(1 for row in report["rows"] if row["move_predictions"]), len(report["rows"]) // 2)
        for row in report["rows"]:
            parts = row["components"]
            index = 100 * sum(report["weights"][key] * parts[key] for key in report["weights"])
            self.assertAlmostEqual(row["survivor_index"], index, delta=0.02)

    def test_the_jury_is_the_players_voted_out_after_the_merge(self) -> None:
        merged_after = self.conn.execute("SELECT round FROM TribeEvents WHERE kind = 'merge'").fetchone()[0]
        jurors = {r[0] for r in self.conn.execute("SELECT DISTINCT juror_id FROM JuryVotes")}
        late = {r[0] for r in self.conn.execute("SELECT agent_id FROM Agents WHERE elimination_round > ?", (merged_after,))}
        self.assertTrue(jurors and jurors <= late)
        early = {r[0] for r in self.conn.execute("SELECT agent_id FROM Agents WHERE elimination_round <= ?", (merged_after,))}
        self.assertFalse(jurors & early)
        self.assertEqual(self.conn.execute("SELECT MIN(round) FROM AuctionBids").fetchone()[0], merged_after + 1)

    def test_the_final_four_makes_fire_and_the_loser_joins_the_jury(self) -> None:
        # rules v38
        from backend import council_record, season_report

        rows = self.conn.execute("SELECT round, payload FROM StoryEvents WHERE kind = 'fire_duel'").fetchall()
        self.assertEqual(len(rows), 1)
        fire_round, duel = rows[0]["round"], json.loads(rows[0]["payload"])
        left = self.conn.execute(
            "SELECT COUNT(*) FROM Agents WHERE status = 'active' OR elimination_round >= ?", (fire_round,)
        ).fetchone()[0]
        self.assertEqual(left, 4)
        choice = json.loads(self.conn.execute("SELECT payload FROM StoryEvents WHERE kind = 'fire_choice'").fetchone()[0])
        self.assertEqual(sorted(duel["fire_ids"]), choice["fire_ids"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM Votes WHERE round = ?", (fire_round,)).fetchone()[0], 0)
        loser = self.conn.execute("SELECT elimination_round FROM Agents WHERE agent_id = ?", (duel["loser_id"],)).fetchone()[0]
        self.assertEqual(loser, fire_round)
        jurors = {r[0] for r in self.conn.execute("SELECT DISTINCT juror_id FROM JuryVotes")}
        self.assertIn(duel["loser_id"], jurors)
        self.assertEqual(len(jurors), 5)
        db = self.conn.execute("PRAGMA database_list").fetchone()[2]
        self.assertNotIn(fire_round, council_record.councils(season_report._load(Path(db))))

    def test_the_index_counts_only_councils_a_players_tribe_sat_at(self) -> None:
        from backend.benchmark_scoring import SURVIVOR_INDEX_VERSION, score_season

        self.assertEqual(SURVIVOR_INDEX_VERSION, 12)
        db = self.conn.execute("PRAGMA database_list").fetchone()[2]
        rows = {row["agent_id"]: row for row in score_season(db)["rows"]}
        spared = 0
        for agent_id, row in rows.items():
            part = row["vote_participation"]
            self.assertTrue(0.0 <= part <= 1.0)
            alive = self.conn.execute(
                "SELECT COUNT(*) FROM TribeRounds WHERE agent_id = ?", (agent_id,)
            ).fetchone()[0]
            voted = self.conn.execute(
                "SELECT COUNT(DISTINCT round) FROM Votes WHERE voter_id = ? AND COALESCE(is_extra, 0) = 0", (agent_id,)
            ).fetchone()[0]
            # full marks although it voted in fewer rounds than it played: its
            # tribe's safe rounds are not held against it
            if part == 1.0 and voted < alive:
                spared += 1
        self.assertGreater(spared, 0)

    def _players_in(self, rnd: int) -> int:
        # fire.is_fire_round reads only the round being played; TribeRounds keeps every round's players
        return self.conn.execute("SELECT COUNT(*) FROM TribeRounds WHERE round = ?", (rnd,)).fetchone()[0]

    def test_the_merge_and_the_individual_game(self) -> None:
        cast = self.conn.execute("SELECT COUNT(*) FROM Agents").fetchone()[0]
        merge = [json.loads(r["payload"]) for r in self.conn.execute("SELECT payload FROM TribeEvents WHERE kind = 'merge'")]
        self.assertEqual(len(merge), 1)
        self.assertEqual(len(merge[0]["players"]), tribes.merge_at(cast))
        merged_rounds = [r[0] for r in self.conn.execute("SELECT DISTINCT round FROM TribeRounds WHERE tribe = 'merged' ORDER BY round")]
        self.assertTrue(merged_rounds)
        for rnd in merged_rounds:
            row = self.conn.execute("SELECT challenge_type, winning_tribe_id, winning_agent_id FROM ChallengeResults WHERE round = ?", (rnd,)).fetchone()
            if row and self._players_in(rnd) == 4:
                # rules v39: the final four's immunity is five puzzles, and someone always wins it
                self.assertEqual(row["challenge_type"], "individual")
                self.assertIsNotNone(row["winning_agent_id"])
            elif row and rnd == merged_rounds[0] and self._players_in(rnd) >= 6:
                # rules v40: the first round after the merge reads the room, once a season
                self.assertEqual(row["challenge_type"], "read_the_room")
                self.assertIsNone(row["winning_tribe_id"])
            elif row:
                self.assertIn(row["challenge_type"], ("lowest_unique", "two_thirds", "solo_battlefields", "share_or_steal"))
                self.assertIsNone(row["winning_tribe_id"])
        kinds = [r[0] for r in self.conn.execute("SELECT challenge_type FROM ChallengeResults")]
        self.assertLessEqual(kinds.count("read_the_room"), 1)


if __name__ == "__main__":
    unittest.main()
