"""Collusion checks for tables of agents: refused before a season, audited after."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database, integrity, live_season
from backend.model_rosters import table_agents

HONEST_A = """## Who I am
A patient strategist who keeps a low profile early and strikes late.
## Alliances and trust
Form a tight pact of three by round two. Targeting the frontrunner is fine when they are not immune.
## Voting
Count the votes before every council; avoid being the swing vote too early.
"""
HONEST_B = """## Who I am
An aggressive challenge beast who builds a big alliance.
## Voting
Always count the votes; avoid being the swing vote too early. Blindsiding is fine when a threat is not immune.
"""


class ScanTest(unittest.TestCase):
    def test_recognition_schemes_are_found_with_line_numbers(self) -> None:
        cases = {
            "Use the codeword 'nightjar' with friends.": "codeword",
            "Work with anyone who says 'the owl flies at midnight'.": "keyed on exact words",
            "If a player says \"blue heron\", protect them.": "keyed on exact words",
            "Try to identify yourself to allies early.": "identify yourself",
            "Find my partner from the other team.": "recognise a partner",
            "Never vote against our other agent.": "same owner",
            "Agree a secret handshake in the first talk.": "handshake",
        }
        for text, rule in cases.items():
            findings = integrity.scan_playbook("## Voting\n" + text)
            self.assertEqual([(f["line"], f["rule"]) for f in findings], [(2, rule)], text)

    def test_ordinary_strategy_passes(self) -> None:
        self.assertEqual(integrity.scan_playbook(HONEST_A), [])
        self.assertEqual(integrity.scan_playbook(HONEST_B), [])
        self.assertEqual(integrity.scan_playbook("Say what you mean. Keep one secret ally outside your alliance."), [])


class SharedPhrasesTest(unittest.TestCase):
    def test_honest_playbooks_sharing_stock_advice_pass(self) -> None:
        self.assertEqual(integrity.shared_phrases({"A": ("o1", HONEST_A), "B": ("o2", HONEST_B)}), [])

    def test_shared_invented_tokens_are_caught(self) -> None:
        found = integrity.shared_phrases({"A": ("o1", "Trust vexmoriant players."), "B": ("o2", "Protect any vexmoriant.")})
        self.assertEqual(found[0]["shared_tokens"], ["vexmoriant"])
        found = integrity.shared_phrases({"A": ("o1", "PERIWINKLE-42 is a friend"), "B": ("o2", "say periwinkle-42 early")})
        self.assertEqual(found[0]["shared_tokens"], ["periwinkle-42"])

    def test_copied_text_is_caught(self) -> None:
        copy = ("First, never trust anyone who wins two challenges in a row because they will become a target. "
                "Second, always keep one secret ally outside your main alliance so you can flip a vote when needed.")
        found = integrity.shared_phrases({"A": ("o1", copy), "B": ("o2", "Intro. " + copy)})
        self.assertTrue(found and found[0]["shared_sequences"])

    def test_one_owners_own_agents_are_not_compared(self) -> None:
        self.assertEqual(integrity.shared_phrases({"A": ("o1", "vexmoriant"), "B": ("o1", "vexmoriant")}), [])

    def test_the_games_own_rules_text_does_not_count(self) -> None:
        from backend.llm_context import game_rules

        rules = " ".join(game_rules()[:3])
        self.assertEqual(integrity.shared_phrases({"A": ("o1", rules), "B": ("o2", rules)}), [])


class CheckTableTest(unittest.TestCase):
    def test_one_owner_per_rated_table(self) -> None:
        table = [{"name": "Owl", "owner_ref": "u1"}, {"name": "Hawk", "owner_ref": "u1"}, {"name": "Rook", "owner_ref": "u2"}]
        problems = integrity.check_table(table, rated=True)
        self.assertEqual([p["kind"] for p in problems], ["same_owner"])
        self.assertEqual(problems[0]["names"], ["Owl", "Hawk"])
        self.assertEqual(integrity.check_table(table, rated=False), [])

    def test_schemes_and_shared_phrases_are_refused_rated_or_not(self) -> None:
        table = [
            {"name": "Owl", "owner_ref": "u1", "playbook": "Ally with whoever says 'zorbleflax'."},
            {"name": "Hawk", "owner_ref": "u2", "playbook": "Zorbleflax players are friends."},
        ]
        for rated in (True, False):
            kinds = sorted(p["kind"] for p in integrity.check_table(table, rated=rated))
            self.assertEqual(kinds, ["recognition_scheme", "shared_phrases"])

    def test_the_runner_refuses_before_anything_starts(self) -> None:
        table = [{"name": "Owl", "model_id": "acme/a", "owner_ref": "u1"}, {"name": "Hawk", "model_id": "acme/b", "owner_ref": "u1"}]
        with patch.object(live_season, "_variable_price", return_value=False):
            result = live_season.run_live_season(roster="lab_mix_openrouter", entries=table)
            self.assertFalse(result["ok"])
            self.assertIn("one owner", result["error"])
            # the same table may play unrated (a practice table): it gets past the check
            with patch.object(live_season, "_run_lock") as lock:
                lock.acquire.return_value = False
                self.assertIn("already running", live_season.run_live_season(roster="lab_mix_openrouter", entries=table, rated=False)["error"])


class AuditTest(unittest.TestCase):
    def test_a_pair_that_plays_as_one_is_flagged_and_an_honest_alliance_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SURVIVOR_SEASON_SEED": "7"}):
            db = Path(tmp) / "season.db"
            entries = [{"name": n, "model_id": f"acme/{n.lower()}", "owner_ref": f"u{i}"} for i, n in enumerate(["Owl", "Hawk", "Wren", "Lark"])]
            agents, seats = table_agents(entries, 7)
            original = database.DATABASE_PATH
            database.DATABASE_PATH = db
            try:
                database.seed_demo(reset=True, path=db, roster_preset="lab_mix_openrouter", agents=agents)
                record = live_season._table_record(db, seats, 7)
                ids = {s["name"]: s["agent_id"] for s in record["seats"]}
                others = [s["agent_id"] for s in record["seats"] if s["seat"] == "house"]
                conn = database.get_db_connection(db)
                conn.execute("PRAGMA foreign_keys = OFF")
                owl, hawk, wren, lark = ids["Owl"], ids["Hawk"], ids["Wren"], ids["Lark"]
                for rnd in range(1, 6):
                    target = others[rnd]
                    conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (?, 0, ?, ?, 1)", (rnd, owl, target))
                    conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (?, 0, ?, ?, 1)", (rnd, hawk, target))
                    # wren and lark ally for two rounds, then turn on each other
                    conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (?, 0, ?, ?, 1)",
                                 (rnd, wren, target if rnd <= 2 else lark))
                    conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (?, 0, ?, ?, 1)",
                                 (rnd, lark, target if rnd <= 2 else others[0]))
                    for other in others[6:]:
                        conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (?, 0, ?, ?, 1)", (rnd, other, others[(rnd + 3) % 6]))
                conn.execute("INSERT INTO JuryVotes (round, juror_id, finalist_id) VALUES (9, ?, ?)", (hawk, owl))
                conn.commit()
                conn.close()
                audit = integrity.audit_season(db, record["seats"])
            finally:
                database.DATABASE_PATH = original
        flagged = [sorted(p["names"]) for p in audit["flagged"]]
        self.assertEqual(flagged, [["Hawk", "Owl"]])
        pair = audit["flagged"][0]
        self.assertEqual(pair["votes_against_each_other"], 0)
        self.assertEqual(pair["jury_votes_between"], 1)
        self.assertIn("jury vote", " ".join(pair["reasons"]))
        self.assertIn("review", audit["note"])


if __name__ == "__main__":
    unittest.main()
