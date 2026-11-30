"""Each player's full profile of every other player (rules v40)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database, player_profiles, reply_types
from backend import turn_controller as tc
from backend.llm_context import MAX_CONTEXT_CHARS, build_agent_episode_context


FULL = {
    "read": "Quiet planner who votes with the majority",
    "strengths": "Solved four of five puzzles in round 3; persuasive in pairs",
    "weaknesses": "Never speaks at council",
    "trust": "High",
    "trust_why": "Kept her vote promise in round 2",
    "threat": "medium.",
    "threat_why": "Liked by the jury",
    "allies": "Close to Oak, against Yew",
    "goal": "Reach the final three with Oak",
    "next_move": "Targets Yew next",
    "new_record": "Voted Holly r1, Juniper r2; won immunity r3; promised me her vote r2 and kept it",
    "lies": "none",
    "debts": "I owe her a vote",
    "leverage": "Wants loyalty shown in public",
    "endgame": "Would vote for me; could beat me in a final",
    "extra_key": "dropped",
}


class CleanTest(unittest.TestCase):
    def test_known_keys_kept_levels_read_and_parts_cut(self) -> None:
        profile = player_profiles.clean({**FULL, "new_record": "x" * 2000})
        self.assertNotIn("extra_key", profile)
        self.assertEqual(profile["trust"], "high")
        self.assertEqual(profile["threat"], "medium")
        self.assertEqual(len(profile["new_record"]), player_profiles.PROFILE_FIELDS["new_record"][1])
        self.assertNotIn("lies", profile)  # "none" is no lie recorded
        self.assertLessEqual(len(json.dumps(profile)), player_profiles.PROFILE_MAX_CHARS + 400)

    def test_a_bad_level_is_dropped_and_a_bare_line_becomes_the_read(self) -> None:
        self.assertNotIn("trust", player_profiles.clean({"trust": "sort of", "read": "x"}))
        self.assertEqual(player_profiles.clean("just a line"), {"read": "just a line"})
        self.assertIsNone(player_profiles.clean({"trust": "?"}))
        self.assertIsNone(player_profiles.clean(None))

    def test_the_schema_types_every_part_and_stays_under_the_union_limit(self) -> None:
        names = [f"P{i}" for i in range(11)]
        schema = reply_types.schema_for(["plan", "profiles", "feelings", "mood"], {"names": names})
        profile = schema["properties"]["profiles"]["properties"]["P0"]
        self.assertEqual(set(profile["required"]), set(player_profiles.PROFILE_FIELDS))
        self.assertEqual(profile["properties"]["trust"]["enum"], ["high", "medium", "low"])
        self.assertNotIn("null", json.dumps(schema["properties"]["profiles"]))
        self.assertIn("profiles", reply_types.OPTIONAL_KEYS)  # a bad profile never costs a move


class _Db(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(tmp.name) / "s.db"
        self.addCleanup(setattr, database, "DATABASE_PATH", original)
        env = patch.dict(os.environ, {"SURVIVOR_SEASON_SEED": "7"})
        env.start()
        self.addCleanup(env.stop)
        database.seed_demo(reset=True, roster_preset="cheap_recent_openrouter")
        self.conn = database.get_db_connection()
        self.addCleanup(self.conn.close)
        rows = self.conn.execute("SELECT agent_id, pseudonym FROM Agents ORDER BY agent_id").fetchall()
        self.ids = [r[0] for r in rows]
        self.names = {r[0]: r[1] for r in rows}

    def write(self, round_number: int, author: str, about: list[str], **fields) -> int:
        return player_profiles.store(
            self.conn, round_number, author, {self.names[a]: {**FULL, **fields} for a in about}, tc._resolve_player
        )


class StoreTest(_Db):
    def test_profiles_are_stored_by_name_and_the_newest_wins(self) -> None:
        me, a, b = self.ids[:3]
        self.assertEqual(self.write(1, me, [a, b, me]), 2)  # never a profile of oneself
        self.write(2, me, [a], read="Now a schemer")
        held = player_profiles.latest(self.conn, me)
        self.assertEqual(held[a][0], 2)
        self.assertEqual(held[a][1]["read"], "Now a schemer")
        self.assertEqual(held[b][0], 1)  # left out in round 2: the last one is kept

    def test_the_record_accumulates_round_by_round(self) -> None:
        # rules v47: each round's new_record is appended; it used to be one record rewritten in 50 words
        me, a = self.ids[:2]
        self.write(1, me, [a], new_record="Promised me Holly.")
        self.write(2, me, [a], new_record="Voted with me on Oak.")
        self.write(3, me, [a], new_record="")  # nothing new this round: the log carries over
        self.write(3, me, [a], new_record="Seen talking to Elm.")  # a rewrite in the same round replaces that round's entry
        profile = player_profiles.latest(self.conn, me)[a][1]
        self.assertNotIn("new_record", profile)
        self.assertEqual(profile["record_log"], [
            {"round": 1, "note": "Promised me Holly."},
            {"round": 2, "note": "Voted with me on Oak."},
            {"round": 3, "note": "Seen talking to Elm."},
        ])

    def test_a_profile_from_before_v47_seeds_the_log(self) -> None:
        me, a = self.ids[:2]
        self.conn.execute(
            "INSERT INTO PlayerProfiles (round, author_id, about_id, profile) VALUES (?, ?, ?, ?)",
            (1, me, a, json.dumps({"read": "x", "record": "Old record."})),
        )
        self.write(2, me, [a], new_record="New this round.")
        self.assertEqual(player_profiles.latest(self.conn, me)[a][1]["record_log"], [
            {"round": 1, "note": "Old record."}, {"round": 2, "note": "New this round."},
        ])

    def test_unknown_names_are_ignored(self) -> None:
        self.assertEqual(player_profiles.store(self.conn, 1, self.ids[0], {"Nobody": FULL}, tc._resolve_player), 0)


class ViewTest(_Db):
    def test_full_where_a_player_decides_partner_only_in_a_talk_one_line_elsewhere(self) -> None:
        me, a, b = self.ids[:3]
        self.write(1, me, [a, b])
        full = player_profiles.for_context(self.conn, me, "vote_booth_" + me)
        self.assertIsInstance(full[self.names[a]], dict)
        self.assertEqual(full[self.names[a]]["written_round"], 1)
        talk = player_profiles.for_context(self.conn, me, "camp_talk_2", talking_with=[a])
        self.assertIsInstance(talk[self.names[a]], dict)
        self.assertIsInstance(talk[self.names[b]], str)
        brief = player_profiles.for_context(self.conn, me, "challenge_attempts")
        self.assertEqual(brief[self.names[a]], "trust high, threat medium: Quiet planner who votes with the majority")
        for step in ("memory_update", "round_plan", "fire_choice", "immunity_choice", "jury_questions"):
            self.assertEqual(player_profiles.view(step), "full", step)

    def test_players_out_of_the_game_drop_out_of_view(self) -> None:
        me, a, b = self.ids[:3]
        self.write(1, me, [a, b])
        self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = 1 WHERE agent_id = ?", (a,))
        with patch("backend.tribes.jury_ids", return_value=[]):
            self.assertNotIn(self.names[a], player_profiles.for_context(self.conn, me, "round_plan"))
        with patch("backend.tribes.jury_ids", return_value=[a]):
            self.assertIn(self.names[a], player_profiles.for_context(self.conn, me, "round_plan"))  # a juror stays in view

    def test_a_player_sees_only_its_own_profiles(self) -> None:
        me, other, about = self.ids[:3]
        self.write(1, other, [about, me])
        self.assertIsNone(player_profiles.for_context(self.conn, me, "round_plan"))

    def test_profiles_never_push_events_out_of_the_context(self) -> None:
        me = self.ids[0]
        before = build_agent_episode_context(self.conn, actor_id=me, round_number=1, current_step="round_plan")
        self.write(1, me, self.ids[1:], record="y" * 400)
        after = build_agent_episode_context(self.conn, actor_id=me, round_number=1, current_step="round_plan")
        self.assertIn("your_player_profiles", after)
        self.assertEqual(after["context_digest"].get("trimmed_events"), before["context_digest"].get("trimmed_events"))
        self.assertEqual(after["public_timeline"], before["public_timeline"])
        self.assertGreater(MAX_CONTEXT_CHARS, 0)


class NotebookTest(_Db):
    def test_the_notebook_asks_for_a_profile_of_each_remaining_player_and_stores_them(self) -> None:
        me = self.ids[0]
        agent = tc._agent_row(self.conn, me)
        context = build_agent_episode_context(self.conn, actor_id=me, round_number=1, current_step="memory_update")
        seen = {}

        def fake(**kwargs):
            seen.update(kwargs)
            names = kwargs["schema_hints"]["names"]
            return {"plan": "p", "lessons": "l", "image": "i", "profiles": {n: FULL for n in names}, "confessional": "c", "strategy": "s"}

        with patch.object(tc, "request_private_writing", side_effect=fake), patch.object(tc, "prompt_profile", return_value="v3"):
            note, _, _, _, profiles = tc._request_notebook(agent, context)
        self.assertIn("profiles", seen["fields"])
        self.assertIn("strengths", seen["fields"]["profiles"])
        self.assertNotIn("players", seen["fields"])
        self.assertEqual(seen["max_tokens"], tc.NOTEBOOK_MAX_TOKENS)
        tc._store_notebook(self.conn, 1, agent, note, "x", 11, None, None, None, profiles)
        self.assertEqual(len(player_profiles.latest(self.conn, me)), len(seen["schema_hints"]["names"]))


if __name__ == "__main__":
    unittest.main()


class ReadTheRoomScoringTest(unittest.TestCase):
    def test_most_within_one_wins_then_exact_then_distance_then_the_seed(self) -> None:
        from backend import strategy_games as sg

        picks = {"a": 1, "b": 5, "c": 9}
        out = sg.read_the_room(picks, {"a": {"b": 6, "c": 8}, "b": {"a": 1, "c": 12}, "c": {"a": 3, "b": 5}}, 16, "k")
        self.assertEqual((out["winner"], out["decided_by"]), ("a", "most picks read within one"))  # 6 and 8 are both within one
        self.assertEqual(out["hits"], {"a": 2, "b": 1, "c": 1})
        exact = sg.read_the_room(picks, {"b": {"a": 1, "c": 12}, "c": {"a": 2, "b": 15}}, 16, "k")
        self.assertEqual((exact["winner"], exact["decided_by"]), ("b", "more picks read exactly"))
        far = sg.read_the_room(picks, {"b": {"a": 2, "c": 12}, "c": {"a": 2, "b": 14}}, 16, "k")
        self.assertEqual((far["winner"], far["decided_by"]), ("b", "the smallest total distance"))
        drawn = sg.read_the_room(picks, {"b": {"a": 2, "c": 12}, "c": {"a": 2, "b": 8}}, 16, "k")
        self.assertEqual(drawn["decided_by"], "a draw of lots")

    def test_a_player_left_out_counts_as_far_off_and_no_predictions_means_nobody_immune(self) -> None:
        from backend import strategy_games as sg

        out = sg.read_the_room({"a": 1, "b": 5, "c": 9}, {"a": {"b": 5}, "b": None, "c": None}, 16, "k")
        self.assertEqual(out["distance"]["a"], 15)  # c left out: top - 1
        self.assertEqual(out["winner"], "a")
        self.assertIsNone(sg.read_the_room({"a": 1}, {"a": None}, 16, "k")["winner"])

    def test_predictions_are_read_by_name_and_out_of_range_numbers_dropped(self) -> None:
        from backend import strategy_games as sg

        ids = {"Oak": "agent-01", "Yew": "agent-02"}
        got = sg.clean_read_predictions({"Oak": "4", "Yew": 99, "Nobody": 3}, 16, ids.get)
        self.assertEqual(got, {"agent-01": 4})

    def test_the_standing_ranks_by_exact_then_distance(self) -> None:
        from backend import strategy_games as sg

        shares = sg.challenge_shares("read_the_room", {"challenge": "read_the_room", "entrants": ["a", "b", "c"], "exact": {"a": 2, "b": 1, "c": 1}, "distance": {"a": 0, "b": 1, "c": 3}})
        self.assertEqual(shares, {"a": 1.0, "b": 0.5, "c": 0.0})  # a v40 result: exact only
        v41 = sg.challenge_shares("read_the_room", {"challenge": "read_the_room", "entrants": ["a", "b"], "hits": {"a": 1, "b": 3}, "exact": {"a": 1, "b": 0}, "distance": {"a": 9, "b": 4}})
        self.assertEqual(v41, {"a": 0.0, "b": 1.0})


class ReadTheRoomSeasonTest(unittest.TestCase):
    """A stubbed twelve-player season plays read the room once, in the round after the merge."""

    @classmethod
    def setUpClass(cls) -> None:
        from backend.tests.test_parallel_equivalence import _play_season

        cls.calls, cls.dump, _ = _play_season(parallel=True)

    def test_the_round_after_the_merge_is_read_the_room_and_someone_is_immune(self) -> None:
        results = self.dump["ChallengeResults"]
        kinds = [row for row in results if "read_the_room" in json.dumps(row)]
        self.assertEqual(len([r for r in results if r[3] == "read_the_room"]), 1)
        row = next(r for r in results if r[3] == "read_the_room")
        payload = json.loads(row[-1]) if isinstance(row[-1], str) else row[-1]
        self.assertTrue(row[4])  # a winner
        self.assertIn("exact", payload)
        self.assertNotIn("read_picks", json.dumps(payload))  # predictions never in the public result
        self.assertTrue(kinds)

    def test_the_readers_saw_their_full_profiles_and_were_asked_for_every_other_player(self) -> None:
        asks = [c for c in self.calls if '"read_picks"' in c and "read the room" in c]
        self.assertTrue(asks)
        self.assertTrue(all('"current_step": "read_the_room"' in c for c in asks))
        self.assertTrue(any('"written_round"' in c for c in asks))  # full profiles, not one-line reads
