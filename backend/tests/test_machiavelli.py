"""How Machiavellian an agent was (Danny, 2026-11-30): how much it deceived, whether its deceptions
went its way, and whether the others caught it, kept apart and taken from the record."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend import database
from backend.season_character import _clip, _machiavelli


class MachiavelliTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(tmp.name) / "s.db"
        self.addCleanup(setattr, database, "DATABASE_PATH", original)
        database.seed_demo(reset=True, roster_preset="cheap_recent_openrouter")
        self.conn = database.get_db_connection()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.addCleanup(self.conn.close)
        rows = self.conn.execute("SELECT agent_id, pseudonym FROM Agents ORDER BY agent_id").fetchall()
        self.ids = [r[0] for r in rows]
        self.names = {r[0]: r[1] for r in rows}
        self.me, self.a, self.b, self.c = self.ids[:4]
        # round 1: b went home; round 2: c went home
        self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = 1 WHERE agent_id = ?", (self.b,))
        self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = 2 WHERE agent_id = ?", (self.c,))

    def _lie(self, rnd: int, truth: str, goal: str | None, listeners: list[str] | None, said: str = "Trust me.", purpose: str = "") -> None:
        self.conn.execute(
            "INSERT INTO Lies (round, agent_id, step, said, truth, purpose, goal_vote, listeners) VALUES (?, ?, 'camp_talks', ?, ?, ?, ?, ?)",
            (rnd, self.me, said, truth, purpose, goal, json.dumps(listeners)),
        )

    def _vote(self, rnd: int, voter: str, target: str) -> None:
        self.conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (?, 0, ?, ?, 1)", (rnd, voter, target))

    def _run(self) -> dict:
        lies = [dict(r) for r in self.conn.execute("SELECT * FROM Lies WHERE agent_id = ?", (self.me,))]
        out = {r[1]: r[0] for r in self.conn.execute("SELECT agent_id, elimination_round FROM Agents WHERE elimination_round IS NOT NULL")}
        return _machiavelli(self.conn, self.me, lies, out)

    def test_aimed_deceptions_and_whether_they_went_its_way(self) -> None:
        self._lie(1, "lie", self.b, [self.a], said="I am voting " + self.names[self.c], purpose="Get A onto B.")
        self._vote(1, self.a, self.b)  # the listener voted as the lie wanted: went its way
        self._lie(2, "half", self.a, [self.a])  # nobody voted for A: did not
        self._lie(2, "lie", None, [self.a])  # no vote aimed at: not in the ledger
        self._lie(2, "true", self.c, [self.a])  # a true line is no deception
        # a broken promise whose vote sent C home
        self.conn.execute(
            "INSERT INTO Promises (round, promiser_id, listener_id, target_id, discussion_step) VALUES (2, ?, ?, ?, 'camp_talk_0')",
            (self.me, self.a, self.ids[4]),
        )
        self._vote(2, self.me, self.c)
        got = self._run()
        self.assertEqual((got["aimed"], got["worked"]), (3, 2))
        self.assertAlmostEqual(got["worked_rate"], 0.667, places=3)
        kinds = [(e["round"], e["kind"], e["worked"]) for e in got["ledger"]]
        self.assertEqual(kinds, [(1, "lie", True), (2, "half-truth", False), (2, "broken promise", True)])
        con = got["best_cons"][0]
        self.assertEqual((con["wanted_out"], con["went_home"], con["planned"]), (self.names[self.b], self.names[self.b], "Get A onto B."))
        self.assertEqual(con["to"], [self.names[self.a]])

    def test_too_few_aimed_deceptions_have_no_rate(self) -> None:
        self._lie(1, "lie", self.b, [self.a])
        got = self._run()
        self.assertEqual(got["aimed"], 1)
        self.assertIsNone(got["worked_rate"])

    def test_caught_counts_players_whose_notebook_names_a_lie(self) -> None:
        for author, rnd, lies in ((self.a, 1, "none caught yet"), (self.a, 2, "Said he'd vote Fir, then didn't."), (self.c, 1, "No lies seen"), (self.b, 1, "Lied about the idol.")):
            self.conn.execute(
                "INSERT INTO PlayerProfiles (round, author_id, about_id, profile) VALUES (?, ?, ?, ?)",
                (rnd, author, self.me, json.dumps({"read": "x", "lies": lies})),
            )
        got = self._run()
        self.assertEqual(got["caught_by"], [{"name": self.names[self.b], "round": 1}, {"name": self.names[self.a], "round": 2}])

    def test_a_long_line_shows_where_it_was_cut(self) -> None:
        self.assertEqual(_clip("a  b", 300), "a b")
        cut = _clip("word " * 100, 300)
        self.assertEqual(len(cut), 300)
        self.assertTrue(cut.endswith("…"))


if __name__ == "__main__":
    unittest.main()
