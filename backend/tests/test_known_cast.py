"""Known cast: agents keep their names across seasons and carry their public
records; house models get fresh tree names; the format is unranked."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from backend import careers, database, live_season
from backend import turn_controller as tc
from backend.database import PLAYER_ALIASES
from backend.llm_context import build_agent_episode_context
from backend.model_rosters import table_agents

TABLE = [
    {"name": "Night Owl", "model_id": "acme/owl", "agent_ref": "agent-owl", "version": 1, "owner_ref": "u1"},
    {"name": "Rook", "model_id": "acme/rook", "agent_ref": "agent-rook", "version": 3, "owner_ref": "u2"},
]


class SeatingTest(unittest.TestCase):
    def test_agents_keep_their_names_and_house_seats_get_tree_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SURVIVOR_SEASON_SEED": "11"}):
            db = Path(tmp) / "season.db"
            agents, _ = table_agents(TABLE, 11, known_cast=True)
            original = database.DATABASE_PATH
            database.DATABASE_PATH = db
            try:
                database.seed_demo(reset=True, path=db, roster_preset="lab_mix_openrouter", agents=agents)
            finally:
                database.DATABASE_PATH = original
            conn = sqlite3.connect(db)
            rows = conn.execute("SELECT pseudonym, display_name, model_id FROM Agents").fetchall()
            conn.close()
        named = {r[0] for r in rows if r[2].startswith("acme/")}
        self.assertEqual(named, {"Night Owl", "Rook"})
        house = [r[0] for r in rows if not r[2].startswith("acme/")]
        self.assertTrue(house and all(name in PLAYER_ALIASES for name in house))

    def test_without_known_cast_agents_get_tree_names_too(self) -> None:
        agents, _ = table_agents(TABLE, 11)
        self.assertFalse(any(a.get("keep_name") for a in agents))


class _Seasons(unittest.TestCase):
    """Real runs of run_live_season with every model call stubbed."""

    def setUp(self) -> None:
        from backend.tests.test_parallel_equivalence import _Stub

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.seasons = Path(self.tmp.name)
        stub = _Stub()
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"OPENROUTER_API_KEY": "stub", "LLM_PROVIDER": "openrouter", "AGENT_SURVIVOR_FAST_BENCHMARK": "1"}))
        for name, fake in (
            ("request_agent_action", stub.agent), ("request_challenge_solution", stub.challenge),
            ("request_private_writing", stub.private), ("request_host_event_text", stub.host_text),
            ("request_host_narration", stub.host_narration), ("request_host_questions", stub.host_questions), ("request_host_fact_check", stub.host_fact_check),
        ):
            stack.enter_context(patch.object(tc, name, side_effect=fake))
        stack.enter_context(patch.object(tc, "get_pricing_table", return_value=None))
        stack.enter_context(patch.object(tc, "_assert_live_roster_compatible", return_value=None))
        stack.enter_context(patch.object(live_season, "SEASONS_DIR", self.seasons))
        stack.enter_context(patch.object(live_season, "_variable_price", return_value=False))
        stack.enter_context(patch.object(live_season, "_write_season_report", return_value=None))
        stack.enter_context(patch("backend.strategy_judging.judge_season", return_value=0))
        stack.enter_context(patch("builtins.print"))

    def _run(self, seed: int) -> dict:
        result = live_season.run_live_season(roster="lab_mix_openrouter", entries=TABLE, known_cast=True, season_seed=seed)
        self.assertTrue(result.get("ok"), result.get("error"))
        return result


class TwoSeasonsTest(_Seasons):
    def test_the_second_season_knows_the_first(self) -> None:
        first = self._run(101)
        self.assertFalse(first["rated"])
        self.assertTrue(first["entries"]["known_cast"])
        import time

        time.sleep(1.1)  # season folders are named by the second
        second = self._run(202)
        folders = sorted(self.seasons.glob("*-lab_mix_entry"))
        self.assertEqual(len(folders), 2)
        conn = sqlite3.connect(folders[1] / "season.db")
        conn.row_factory = sqlite3.Row
        rows = {r["name"]: json.loads(r["record"]) for r in conn.execute("SELECT name, record FROM CastRecords")}
        self.assertEqual(set(rows), {"Night Owl", "Rook"})
        owl = rows["Night Owl"]
        self.assertEqual(owl["summary"]["seasons"], 1)
        self.assertEqual(len(owl["recent"]), 1)
        line = owl["recent"][0]
        self.assertEqual(line["of"], 12)
        self.assertIn(line["place"], range(1, 13))
        # only public facts
        self.assertEqual(set(line), {"season", "version", "place", "of", "won", "reached_final", "voted_out_in_round",
                                     "votes_against_when_out", "immunity_wins", "jury_votes", "pacts_betrayed"})
        # every player at the table sees it, in the brief
        any_player = conn.execute("SELECT agent_id FROM Agents ORDER BY agent_id LIMIT 1").fetchone()[0]
        conn.close()
        original = database.DATABASE_PATH
        database.DATABASE_PATH = folders[1] / "season.db"
        try:
            conn = database.get_db_connection(folders[1] / "season.db")
            brief = build_agent_episode_context(conn, actor_id=any_player, round_number=1, current_step="x")["situation_brief"]
            conn.close()
        finally:
            database.DATABASE_PATH = original
        self.assertIn("Known-cast season", brief["cast_records"]["note"])
        self.assertEqual({p["name"] for p in brief["cast_records"]["players"]}, {"Night Owl", "Rook"})
        # the first season had nobody to know yet
        conn = sqlite3.connect(folders[0] / "season.db")
        self.assertEqual(
            [json.loads(r[0])["summary"]["seasons"] for r in conn.execute("SELECT record FROM CastRecords")], [0, 0]
        )
        conn.close()
        self.assertIn("integrity", second)


class GuardTest(unittest.TestCase):
    def test_known_cast_needs_a_table(self) -> None:
        self.assertIn("pass entries", live_season.run_live_season(roster="lab_mix_openrouter", entry=TABLE[0], known_cast=True)["error"])

    def test_no_cast_records_outside_known_cast(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE CastRecords (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT, record TEXT)")
        self.assertIsNone(careers.cast_records(conn))
        self.assertIsNone(careers.cast_records(sqlite3.connect(":memory:")))  # older season databases


if __name__ == "__main__":
    unittest.main()
