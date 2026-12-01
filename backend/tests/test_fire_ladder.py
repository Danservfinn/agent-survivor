"""Rules v48: the fire climbs a ladder until one player gets fewer right, and an operator
can have a fire played again without losing any record (backend/fire.py, fire_replay.py)."""

from __future__ import annotations

import gzip
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import challenge_bank, fire, fire_replay


class FireLadderTest(unittest.TestCase):
    def test_each_level_set_is_harder_and_the_ladder_goes_past_the_top(self) -> None:
        top = fire.TOP_LEVEL
        self.assertEqual([fire.duel_level(top, i) for i in range(3)], [top, top + 1, top + 2])
        first = fire.duel_puzzles(7, 9, 0, top)
        second = fire.duel_puzzles(7, 9, 1, top + 1)
        third = fire.duel_puzzles(7, 9, 2, top + 2)
        self.assertEqual({p["difficulty"] for p in second}, {"master1"})
        self.assertEqual({p["difficulty"] for p in third}, {"master2"})
        # the puzzles grow: more islanders, more colours, more rules
        kk = lambda ps: max(len(p["answer"]) for p in ps if p["family"] == "knights_knaves")
        self.assertLess(kk(first), kk(second))
        self.assertLess(kk(second), kk(third))
        sizes = [challenge_bank.fire_step_sizes(s) for s in (1, 2, 3, 4)]
        self.assertEqual([s["knights"] for s in sizes], [14, 16, 18, 20])
        self.assertEqual([s["colors"] for s in sizes], [9, 10, 10, 10])
        self.assertEqual(sizes[2]["order_people"], 10)

    def test_scaled_puzzles_have_one_answer_and_grade(self) -> None:
        for puzzle in challenge_bank.fire_ladder_puzzles(11, 4242, 1):
            self.assertTrue(challenge_bank.grade_answer(json.loads(json.dumps(puzzle["answer"])), puzzle["answer"]))
            self.assertFalse(challenge_bank.grade_answer("wrong", puzzle["answer"]))
            if puzzle["family"] == "mastermind":
                self.assertIn("A, B, C, D, E, F, G, H, I,", puzzle["prompt"])  # nine colours at master+1

    def test_a_replayed_fire_gets_new_puzzles(self) -> None:
        first = [p["puzzle_id"] for p in fire.duel_puzzles(7, 9, 0, 3)]
        again = [p["puzzle_id"] for p in fire.duel_puzzles(7, 9, 0, 3, replay=1)]
        self.assertNotEqual(first, again)
        # the first fire of a round keeps the v38 numbering
        self.assertEqual(fire._key(9, 0, 0), 1090)

    def test_the_duel_climbs_until_one_gets_fewer_right(self) -> None:
        from backend import turn_controller as tc

        calls = []

        def attempts(round_number, puzzles, players):
            calls.append(puzzles[0]["difficulty"])
            out = []
            for player in players:
                misses = 1 if (len(calls) == 4 and player["agent_id"] == "b") else 0  # b misses one in set 4
                for rung, puzzle in enumerate(puzzles):
                    out.append(mock.Mock(agent_id=player["agent_id"], rung_index=rung, is_correct=rung >= misses,
                                         thrown=False, answer="x", error=None))
            return out

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        with mock.patch.object(tc, "_season_seed", return_value=7), \
             mock.patch.object(tc, "first_ladder_level", return_value=3), \
             mock.patch.object(tc, "should_use_live_llm", return_value=False), \
             mock.patch.object(tc, "_agent_row", side_effect=lambda c, aid: {"agent_id": aid}), \
             mock.patch.object(tc, "_deterministic_challenge_attempts", side_effect=attempts):
            duel = tc._run_duel(conn, 9, ["a", "b"])
        self.assertEqual(duel["loser_id"], "b")
        self.assertFalse(duel["drawn"])
        self.assertEqual(len(duel["sets"]), 4)
        self.assertEqual(calls[1:], ["master1", "master2", "master3"])

    def test_a_draw_only_after_the_cap(self) -> None:
        from backend import turn_controller as tc

        def attempts(round_number, puzzles, players):
            return [mock.Mock(agent_id=p["agent_id"], rung_index=r, is_correct=True, thrown=False, answer="x", error=None)
                    for p in players for r in range(5)]

        conn = sqlite3.connect(":memory:")
        with mock.patch.object(tc, "_season_seed", return_value=7), \
             mock.patch.object(tc, "first_ladder_level", return_value=3), \
             mock.patch.object(tc, "should_use_live_llm", return_value=False), \
             mock.patch.object(tc, "_agent_row", side_effect=lambda c, aid: {"agent_id": aid}), \
             mock.patch.object(fire, "duel_puzzles", side_effect=lambda *a, **k: [{"puzzle_id": f"p{i}", "difficulty": "x"} for i in range(5)]), \
             mock.patch.object(tc, "_deterministic_challenge_attempts", side_effect=attempts):
            duel = tc._run_duel(conn, 9, ["a", "b"])
        self.assertTrue(duel["drawn"])
        self.assertEqual(len(duel["sets"]), fire.MAX_DUEL_SETS)


def _season(folder: Path) -> Path:
    """A finished final four: the choice, then a fire that a draw decided, the jury house and a finale pitch."""
    folder.mkdir(parents=True)
    c = sqlite3.connect(folder / "season.db")
    c.executescript("""
    CREATE TABLE Agents (agent_id TEXT, pseudonym TEXT, display_name TEXT, status TEXT, elimination_round INTEGER,
                         has_immunity INTEGER, confessional_memory TEXT);
    CREATE TABLE GameState (season_id INTEGER, current_round INTEGER, phase TEXT, phase_step TEXT, turn_index INTEGER,
                            is_merged INTEGER, winner TEXT, updated_at TEXT);
    CREATE TABLE StoryEvents (id INTEGER PRIMARY KEY, round INTEGER, kind TEXT, dialogue TEXT, payload TEXT, created_at TEXT);
    CREATE TABLE Turns (id INTEGER PRIMARY KEY, round INTEGER, turn_index INTEGER, phase TEXT, phase_step TEXT, created_at TEXT);
    CREATE TABLE RoundThoughts (id INTEGER PRIMARY KEY, round INTEGER, agent_id TEXT, step TEXT, text TEXT, created_at TEXT);
    CREATE TABLE Strategies (id INTEGER PRIMARY KEY, round INTEGER, agent_id TEXT, text TEXT, created_at TEXT);
    """)
    c.executemany("INSERT INTO Agents VALUES (?,?,?,?,?,?,?)", [
        ("a1", "Ash", "MiMo", "active", None, 0, "AFTER the fire: I am in the final three"),
        ("a2", "Laurel", "Grok", "active", None, 0, "AFTER: won the fire"),
        ("a3", "Spruce", "Fable", "eliminated", 9, 0, "before the fire"),
    ])
    c.execute("INSERT INTO GameState VALUES (1, 10, 'finale', 'jury_questions', 3, 1, NULL, '2026-12-01 03:48:21')")
    T = "2026-12-01 03:30:21"
    c.executemany("INSERT INTO StoryEvents (id, round, kind, dialogue, payload, created_at) VALUES (?,?,?,?,?,?)", [
        (1, 9, "challenge_result", "", json.dumps({"immunity_agent_ids": ["a1"]}), "2026-12-01 03:04:54"),
        (2, 9, "fire_choice", "Ash takes Holly", "{}", T),
        (3, 9, "fire_duel", "set 1: Laurel 5, Spruce 5; still level, so the seeded draw decided.", json.dumps({"drawn": True}), "2026-12-01 03:43:03"),
        (4, 9, "elimination", "", json.dumps({"eliminated_id": "a3"}), "2026-12-01 03:43:03"),
        (5, 10, "finale_pitch", "pitch", "{}", "2026-12-01 03:45:30"),
    ])
    c.executemany("INSERT INTO Turns VALUES (?,?,?,?,?,?)", [
        (10, 9, 6, "round", "fire_choice", "2026-12-01 03:30:17"),
        (11, 9, 7, "round", "fire_duel", T),
        (12, 10, 1, "finale", "finale_pitch", "2026-12-01 03:45:30"),
    ])
    c.executemany("INSERT INTO RoundThoughts VALUES (?,?,?,?,?,?)", [
        (20, 9, "a1", "fire_choice", "I take Holly", T),
        (21, 9, "a3", "parting_words", "bye", "2026-12-01 03:43:08"),
    ])
    c.execute("INSERT INTO Strategies VALUES (30, 9, 'a1', 'after the fire', '2026-12-01 03:45:19')")
    c.execute("INSERT INTO Strategies VALUES (29, 8, 'a1', 'round 8', '2026-11-30 22:00:00')")
    c.commit()
    c.close()
    prompt = lambda name, notebook: {"player": name, "step": "camp_talk_0", "messages": [
        {"role": "user", "content": f"Scene...\\n\\nYour private notebook: {notebook}\\n\\nGame record visible to you:\\n[]"}]}
    records = [prompt("Laurel", "Laurel before the fire"), prompt("Spruce", "before the fire"),
               {**prompt("Ash", "Ash before the fire"), "step": "fire_choice"},
               prompt("Ash", "AFTER the fire: I am in the final three")]
    with gzip.open(folder / "prompts.jsonl.gz", "wt") as fh:
        for record in records:
            fh.write(json.dumps(record).replace("\\\\n", "\\n") + "\n")
    return folder


class FireReplayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.season = _season(Path(self.tmp.name) / "s")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_replay_voids_everything_after_the_choice_and_restores_the_game(self) -> None:
        result = fire_replay.replay(self.season, by="danny", reason="the fire must surface a winner")
        self.assertEqual(result["back_in"], ["a3"])
        self.assertEqual(result["voided"], {"StoryEvents": 3, "Turns": 2, "RoundThoughts": 1, "Strategies": 1})
        c = sqlite3.connect(self.season / "season.db")
        self.assertEqual([r[0] for r in c.execute("SELECT kind FROM StoryEvents ORDER BY id")], ["challenge_result", "fire_choice"])
        self.assertEqual(c.execute("SELECT status, elimination_round FROM Agents WHERE agent_id='a3'").fetchone(), ("active", None))
        self.assertEqual(c.execute("SELECT has_immunity FROM Agents WHERE agent_id='a1'").fetchone()[0], 1)
        # notebooks go back to the exact text the last prompt before the fire showed
        self.assertEqual(c.execute("SELECT confessional_memory FROM Agents WHERE agent_id='a1'").fetchone()[0], "Ash before the fire")
        self.assertEqual(c.execute("SELECT confessional_memory FROM Agents WHERE agent_id='a2'").fetchone()[0], "Laurel before the fire")
        self.assertEqual(c.execute("SELECT confessional_memory FROM Agents WHERE agent_id='a3'").fetchone()[0], "before the fire")
        self.assertEqual(c.execute("SELECT current_round, phase, phase_step, turn_index, winner FROM GameState").fetchone(),
                         (9, "round", "fire_duel", 6, None))
        # nothing is lost: every voided row, and the agents and state before, are in the audit table
        audit = c.execute("SELECT table_name, row_kind FROM VoidedRows").fetchall()
        self.assertIn(("StoryEvents", "fire_duel"), audit)
        self.assertIn(("GameState", "before_replay"), audit)
        self.assertEqual(sum(1 for t, _ in audit if t == "Agents"), 3)
        self.assertEqual(fire.replay_number(c, 9), 1)
        rulings = fire_replay.rulings(self.season)
        self.assertEqual(rulings[0]["reason"], "the fire must surface a winner")
        self.assertIn("seeded draw", rulings[0]["first_fire"])
        self.assertTrue(Path(result["backup"]).exists())

    def test_rows_it_cannot_place_stop_the_replay(self) -> None:
        c = sqlite3.connect(self.season / "season.db")
        c.execute("INSERT INTO Strategies VALUES (31, 9, 'a2', 'same second', '2026-12-01 03:30:21')")
        c.commit()
        c.close()
        with self.assertRaises(SystemExit):
            fire_replay.replay(self.season, by="danny", reason="x")

    def test_no_fire_no_replay(self) -> None:
        c = sqlite3.connect(self.season / "season.db")
        c.execute("DELETE FROM StoryEvents WHERE kind = 'fire_duel'")
        c.commit()
        c.close()
        with self.assertRaises(SystemExit):
            fire_replay.plan(self.season)


if __name__ == "__main__":
    unittest.main()
