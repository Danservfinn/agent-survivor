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
    def test_the_puzzles_have_no_size_limit(self) -> None:
        self.assertEqual(challenge_bank.fire_step_sizes(1), {"knights": 14, "grid": 7, "ops": 30})
        self.assertEqual(challenge_bank.fire_step_sizes(100), {"knights": 212, "grid": 106, "ops": 1020})
        huge = challenge_bank.fire_ladder_puzzles(7, 1, 60)
        self.assertEqual(len(huge[0]["answer"]), 12 + 2 * 60)
        self.assertEqual({p["difficulty"] for p in huge}, {"master60", "master61", "master62", "master63", "master64"})

    def test_knights_have_exactly_one_answer(self) -> None:
        import re
        from itertools import product

        puzzle = challenge_bank._knights_unbounded(31, 1)
        names = [chr(ord("A") + i) for i in range(len(puzzle["answer"]))]
        idx = {n: i for i, n in enumerate(names)}

        def claim(text: str, w: tuple) -> bool:
            if m := re.fullmatch(r"(\w+) is a (knight|knave)\.", text):
                return w[idx[m[1]]] == (m[2] == "knight")
            if m := re.fullmatch(r"(\w+) and (\w+) are (the same kind|different kinds)\.", text):
                return (w[idx[m[1]]] == w[idx[m[2]]]) == (m[3] == "the same kind")
            if m := re.fullmatch(r"An (odd|even) number of (.+) are knights\.", text):
                odd = sum(w[idx[x]] for x in m[2].split(", ")) % 2 == 1
                return odd == (m[1] == "odd")
            m = re.fullmatch(r"At least one of (\w+) and (\w+) is a knave\.", text)
            return not (w[idx[m[1]]] and w[idx[m[2]]])

        said = [re.fullmatch(r'(\w+) says: "(.+)"', s).groups() for s in puzzle["test_input"]]
        fits = [w for w in product((True, False), repeat=len(names)) if all(claim(t, w) == w[idx[sp]] for sp, t in said)]
        self.assertEqual(len(fits), 1)
        self.assertEqual("".join("K" if x else "N" for x in fits[0]), puzzle["answer"])

    def test_the_stack_trace_answer_follows_the_prompt(self) -> None:
        import re

        for seed in range(5):
            puzzle = challenge_bank._stack_trace(seed, 3)
            stack = json.loads(re.search(r"starts as (\[[^\]]*\])", puzzle["prompt"])[1])
            for ins in puzzle["test_input"]:
                op, *arg = ins.split()
                if op == "push": stack.append(int(arg[0]))
                elif op == "pop": stack.pop()
                elif op == "dup": stack.append(stack[-1])
                elif op == "neg": stack[-1] = -stack[-1]
                elif op == "swap": stack[-1], stack[-2] = stack[-2], stack[-1]
                elif op == "rot": stack.append(stack.pop(-3))
                else:
                    b, a = stack.pop(), stack.pop()
                    p = a * b
                    stack.append({"add": a + b, "sub": a - b, "mul": (abs(p) % 1000) * (1 if p >= 0 else -1)}[op])
            self.assertEqual(stack, puzzle["answer"])
            self.assertTrue(challenge_bank.grade_answer(json.dumps(stack), puzzle["answer"]))

    def test_the_grid_count_is_exact(self) -> None:
        puzzle = challenge_bank._grid_paths(5, 1)
        rows = puzzle["test_input"].split(" / ")

        def count(r: int, c: int) -> int:
            if r >= len(rows) or c >= len(rows) or rows[r][c] == "#":
                return 0
            if (r, c) == (len(rows) - 1, len(rows) - 1):
                return 1
            return count(r + 1, c) + count(r, c + 1)

        self.assertEqual(count(0, 0), puzzle["answer"])

    def test_next_level_climbs_fast_steps_back_and_repeats(self) -> None:
        five = {"a": {"right": 5, "weighted": 15}, "b": {"right": 5, "weighted": 15}}
        none = {"a": {"right": 0, "weighted": 0}, "b": {"right": 0, "weighted": 0}}
        some = {"a": {"right": 2, "weighted": 3}, "b": {"right": 2, "weighted": 3}}
        played = []
        self.assertEqual(fire.next_level(3, played), 3)
        played.append({"level": 3, "scores": five}); self.assertEqual(fire.next_level(3, played), 4)
        played.append({"level": 4, "scores": five}); self.assertEqual(fire.next_level(3, played), 6)
        played.append({"level": 6, "scores": five}); self.assertEqual(fire.next_level(3, played), 10)
        played.append({"level": 10, "scores": none}); self.assertEqual(fire.next_level(3, played), 8)
        played.append({"level": 8, "scores": five}); self.assertEqual(fire.next_level(3, played), 9)
        played.append({"level": 9, "scores": some}); self.assertEqual(fire.next_level(3, played), 9)
        self.assertEqual(fire.next_level(0, [{"level": 0, "scores": none}]), 0)

    def test_a_replayed_fire_gets_new_puzzles(self) -> None:
        first = [p["puzzle_id"] for p in fire.duel_puzzles(7, 9, 0, 3)]
        again = [p["puzzle_id"] for p in fire.duel_puzzles(7, 9, 0, 3, replay=1)]
        self.assertNotEqual(first, again)
        self.assertEqual(fire._key(9, 0, 0), 1090)  # the first fire of a round keeps the v38 numbering

    def _duel(self, attempts, live=False):
        from backend import turn_controller as tc

        conn = sqlite3.connect(":memory:")
        with mock.patch.object(tc, "_season_seed", return_value=7), \
             mock.patch.object(tc, "first_ladder_level", return_value=3), \
             mock.patch.object(tc, "should_use_live_llm", return_value=live), \
             mock.patch.object(tc, "_agent_row", side_effect=lambda c, aid: {"agent_id": aid}), \
             mock.patch.object(tc, "_live_challenge_attempts", side_effect=lambda c, r, pz, pl, **k: attempts(r, pz, pl)), \
             mock.patch.object(tc, "_agent_name", side_effect=lambda c, aid: aid), \
             mock.patch.object(tc, "_deterministic_challenge_attempts", side_effect=attempts):
            return tc._run_duel(conn, 9, ["a", "b"])

    def test_the_duel_goes_on_until_one_gets_fewer_right(self) -> None:
        levels = []

        def attempts(round_number, puzzles, players):
            level = puzzles[0]["ladder_level"]
            levels.append(level)
            out = []
            for player in players:
                # both solve everything up to level 7; above it b solves one fewer than a
                right = 5 if level <= 7 else (3 if player["agent_id"] == "a" else 2)
                for rung in range(5):
                    out.append(mock.Mock(agent_id=player["agent_id"], rung_index=rung, is_correct=rung < right,
                                         thrown=False, answer="x", error=None))
            return out

        duel = self._duel(attempts, live=True)
        self.assertEqual(duel["loser_id"], "b")
        self.assertFalse(duel["drawn"])
        self.assertEqual(levels, [3, 4, 6, 10])

    def test_a_set_where_every_call_failed_stops_the_step(self) -> None:
        def attempts(round_number, puzzles, players):
            return [mock.Mock(agent_id=p["agent_id"], rung_index=r, is_correct=False, thrown=False, answer=None, error="timeout")
                    for p in players for r in range(5)]

        with self.assertRaises(RuntimeError):
            self._duel(attempts, live=True)

    def test_scripted_players_level_for_ever_end_only_in_offline_runs(self) -> None:
        def attempts(round_number, puzzles, players):
            return [mock.Mock(agent_id=p["agent_id"], rung_index=r, is_correct=r < 2, thrown=False, answer="x", error=None)
                    for p in players for r in range(5)]

        duel = self._duel(attempts, live=False)
        self.assertTrue(duel["drawn"] and duel["offline"])
        self.assertEqual(len(duel["sets"]), fire.OFFLINE_SET_LIMIT)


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
    CREATE TABLE TribeRounds (id INTEGER PRIMARY KEY, round INTEGER, agent_id TEXT, tribe TEXT);
    CREATE TABLE MovePredictions (id INTEGER PRIMARY KEY, round INTEGER, agent_id TEXT, label TEXT);
    CREATE TABLE ViewerState (season_id INTEGER, round INTEGER, phase TEXT, replay_index INTEGER, is_playing INTEGER, updated_at TEXT);
    """)
    # tribe rows: round 9's were written before round 9 began; round 10's after the fire
    c.executemany("INSERT INTO TribeRounds VALUES (?,?,?,?)", [
        (1, 9, "a1", "merged"), (2, 9, "a2", "merged"), (3, 9, "a3", "merged"), (4, 10, "a1", "merged"), (5, 10, "a2", "merged")])
    c.execute("INSERT INTO MovePredictions VALUES (1, 8, 'a1', 'vote')")
    c.execute("INSERT INTO ViewerState VALUES (1, 10, 'finale', 4, 1, '2026-12-01T03:45:19Z')")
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
               prompt("Ash", "AFTER the fire: I am in the final three"), {**prompt("Laurel", "Laurel before the fire"), "step": "memory_update"}]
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
        self.assertEqual(result["voided"], {"StoryEvents": 3, "Turns": 2, "RoundThoughts": 1, "Strategies": 1, "TribeRounds": 2})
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
        # no row of a later round is left, and the viewer is back at the fire's round
        self.assertEqual(c.execute("SELECT COUNT(*) FROM TribeRounds WHERE round > 9").fetchone()[0], 0)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM TribeRounds").fetchone()[0], 3)
        self.assertEqual(c.execute("SELECT round, phase, replay_index, is_playing FROM ViewerState").fetchone(), (9, "round", 0, 0))
        self.assertIn(("ViewerState", "before_replay"), audit)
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

    def test_notebooks_not_rewritten_must_match_the_prompt_log(self) -> None:
        p = fire_replay.plan(self.season)
        self.assertEqual(p["notebooks_matching"], ["a3"])
        self.assertEqual(p["problems"], [])

    def test_a_changed_notebook_with_no_call_after_the_fire_stops_the_replay(self) -> None:
        c = sqlite3.connect(self.season / "season.db")
        c.execute("UPDATE Agents SET confessional_memory = 'changed with no call' WHERE agent_id = 'a3'")
        c.commit()
        c.close()
        self.assertTrue(any("a3" in problem for problem in fire_replay.plan(self.season)["problems"]))

    def test_rows_of_the_fire_round_with_no_time_stop_the_replay(self) -> None:
        c = sqlite3.connect(self.season / "season.db")
        c.execute("INSERT INTO MovePredictions VALUES (2, 9, 'a1', 'vote')")
        c.commit()
        c.close()
        self.assertTrue(any("MovePredictions" in problem for problem in fire_replay.plan(self.season)["problems"]))

    def test_no_fire_no_replay(self) -> None:
        c = sqlite3.connect(self.season / "season.db")
        c.execute("DELETE FROM StoryEvents WHERE kind = 'fire_duel'")
        c.commit()
        c.close()
        with self.assertRaises(SystemExit):
            fire_replay.plan(self.season)


if __name__ == "__main__":
    unittest.main()
