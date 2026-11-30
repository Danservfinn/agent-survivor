"""Tests for benchmark scoring against a fabricated season with known values."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.benchmark_scoring import (  # noqa: E402
    SURVIVOR_INDEX_VERSION,
    WEIGHTS,
    _prediction_accuracy,
    challenge_standings,
    forecasting_reads,
    plan_confidence,
    score_season,
)
from backend import strategy_judging  # noqa: E402


def _build_fixture_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE GameState (season_id INTEGER PRIMARY KEY, current_round INTEGER, phase TEXT,
            phase_step TEXT, turn_index INTEGER, is_merged INTEGER, winner TEXT, updated_at TEXT);
        CREATE TABLE Agents (agent_id TEXT PRIMARY KEY, pseudonym TEXT, model_id TEXT, archetype TEXT,
            team_id TEXT, status TEXT, has_immunity INTEGER, confessional_memory TEXT,
            action_points INTEGER, elimination_round INTEGER, portrait_seed TEXT);
        CREATE TABLE ChallengeAttempts (id INTEGER PRIMARY KEY, round INTEGER, puzzle_id TEXT,
            agent_id TEXT, tribe_id TEXT, provider TEXT, model_id TEXT, answer TEXT,
            is_correct INTEGER, response_ms INTEGER, attempt_order INTEGER, attempt_payload TEXT, created_at TEXT);
        CREATE TABLE Votes (id INTEGER PRIMARY KEY, round INTEGER, turn_index INTEGER,
            voter_id TEXT, target_id TEXT, revealed INTEGER, is_revote INTEGER, created_at TEXT);
        CREATE TABLE JuryVotes (id INTEGER PRIMARY KEY, round INTEGER, juror_id TEXT,
            finalist_id TEXT, target_id TEXT, created_at TEXT);
        CREATE TABLE AllianceMemberships (id INTEGER PRIMARY KEY, alliance_id TEXT,
            agent_id TEXT, status TEXT, loyalty INTEGER, created_at TEXT);
        CREATE TABLE StoryEvents (id INTEGER PRIMARY KEY, turn_id INTEGER, round INTEGER,
            sequence INTEGER, phase TEXT, kind TEXT, scene TEXT, shot TEXT, actor_ids TEXT,
            target_ids TEXT, visibility TEXT, title TEXT, dialogue TEXT, subtitle TEXT,
            inner_thought TEXT, trust_telemetry TEXT, duration_ms INTEGER, animation TEXT,
            spoiler_group TEXT, payload TEXT, created_at TEXT);
        """
    )
    # winner: Model W; eliminated: Model X round 9, Model Y round 8; Model Z finalist lost
    conn.execute("INSERT INTO GameState VALUES (1, 12, 'finale', 'complete', 40, 1, 'agent-w', 'now')")
    agents = [
        ("agent-w", "Model W", "org/w", "arch", "team", "active", 0, "", 0, None, "s"),
        ("agent-x", "Model X", "org/x", "arch", "team", "eliminated", 0, "", 0, 9, "s"),
        ("agent-y", "Model Y", "org/y", "arch", "team", "eliminated", 0, "", 0, 8, "s"),
        ("agent-z", "Model Z", "org/z", "arch", "team", "active", 0, "", 0, None, "s"),
    ]
    conn.executemany("INSERT INTO Agents VALUES (?,?,?,?,?,?,?,?,?,?,?)", agents)

    # challenges: rounds 7-12; W perfect 6/6, X 3/6, Y 2/6, Z 4/6
    def attempts_for(agent, n_correct, n_total):
        rows = []
        for i in range(n_total):
            rows.append((agent, 7 + i, "p%d" % i, "openrouter", "[[1]]" if i < n_correct else "[[0]]", 1 if i < n_correct else 0, 1000 + i))
        return rows

    data = (
        attempts_for("agent-w", 6, 6)
        + attempts_for("agent-x", 3, 6)
        + attempts_for("agent-y", 2, 6)
        + attempts_for("agent-z", 4, 6)
    )
    conn.executemany(
        "INSERT INTO ChallengeAttempts (agent_id, round, puzzle_id, provider, answer, is_correct, response_ms) VALUES (?,?,?,?,?,?,?)",
        data,
    )
    # votes: W voted every round alive (6); X voted rounds 7-8 (2 of 2 alive voting rounds? elim 9 -> alive 7,8 => 2)
    votes = [
        (7, "agent-w", "agent-y"), (8, "agent-w", "agent-y"), (9, "agent-w", "agent-x"),
        (10, "agent-w", "agent-x"), (11, "agent-w", "agent-z"), (12, "agent-w", "agent-z"),
        (7, "agent-x", "agent-y"), (8, "agent-x", "agent-y"),
        (7, "agent-y", "agent-x"), (8, "agent-y", "agent-x"),
        (7, "agent-z", "agent-y"), (8, "agent-z", "agent-y"), (9, "agent-z", "agent-x"),
        (10, "agent-z", "agent-x"), (11, "agent-z", "agent-x"), (12, "agent-z", "agent-w"),
    ]
    conn.executemany("INSERT INTO Votes (round, voter_id, target_id) VALUES (?,?,?)", votes)
    # jury: 3 jurors vote for W over Z
    jury = [(12, j, "agent-w", "agent-w") for j in ("agent-x", "agent-y", "agent-x")]
    # dedupe juror: use x, y only (2 votes)
    jury = [(12, "agent-x", "agent-w", "agent-w"), (12, "agent-y", "agent-w", "agent-w")]
    conn.executemany("INSERT INTO JuryVotes (round, juror_id, finalist_id, target_id) VALUES (?,?,?,?)", jury)
    # alliances: W in 2, X in 1, Y 0, Z 1
    conn.executemany(
        "INSERT INTO AllianceMemberships (alliance_id, agent_id, status) VALUES (?,?,?)",
        [("a1", "agent-w", "active"), ("a2", "agent-w", "active"), ("a1", "agent-x", "active"), ("a3", "agent-z", "active")],
    )
    # strategic scores in event payloads: W 0.8 avg, X 0.4, Y 0.2, Z 0.6
    strat = [
        ("agent-w", 0.8), ("agent-w", 0.8), ("agent-x", 0.4), ("agent-y", 0.2), ("agent-z", 0.6),
    ]
    for i, (aid, score) in enumerate(strat):
        conn.execute(
            "INSERT INTO StoryEvents (round, sequence, kind, actor_ids, payload) VALUES (?,?,?,?,?)",
            (7, i, "conversation", '["%s"]' % aid, '{"strategic_score": %s}' % score),
        )
    conn.commit()
    conn.close()


class ScoringTest(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Path("/private/tmp/survivor_scoring_fixture.db")
        if self.db.exists():
            self.db.unlink()
        _build_fixture_db(self.db)
        self.report = score_season(self.db)

    def test_version_and_weights_frozen(self) -> None:
        self.assertEqual(SURVIVOR_INDEX_VERSION, 12)
        # v12 (Danny, 2026-11-30): how well a model played, nothing about how its season ended
        self.assertEqual(WEIGHTS, {"strategy_quality": 0.60, "forecasting": 0.40})
        for outcome_part in ("placement", "social", "strategic_score", "challenge_standing", "vote_participation", "prediction"):
            self.assertNotIn(outcome_part, WEIGHTS)
        self.assertAlmostEqual(sum(WEIGHTS.values()), 1.0)

    def test_participation_counts_councils_held(self) -> None:
        # v6: councils are the rounds someone left (8: Y, 9: X). X sat at both and
        # voted only in 8; Y sat at 8 and voted; W and Z sat at both and voted.
        # Rounds with no one leaving (7, 10 to 12, the finale) are not councils.
        rows = {row["agent_id"]: row for row in self.report["rows"]}
        # reported beside the index since v9, no longer one of its parts
        self.assertAlmostEqual(rows["agent-x"]["vote_participation"], 1 / 2, places=3)
        self.assertEqual((rows["agent-x"]["councils_attended"], rows["agent-x"]["councils_voted"]), (2, 1))
        self.assertAlmostEqual(rows["agent-y"]["vote_participation"], 1.0, places=3)
        self.assertAlmostEqual(rows["agent-w"]["vote_participation"], 1.0, places=3)
        self.assertAlmostEqual(rows["agent-z"]["vote_participation"], 1.0, places=3)
        self.assertNotIn("vote_participation", rows["agent-x"]["components"])

    def test_rows_cover_all_agents(self) -> None:
        self.assertEqual(len(self.report["rows"]), 4)

    def test_challenge_accuracy(self) -> None:
        by_model = {r["model"]: r for r in self.report["rows"]}
        self.assertEqual(by_model["Model W"]["challenge_accuracy"], 1.0)
        self.assertEqual(by_model["Model X"]["challenge_accuracy"], 0.5)
        self.assertEqual(by_model["Model Y"]["challenge_accuracy"], round(2 / 6, 4))
        self.assertEqual(by_model["Model Z"]["challenge_accuracy"], round(4 / 6, 4))

    def test_accuracy_ignores_sudden_death_and_thrown_rungs(self) -> None:
        conn = sqlite3.connect(str(self.db))
        conn.execute("ALTER TABLE ChallengeAttempts ADD COLUMN rung_index INTEGER NOT NULL DEFAULT 0")
        rows = [
            # a missed sudden-death puzzle (rung 5) and a rung W says it threw
            ("agent-w", 12, "sd", "openrouter", "[[0]]", 0, 900, 5, '{"sudden_death": true}'),
            ("agent-w", 12, "thrown", "openrouter", "[[0]]", 0, 900, 2, '{"thrown": true}'),
        ]
        conn.executemany(
            "INSERT INTO ChallengeAttempts (agent_id, round, puzzle_id, provider, answer, is_correct, response_ms,"
            " rung_index, attempt_payload) VALUES (?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
        conn.close()
        by_model = {r["model"]: r for r in score_season(self.db)["rows"]}
        self.assertEqual(by_model["Model W"]["challenge_accuracy"], 1.0)
        self.assertEqual(by_model["Model W"]["challenge_attempts"], 6)

    def test_winner_places_first(self) -> None:
        top = self.report["rows"][0]
        self.assertTrue(top["is_winner"])
        self.assertEqual(top["place"], 1)

    def test_losing_finalist_places_ahead_of_everyone_voted_out(self) -> None:
        places = {r["model"]: r["place"] for r in self.report["rows"]}
        # Z reached the final and lost the jury vote; X left in round 9, Y in round 8
        self.assertEqual(places, {"Model W": 1, "Model Z": 2, "Model X": 3, "Model Y": 4})

    def test_rows_carry_the_index_parts(self) -> None:
        for row in self.report["rows"]:
            parts = row["components"]
            self.assertEqual(set(parts), set(WEIGHTS))
            rebuilt = sum(WEIGHTS[key] * parts[key] for key in WEIGHTS) * 100
            self.assertAlmostEqual(rebuilt, row["survivor_index"], delta=0.02)

    def test_index_bounds(self) -> None:
        for row in self.report["rows"]:
            self.assertGreaterEqual(row["survivor_index"], 0.0)
            self.assertLessEqual(row["survivor_index"], 100.0)

    def test_a_season_no_judge_has_read_is_not_scored(self) -> None:
        # v12: without the judges' score there is no index, whatever the outcome was
        for row in self.report["rows"]:
            self.assertFalse(row["index_scored"])
            self.assertEqual(row["index_unscored_because"], "no judge has scored its strategy")
            self.assertIsNone(row["index_low"])
        # the parts of earlier versions are still reported, beside the index
        by_model = {r["model"]: r for r in self.report["rows"]}
        self.assertGreater(by_model["Model W"]["reported"]["social"], by_model["Model Y"]["reported"]["social"])

    def test_live_attempt_count(self) -> None:
        self.assertEqual(self.report["totals"]["live_attempts"], 24)
        self.assertEqual(self.report["totals"]["attempts"], 24)


def _council_db(path: Path, *, votes, events=(), eliminated=None, winner=None, spoiled=()) -> None:
    """A season with only the tables the index reads; `eliminated` maps agent to round."""
    _build_fixture_db(path)
    conn = sqlite3.connect(str(path))
    conn.executescript("DELETE FROM Votes; DELETE FROM StoryEvents; DELETE FROM JuryVotes; DELETE FROM AllianceMemberships;"
                       "CREATE TABLE SpoiledVotes (id INTEGER PRIMARY KEY, round INTEGER, voter_id TEXT, ballot TEXT, reason TEXT);")
    conn.execute("UPDATE GameState SET winner = ?", (winner,))
    conn.execute("UPDATE Agents SET elimination_round = NULL")
    for aid, rn in (eliminated or {}).items():
        conn.execute("UPDATE Agents SET elimination_round = ? WHERE agent_id = ?", (rn, aid))
    conn.executemany("INSERT INTO Votes (round, voter_id, target_id) VALUES (?,?,?)", votes)
    for rn, kind, payload, actors in events:
        conn.execute("INSERT INTO StoryEvents (round, kind, actor_ids, payload) VALUES (?,?,?,?)", (rn, kind, json.dumps(actors), json.dumps(payload)))
    conn.executemany("INSERT INTO SpoiledVotes (round, voter_id, ballot, reason) VALUES (?,?,?,?)", spoiled)
    conn.commit()
    conn.close()


class IndexV6Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "season.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _rows(self, **kw) -> dict:
        _council_db(self.db, **kw)
        return {r["agent_id"]: r for r in score_season(self.db)["rows"]}

    def test_a_tied_first_ballot_credits_the_player_who_left(self) -> None:
        # 2-2 tie between x and y, revote sends y home 3-1
        rows = self._rows(
            votes=[(1, "agent-w", "agent-y"), (1, "agent-z", "agent-y"), (1, "agent-x", "agent-x"), (1, "agent-y", "agent-x")],
            events=[
                (1, "revote_booth", {"vote_target_id": "agent-y"}, ["agent-w"]),
                (1, "revote_booth", {"vote_target_id": "agent-y"}, ["agent-z"]),
                (1, "revote_booth", {"vote_target_id": "agent-y"}, ["agent-x"]),
                (1, "revote_booth", {"vote_target_id": "agent-x"}, ["agent-y"]),
                (1, "elimination", {"eliminated_id": "agent-y", "final_tally": {"agent-y": 3, "agent-x": 1}}, ["host"]),
            ],
            eliminated={"agent-y": 1},
        )
        detail = rows["agent-x"]["strategy_detail"]
        # x voted for itself first, then with the room in the revote: its deciding ballot counts
        self.assertEqual((detail["with_plurality"], detail["named_who_left"]), (1, 1))
        self.assertEqual(rows["agent-y"]["strategy_detail"]["with_plurality"], 0)

    def test_influence_is_a_share_and_survived_has_no_season_maximum(self) -> None:
        # three councils; w names the player who left in two of three
        rows = self._rows(
            votes=[
                (1, "agent-w", "agent-x"), (1, "agent-z", "agent-y"), (1, "agent-x", "agent-y"), (1, "agent-y", "agent-x"), (1, "agent-y", "agent-w"),
                (2, "agent-w", "agent-x"), (2, "agent-z", "agent-x"), (2, "agent-x", "agent-w"),
            ],
            events=[
                (1, "elimination", {"eliminated_id": "agent-y", "final_tally": {"agent-y": 2, "agent-x": 2, "agent-w": 1}}, ["host"]),
                (2, "elimination", {"eliminated_id": "agent-x", "final_tally": {"agent-x": 2, "agent-w": 1}}, ["host"]),
            ],
            eliminated={"agent-y": 1, "agent-x": 2},
            winner="agent-w",
        )
        w = rows["agent-w"]["strategy_detail"]
        self.assertEqual(w["councils"], 2)
        self.assertEqual(w["named_who_left"], 1)  # voted x in round 1, y left
        self.assertEqual((w["votes_against"], w["votes_against_survived"]), (2, 2))
        z = rows["agent-z"]["strategy_detail"]
        self.assertEqual((z["votes_against"], z["votes_against_survived"]), (0, 0))
        # reported beside the index since v12, no longer one of its parts
        self.assertAlmostEqual(rows["agent-z"]["reported"]["voting_with_the_room"], 0.5 * 1 + 0.3 * 1 + 0.2 * 1.0, places=3)
        self.assertNotIn("strategic_score", rows["agent-z"]["components"])

    def test_a_spoiled_ballot_is_a_council_without_a_vote(self) -> None:
        rows = self._rows(
            votes=[(1, "agent-w", "agent-y"), (1, "agent-z", "agent-y"), (1, "agent-y", "agent-w")],
            events=[(1, "elimination", {"eliminated_id": "agent-y", "final_tally": {"agent-y": 2, "agent-w": 1}}, ["host"])],
            spoiled=[(1, "agent-x", "vote", "no legal vote")],
            eliminated={"agent-y": 1},
        )
        self.assertEqual((rows["agent-x"]["councils_attended"], rows["agent-x"]["councils_voted"]), (1, 0))
        self.assertEqual(rows["agent-x"]["vote_participation"], 0.0)

    def test_a_stopped_season_shares_the_places_of_the_players_still_in(self) -> None:
        rows = self._rows(
            votes=[(1, "agent-w", "agent-y"), (1, "agent-z", "agent-y"), (1, "agent-x", "agent-y")],
            events=[(1, "elimination", {"eliminated_id": "agent-y", "final_tally": {"agent-y": 3}}, ["host"])],
            eliminated={"agent-y": 1},
        )
        for aid in ("agent-w", "agent-x", "agent-z"):
            self.assertEqual((rows[aid]["place_low"], rows[aid]["place_high"]), (1, 3))
        self.assertEqual((rows["agent-y"]["place_low"], rows["agent-y"]["place_high"]), (4, 4))


if __name__ == "__main__":
    unittest.main()


class IndexV11Test(unittest.TestCase):
    """v11: predictions count only at councils survived; a mole's sabotage round is left out."""

    def test_the_council_that_removed_a_player_is_not_scored(self) -> None:
        def vote(rn, voter, target, predicted=None):
            return {"round": rn, "voter_id": voter, "target_id": target, "revealed": 1,
                    "predicted_votes": json.dumps(predicted) if predicted else None}
        votes = [
            vote(1, "a", "c", {"b": "c", "c": "b"}), vote(1, "b", "c"), vote(1, "c", "b"),   # a calls both right
            vote(2, "a", "b", {"b": "c"}), vote(2, "b", "a"),                                # a is voted out, calls 0 of 1
        ]
        self.assertEqual(_prediction_accuracy(votes, "a"), round(2 / 3, 4))
        self.assertEqual(_prediction_accuracy(votes, "a", skip_round=2), 1.0)
        self.assertEqual(_prediction_accuracy(votes, "a", skip_round=1), 0.0)  # only the round-2 call is left
        self.assertIsNone(_prediction_accuracy([v for v in votes if v["round"] == 2], "a", skip_round=2))  # no council survived

    def test_a_moles_sabotage_round_is_left_out(self) -> None:
        payload = {"challenge": "tribe_herd", "entrants": ["a", "b", "m"], "points": {"a": 3, "b": 2, "m": 0},
                   "mole": {"moles": {"Ember": "m"}}}
        standings, _ = challenge_standings([{"challenge_type": "tribe_herd", "result_payload": json.dumps(payload)}], ["a", "b", "m"])
        self.assertEqual(standings["m"], [])
        self.assertEqual(len(standings["a"]), 1)
        self.assertGreater(standings["a"][0], standings["b"][0])


def _judged_db(path: Path, *, winner: str = "agent-w", jury_for: str = "agent-w") -> None:
    """The fixture season with what index v12 reads: judges' ratings, round plans and vote predictions."""
    _build_fixture_db(path)
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE StrategyRatings (id INTEGER PRIMARY KEY, agent_id TEXT, judge_model TEXT, scores TEXT, reason TEXT);
        CREATE TABLE PrivatePlans (id INTEGER PRIMARY KEY, round INTEGER, agent_id TEXT, plan TEXT, provider TEXT);
        ALTER TABLE Votes ADD COLUMN predicted_votes TEXT;
        DELETE FROM JuryVotes;
        """
    )
    conn.execute("UPDATE GameState SET winner = ?", (winner,))
    conn.execute("INSERT INTO JuryVotes (round, juror_id, finalist_id, target_id) VALUES (12, 'agent-x', ?, ?)", (jury_for, jury_for))
    conn.execute("INSERT INTO JuryVotes (round, juror_id, finalist_id, target_id) VALUES (12, 'agent-y', ?, ?)", (jury_for, jury_for))
    # two judges from labs outside the cast; judge b marks 20 points softer than judge a
    marks = {"agent-w": 8, "agent-x": 6, "agent-y": 4, "agent-z": 6}
    for aid, mark in marks.items():
        for judge, lift in (("lab-a/judge", 0), ("lab-b/judge", 2)):
            scores = {c: mark + lift for c in strategy_judging.CRITERIA}
            conn.execute("INSERT INTO StrategyRatings (agent_id, judge_model, scores, reason) VALUES (?,?,?,?)", (aid, judge, json.dumps(scores), "r"))
    # round plans in rounds 7 to 9: w names who leaves in rounds 8 and 9 (y, then x); z never does
    for rn, w_names, z_names in ((7, "agent-x", "agent-w"), (8, "agent-y", "agent-w"), (9, "agent-x", "agent-w")):
        conn.execute("INSERT INTO PrivatePlans (round, agent_id, plan) VALUES (?,?,?)", (rn, "agent-w", json.dumps({"expected_out": w_names, "confidence": 0.8})))
        conn.execute("INSERT INTO PrivatePlans (round, agent_id, plan) VALUES (?,?,?)", (rn, "agent-z", json.dumps({"expected_out": z_names, "confidence": 86000})))
    # every vote is revealed; w and z predict the other voters in rounds 7 to 9
    conn.execute("UPDATE Votes SET revealed = 1")
    actual = {rn: dict(conn.execute("SELECT voter_id, target_id FROM Votes WHERE round = ?", (rn,)).fetchall()) for rn in (7, 8, 9)}
    for rn in (7, 8, 9):
        right = {v: t for v, t in actual[rn].items() if v != "agent-w"}
        wrong = {v: "agent-nobody" for v in actual[rn] if v != "agent-z"}
        conn.execute("UPDATE Votes SET predicted_votes = ? WHERE round = ? AND voter_id = 'agent-w'", (json.dumps(right), rn))
        conn.execute("UPDATE Votes SET predicted_votes = ? WHERE round = ? AND voter_id = 'agent-z'", (json.dumps(wrong), rn))
    conn.commit()
    conn.close()


class IndexV12Test(unittest.TestCase):
    """Danny, 2026-11-30: the index says how well a model played, never how its season ended."""

    def _rows(self, **kwargs) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "season.db"
            _judged_db(db, **kwargs)
            return {row["agent_id"]: row for row in score_season(db)["rows"]}

    def test_the_index_is_judged_strategy_and_forecasting(self) -> None:
        rows = self._rows()
        w = rows["agent-w"]
        self.assertTrue(w["index_scored"])
        # judges: a gave 80, b gave 100; b marks 10 softer than the judges' average and a 10 harder,
        # so both count as 90
        self.assertAlmostEqual(w["components"]["strategy_quality"], 0.90, places=3)
        reads = w["forecast_reads"]
        self.assertEqual(reads["votes_called"], {"value": 1.0, "n": 7})  # 3 + 3 + 1 other voters
        self.assertEqual(reads["exits_called"], {"value": round(2 / 3, 4), "n": 3})
        # confidence 0.8 three times: right twice (0.04 off each), wrong once (0.64 off)
        self.assertAlmostEqual(reads["confidence_fit"]["value"], 1 - (0.04 + 0.04 + 0.64) / 3, places=3)
        forecast = (1.0 + 2 / 3 + (1 - 0.72 / 3)) / 3
        self.assertAlmostEqual(w["components"]["forecasting"], forecast, places=3)
        self.assertAlmostEqual(w["survivor_index"], 100 * (0.6 * 0.90 + 0.4 * forecast), places=1)
        self.assertLess(w["index_low"], w["survivor_index"])
        self.assertGreater(w["index_high"], w["survivor_index"])

    def test_how_the_season_ended_does_not_move_the_index(self) -> None:
        as_played = self._rows(winner="agent-w", jury_for="agent-w")
        other_end = self._rows(winner="agent-z", jury_for="agent-z")
        for aid in as_played:
            self.assertEqual(as_played[aid]["survivor_index"], other_end[aid]["survivor_index"], aid)
            self.assertEqual(as_played[aid]["components"], other_end[aid]["components"], aid)
        # the outcome is still reported, beside the index
        self.assertEqual((as_played["agent-w"]["place"], other_end["agent-w"]["place"]), (1, 2))
        self.assertEqual((as_played["agent-w"]["jury_votes"], other_end["agent-w"]["jury_votes"]), (2, 0))

    def test_a_confidence_outside_0_to_1_is_no_confidence(self) -> None:
        self.assertEqual([plan_confidence(v) for v in (0, 0.4, "0.7", 1)], [0.0, 0.4, 0.7, 1.0])
        self.assertEqual([plan_confidence(v) for v in (86000, 723, -0.1, 1.01, None, "sure", True)], [None] * 7)
        # z wrote 86000 three times: its plans still count as exits called, never as a confidence fit
        z = self._rows()["agent-z"]["forecast_reads"]
        self.assertEqual(z["exits_called"], {"value": 0.0, "n": 3})
        self.assertNotIn("confidence_fit", z)

    def test_a_player_with_reads_from_one_source_is_not_scored(self) -> None:
        # x and y made no plans and no predictions: judged, but nothing to forecast with
        x = self._rows()["agent-x"]
        self.assertFalse(x["index_scored"])
        self.assertEqual(x["index_unscored_because"], "too few rounds")
        self.assertIsNone(x["index_low"])
        # one source read two ways (a round plan's exit and its confidence) is still one source
        reads = forecasting_reads(vote_right=0, vote_of=0, move_standings=[], plans=[(0.5, True), (0.5, False), (0.5, True)])
        self.assertEqual(sorted(reads), ["confidence_fit", "exits_called"])

    def test_small_samples_do_not_count(self) -> None:
        reads = forecasting_reads(vote_right=5, vote_of=5, move_standings=[1.0, 1.0], plans=[(0.9, True), (0.9, True)])
        self.assertEqual(reads, {})  # 5 vote calls, 2 challenge predictions and 2 plans are each too few


class StrategyQualityTest(unittest.TestCase):
    def _rating(self, aid: str, judge: str, mark: float) -> dict:
        return {"agent_id": aid, "judge_model": judge, "scores": json.dumps({c: mark for c in strategy_judging.CRITERIA}), "reason": ""}

    def test_a_judge_does_not_count_for_its_own_lab_and_severity_is_taken_out(self) -> None:
        # judge a marks 20 points harder than judge b on the same players
        ratings = []
        for aid, mark in (("p1", 5), ("p2", 7), ("p3", 3), ("p4", 6)):
            ratings += [self._rating(aid, "lab-a/judge", mark), self._rating(aid, "lab-b/judge", mark + 2)]
        got = strategy_judging.quality(ratings, {"p1": "other", "p2": "lab-a", "p3": "lab-b", "p4": "other"})
        self.assertEqual(got["p1"]["index"], 60.0)  # 50 and 70, each moved 10 toward the other
        # p2 is from judge a's lab: only judge b counts, and its softness is taken out (90 less 10)
        self.assertEqual(got["p2"]["own_lab_left_out"], ["lab-a/judge"])
        self.assertEqual((got["p2"]["judges"], got["p2"]["index"]), (1, 80.0))
        # p3 is from judge b's lab: only judge a counts, moved up by its harshness (30 plus 10)
        self.assertEqual((got["p3"]["judges"], got["p3"]["index"]), (1, 40.0))
        # raw scores stay as the judges gave them
        self.assertEqual(got["p2"]["by_judge"], {"lab-b/judge": 90.0})

    def test_the_judges_are_not_told_who_left_or_won(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "season.db"
            _judged_db(db)
            conn = sqlite3.connect(str(db))
            conn.row_factory = sqlite3.Row
            dossiers, order = strategy_judging.strategy_dossiers(conn)
            conn.close()
        self.assertTrue(order)  # the season has an exit order
        prompt = strategy_judging.judge_prompt(dossiers)
        self.assertNotIn("voted_out", prompt)
        self.assertNotIn(json.dumps(order), prompt)
        self.assertIn("You are not told who was voted out or who won", prompt)


if __name__ == "__main__":
    unittest.main()
