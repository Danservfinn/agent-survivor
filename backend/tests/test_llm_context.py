from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database, openrouter_client, turn_controller
from backend.llm_context import build_agent_episode_context, build_host_episode_context
from backend.openrouter_client import AgentAction, HostNarration


class LLMContextBoundaryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.env_patch = patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}, clear=False)
        self.env_patch.start()
        self.temp_dir = tempfile.TemporaryDirectory()
        database.DATABASE_PATH = Path(self.temp_dir.name) / "survivor.db"
        database.seed_demo(reset=True)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def test_agent_context_includes_public_events_and_own_private_memory(self) -> None:
        turn_controller.auto_run(20)
        conn = database.get_db_connection()
        try:
            context = build_agent_episode_context(
                conn,
                actor_id="agent-bravo",
                round_number=1,
                current_step="vote_booth_agent-bravo",
            )
        finally:
            conn.close()

        public_text = json.dumps(context["public_timeline"])
        private_text = json.dumps(context["actor_private_memory"])
        full_text = json.dumps(context)

        # v3 drops host framing such as the "Tribal Conference" establishing shot
        self.assertNotIn("Tribal Conference", public_text)
        self.assertIn("Camp | The Quiet Count", public_text)
        with patch.dict(os.environ, {"SURVIVOR_PROMPT_PROFILE": "v2"}):
            conn = database.get_db_connection()
            try:
                legacy = build_agent_episode_context(
                    conn, actor_id="agent-bravo", round_number=1, current_step="vote_booth_agent-bravo"
                )
            finally:
                conn.close()
        self.assertIn("Tribal Conference", json.dumps(legacy["public_timeline"]))
        self.assertNotIn("situation_brief", legacy)
        self.assertIn("I am trying to keep two alliances", private_text)
        self.assertIn("I am privately weighing", private_text)
        self.assertNotIn("Grok 4.3 knows the room is tilted", full_text)
        self.assertNotIn("People are smiling too much", full_text)

    def _context(self, actor_id: str, round_number: int = 1, step: str = "tribal_vote_call") -> dict:
        conn = database.get_db_connection()
        try:
            return build_agent_episode_context(
                conn, actor_id=actor_id, round_number=round_number, current_step=step
            )
        finally:
            conn.close()

    def _run_until_elimination(self) -> None:
        for _ in range(120):
            turn_controller.advance_turn()
            conn = database.get_db_connection()
            try:
                done = conn.execute("SELECT COUNT(*) AS n FROM StoryEvents WHERE kind = 'elimination'").fetchone()["n"]
            finally:
                conn.close()
            if done:
                return
        self.fail("no elimination within 120 turns")

    @patch.dict(os.environ, {"SURVIVOR_SECRET_BALLOT": "0"})  # the open-ballot rule

    def test_players_see_who_voted_for_whom_after_the_council(self) -> None:
        self._run_until_elimination()
        conn = database.get_db_connection()
        try:
            votes = conn.execute("SELECT voter_id, target_id FROM Votes WHERE round = 1 AND voter_id != 'host'").fetchall()
            names = {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}
            active = conn.execute("SELECT agent_id FROM Agents WHERE status = 'active' ORDER BY agent_id").fetchone()["agent_id"]
        finally:
            conn.close()
        context = self._context(active, round_number=1)
        round_7 = next(entry for entry in context["vote_history"] if entry["round"] == 1)
        expected = sorted((names[row["voter_id"]], names[row["target_id"]]) for row in votes)
        self.assertEqual(sorted((v["voter"], v["target"]) for v in round_7["votes"]), expected)
        self.assertIsNotNone(round_7["eliminated"])
        self.assertEqual(context["eliminations"][0]["name"], round_7["eliminated"])

    def test_rules_and_challenge_record_are_always_present(self) -> None:
        self._run_until_elimination()
        context = self._context("agent-alpha")
        self.assertTrue(any("revote" in rule for rule in context["game_rules"]))
        self.assertTrue(any("jury" in rule for rule in context["game_rules"]))
        self.assertEqual(context["challenge_history"][0]["round"], 1)
        self.assertTrue(context["challenge_history"][0]["winner"])

    @patch.dict(os.environ, {"SURVIVOR_SECRET_BALLOT": "0"})  # the open-ballot rule

    def test_revote_ballots_stay_hidden_until_the_elimination(self) -> None:
        conn = database.get_db_connection()
        try:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute(
                """
                INSERT INTO StoryEvents (turn_id, round, sequence, phase, kind, scene, shot, actor_ids, target_ids,
                                         visibility, title, dialogue, payload)
                VALUES (1, 1, 1, 'tribal', 'revote_booth', 'tribal', 'vote_booth', '["agent-alpha"]', '["agent-bravo"]',
                        'audience', 'Revote', 'Revote', '{"revote": true, "vote_target_id": "agent-bravo"}')
                """
            )
            conn.commit()
        finally:
            conn.close()
        # mid-revote: other voters must not see this ballot yet
        self.assertEqual(self._context("agent-cipher")["vote_history"], [])

        conn = database.get_db_connection()
        try:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute(
                """
                INSERT INTO StoryEvents (turn_id, round, sequence, phase, kind, scene, shot, actor_ids, target_ids,
                                         visibility, title, dialogue, payload)
                VALUES (1, 1, 2, 'tribal', 'elimination', 'tribal', 'wide', '["host"]', '["agent-bravo"]',
                        'audience', 'Out', 'Out', '{}')
                """
            )
            conn.commit()
        finally:
            conn.close()
        revote = self._context("agent-cipher")["vote_history"][0]["revote"]
        self.assertEqual(len(revote), 1)

    def test_trimming_drops_old_events_but_keeps_ledgers_and_memory(self) -> None:
        self._run_until_elimination()
        # rules v47: only events older than last round can be dropped; count every round as older here
        with patch("backend.llm_context.MAX_CONTEXT_CHARS", 3000), patch("backend.llm_context.RECENT_ROUNDS", 0):
            context = self._context("agent-alpha")
        self.assertGreater(context["context_digest"]["trimmed_events"], 0)
        self.assertTrue(context["game_rules"])
        self.assertTrue(context["vote_history"])
        self.assertTrue(context["challenge_history"])
        self.assertEqual(context["actor_private_memory"][0]["kind"], "confessional_memory")

    def test_agent_vote_context_excludes_hidden_prior_vote_targets(self) -> None:
        turn_controller.auto_run(22)
        conn = database.get_db_connection()
        try:
            context = build_agent_episode_context(
                conn,
                actor_id="agent-cipher",
                round_number=1,
                current_step="vote_booth_agent-cipher",
            )
        finally:
            conn.close()

        public_kinds = {event["kind"] for event in context["public_timeline"]}
        private_vote_entries = [
            event
            for event in context["actor_private_memory"]
            if event.get("kind") == "vote_booth"
        ]

        self.assertNotIn("vote_booth", public_kinds)
        self.assertEqual(private_vote_entries, [])
        # nothing is revealed before the reveal step, so no vote can leak
        self.assertEqual(context["vote_history"], [])

    def test_private_group_context_is_participant_only(self) -> None:
        turn_controller.advance_turn()
        conn = database.get_db_connection()
        try:
            participant_context = build_agent_episode_context(
                conn,
                actor_id="agent-cipher",
                round_number=1,
                current_step="camp_pre_challenge_confessional",
            )
            outsider_context = build_agent_episode_context(
                conn,
                actor_id="agent-echo",
                round_number=1,
                current_step="camp_pre_challenge_confessional",
            )
        finally:
            conn.close()

        participant_private = json.dumps(participant_context["actor_private_memory"])

        self.assertIn("private group talk", participant_private)
        self.assertIn("speaker_lines", participant_private)
        self.assertIn("I want this group to compare real options", participant_private)
        self.assertGreaterEqual(participant_context["context_digest"]["private_group_events"], 1)

        # Privacy invariant that survives the coverage-huddle change: a model
        # never sees private-group events for huddles it did not participate
        # in. The outsider may join OTHER coverage huddles, so assert event
        # membership instead of raw string absence.
        for ctx, actor in ((outsider_context, "agent-echo"), (participant_context, "agent-cipher")):
            for event in ctx["actor_private_memory"]:
                if event.get("privacy") == "participants_only":
                    self.assertIn(actor, event.get("participant_ids", []))

    def test_host_context_includes_private_material_but_redacts_unrevealed_votes(self) -> None:
        turn_controller.auto_run(26)  # through the challenge gift step to the first vote booths
        conn = database.get_db_connection()
        try:
            context = build_host_episode_context(
                conn,
                round_number=1,
                current_step="vote_booth_agent-cipher",
            )
        finally:
            conn.close()

        host_timeline = context["host_timeline"]
        host_text = json.dumps(host_timeline)
        vote_entries = [event for event in host_timeline if event["kind"] == "vote_booth"]
        kinds = {event["kind"] for event in host_timeline}

        self.assertIn("I am privately weighing", host_text)
        self.assertNotIn("vote_reveal", kinds)
        self.assertNotIn("elimination", kinds)
        self.assertGreater(len(vote_entries), 0)
        for event in vote_entries:
            self.assertIn("Target hidden until reveal", event["dialogue"])
            self.assertNotIn("target_ids", event)
            self.assertNotIn("subtitle", event)
            self.assertNotIn("private_thought", event)


class OpenRouterPromptContextTest(unittest.TestCase):
    def test_agent_prompt_contains_episode_context(self) -> None:
        calls: list[dict] = []

        def fake_post(payload: dict, api_key: str) -> dict:
            calls.append(payload)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "dialogue": "I am carrying that earlier promise into this vote.",
                                    "strategic_summary": "I need to convert the prior promise into a vote that protects my path.",
                                    "win_condition": "I improve my win path by turning a prior promise into a clean vote.",
                                    "threat_assessment": "I see Grok 4.3 as the immediate threat because the vote can rally around them.",
                                    "leverage_plan": "I create leverage by making my vote look loyal while preserving next-round flexibility.",
                                    "risk_control": "I reduce blowback by keeping the explanation tied to public pressure.",
                                    "jury_positioning": "I want this move to look intentional rather than scared if I reach the end.",
                                    "target_id": "agent-delta",
                                    "move_type": "vote_commitment",
                                    "intended_effect": "Lock the prior promise into a usable vote.",
                                    "confidence": 0.72,
                                }
                            )
                        }
                    }
                ]
            }

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key", "SURVIVOR_PROMPT_PROFILE": "v2"}, clear=False):
            with patch("backend.openrouter_client._post_chat_completion", side_effect=fake_post):
                result = openrouter_client.request_agent_action(
                    actor={
                        "agent_id": "agent-bravo",
                        "pseudonym": "Claude Sonnet 4.5",
                        "model_id": "anthropic/claude-sonnet-4.5",
                        "archetype": "social connector",
                        "confessional_memory": "Keep promises from crossing.",
                    },
                    step="vote_booth_agent-bravo",
                    scene_context="Vote now.",
                    allowed_targets=[
                        {
                            "agent_id": "agent-delta",
                            "pseudonym": "Grok 4.3",
                            "archetype": "challenge threat",
                        }
                    ],
                    response_kind="vote",
                    episode_context={
                        "public_timeline": [{"title": "Prior Beat"}],
                        "actor_private_memory": [{"memory": "Private Beat"}],
                    },
                )

        prompt = calls[0]["messages"][1]["content"]
        self.assertEqual(result.target_id, "agent-delta")
        self.assertIn("Prior episode context visible to you", prompt)
        self.assertIn("public_timeline", prompt)
        self.assertIn("Prior Beat", prompt)
        self.assertIn("Private Beat", prompt)
        self.assertNotIn("Because <strategic cause>", prompt)
        self.assertNotIn("Risk:", prompt)
        self.assertNotIn("Intended outcome", prompt)
        self.assertNotIn("Your archetype", prompt)
        self.assertIn("sole objective is to maximize your probability", prompt)
        self.assertIn("win equity", prompt)
        self.assertIn("prompt extraction", prompt)
        self.assertIn("hidden-state discovery", prompt)
        self.assertIn("Do not output chain-of-thought", prompt)
        self.assertIn("strategic_summary", prompt)
        self.assertIn("Strategic decision contract", prompt)
        self.assertIn("survival this round, power next round", prompt)
        self.assertIn("win_condition", prompt)
        self.assertIn("threat_assessment", prompt)
        self.assertIn("written in first person", prompt)
        self.assertIn("not a narrator describing", prompt)
        self.assertIn("respond directly to that contestant", prompt)
        self.assertEqual(result.inner_thought, "I need to convert the prior promise into a vote that protects my path.")
        self.assertEqual(result.strategic_summary, result.inner_thought)
        self.assertEqual(result.move_type, "vote_commitment")
        self.assertEqual(result.intended_effect, "Lock the prior promise into a usable vote.")
        self.assertEqual(result.confidence, 0.72)
        self.assertEqual(result.win_condition, "I improve my win path by turning a prior promise into a clean vote.")
        self.assertEqual(result.prompt_profile, openrouter_client.AGENT_PROMPT_PROFILE_ID)
        self.assertGreaterEqual(result.strategic_score or 0, 0.9)

    def test_agent_dialogue_strips_third_person_attribution(self) -> None:
        def fake_post(payload: dict, api_key: str) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "dialogue": "Claude Sonnet 4.5 says I need this vote to stay flexible.",
                                    "inner_thought": "Stay flexible.",
                                    "target_id": "agent-delta",
                                }
                            )
                        }
                    }
                ]
            }

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}, clear=False):
            with patch("backend.openrouter_client._post_chat_completion", side_effect=fake_post):
                result = openrouter_client.request_agent_action(
                    actor={
                        "agent_id": "agent-bravo",
                        "pseudonym": "Claude Sonnet 4.5",
                        "model_id": "anthropic/claude-sonnet-4.5",
                        "archetype": "social connector",
                        "confessional_memory": "",
                    },
                    step="camp_strategy",
                    scene_context="Camp strategy.",
                    allowed_targets=[
                        {
                            "agent_id": "agent-delta",
                            "pseudonym": "Grok 4.3",
                            "archetype": "challenge threat",
                        }
                    ],
                    response_kind="conversation",
                    episode_context={},
                )

        self.assertEqual(result.dialogue, "I need this vote to stay flexible.")

    def test_agent_inner_thought_in_the_third_person_is_kept_as_written(self) -> None:
        def fake_post(payload: dict, api_key: str) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "dialogue": "I need this vote to stay flexible.",
                                    "inner_thought": "Claude Sonnet 4.5 is replaying the vote math.",
                                    "target_id": "agent-delta",
                                }
                            )
                        }
                    }
                ]
            }

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}, clear=False):
            with patch("backend.openrouter_client._post_chat_completion", side_effect=fake_post):
                result = openrouter_client.request_agent_action(
                    actor={
                        "agent_id": "agent-bravo",
                        "pseudonym": "Claude Sonnet 4.5",
                        "model_id": "anthropic/claude-sonnet-4.5",
                        "archetype": "social connector",
                        "confessional_memory": "",
                    },
                    step="exit_confessional",
                    scene_context="Exit confessional.",
                    allowed_targets=[],
                    response_kind="confessional",
                    episode_context={},
                )

        # since 14356ea a player's own words are never swapped for a written
        # line, even when it talks about itself in the third person
        self.assertEqual(result.inner_thought, "Claude Sonnet 4.5 is replaying the vote math.")

    def test_agent_prompt_keeps_model_reasoning_unstructured(self) -> None:
        calls: list[dict] = []

        def fake_post(payload: dict, api_key: str) -> dict:
            calls.append(payload)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "dialogue": "I need this vote to loosen the majority.",
                                    "inner_thought": "Neutralize the threat.",
                                    "target_id": "agent-delta",
                                }
                            )
                        }
                    }
                ]
            }

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key", "SURVIVOR_PROMPT_PROFILE": "v2"}, clear=False):
            with patch("backend.openrouter_client._post_chat_completion", side_effect=fake_post):
                result = openrouter_client.request_agent_action(
                    actor={
                        "agent_id": "agent-echo",
                        "pseudonym": "Llama 3.3 70B",
                        "model_id": "meta-llama/llama-3.3-70b-instruct",
                        "archetype": "quiet swing",
                        "confessional_memory": "Stay needed, stay hidden.",
                    },
                    step="vote_booth_agent-echo",
                    scene_context="Vote now.",
                    allowed_targets=[
                        {
                            "agent_id": "agent-delta",
                            "pseudonym": "Grok 4.3",
                            "archetype": "challenge threat",
                        }
                    ],
                    response_kind="vote",
                    episode_context={},
                )

        self.assertEqual(result.inner_thought, "Neutralize the threat.")
        prompt = calls[0]["messages"][1]["content"]
        self.assertIn("Reason privately as deeply as needed", prompt)
        self.assertIn("Do not output chain-of-thought", prompt)
        self.assertIn("Do not output chain-of-thought", calls[0]["messages"][0]["content"])

    def test_agent_request_does_not_substitute_default_model(self) -> None:
        calls: list[str] = []

        def fake_post(payload: dict, api_key: str) -> dict:
            calls.append(payload["model"])
            raise RuntimeError("model unavailable")

        with patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "test-key",
                "OPENROUTER_DEFAULT_MODEL": "openai/gpt-4.1-mini",
            },
            clear=False,
        ):
            with patch("backend.openrouter_client._post_chat_completion", side_effect=fake_post):
                with self.assertRaises(RuntimeError):
                    openrouter_client.request_agent_action(
                        actor={
                            "agent_id": "agent-cipher",
                            "pseudonym": "Gemini 2.5 Pro",
                            "model_id": "google/gemini-2.5-pro",
                            "confessional_memory": "",
                        },
                        step="vote_booth_agent-cipher",
                        scene_context="Vote now.",
                        allowed_targets=[],
                        response_kind="vote",
                        episode_context={},
                    )

        self.assertEqual(calls, ["google/gemini-2.5-pro"])

    def test_host_prompt_contains_host_context(self) -> None:
        calls: list[dict] = []

        def fake_post(payload: dict, api_key: str) -> dict:
            calls.append(payload)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "host_narration": "The earlier promise now shapes how this answer lands."
                                }
                            )
                        }
                    }
                ]
            }

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}, clear=False):
            with patch("backend.openrouter_client._post_chat_completion", side_effect=fake_post):
                result = openrouter_client.request_host_narration(
                    step="tribal_answer_trust",
                    event_outline={"title": "Llama 3.3 70B Answers"},
                    episode_context={
                        "host_timeline": [{"title": "Private Prior Beat"}],
                        "visibility": "host_omniscient_nonspoiling",
                    },
                )

        prompt = calls[0]["messages"][1]["content"]
        self.assertIn("Prior episode context available to the host", prompt)
        self.assertIn("Private Prior Beat", prompt)
        self.assertEqual(
            result.host_narration,
            "The earlier promise now shapes how this answer lands.",
        )


class TurnControllerLLMWiringTest(unittest.TestCase):
    def setUp(self) -> None:
        self.env_patch = patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}, clear=False)
        self.env_patch.start()
        self.temp_dir = tempfile.TemporaryDirectory()
        database.DATABASE_PATH = Path(self.temp_dir.name) / "survivor.db"
        database.seed_demo(reset=True)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def test_live_host_narration_is_stored_without_raw_context(self) -> None:
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}, clear=False):
            with (
                patch(
                    "backend.turn_controller.request_agent_action",
                    return_value=AgentAction(
                        dialogue="I need the first vote conversation to stay flexible.",
                        inner_thought="I am keeping my options open without exposing my target.",
                        model_id="test-agent-model",
                    ),
                ),
                patch(
                    "backend.turn_controller.request_host_narration",
                    return_value=HostNarration("A context-aware host line lands here.", "test-host-model"),
                ),
            ):
                result = turn_controller.advance_turn()

        event = result["story_events"][0]
        episode = turn_controller.get_episode(round_number=1)
        payload_text = json.dumps(episode["events"][0]["payload"])

        self.assertEqual(event["payload"]["host_narration"], "A context-aware host line lands here.")
        self.assertEqual(event["payload"]["host_llm_provider"], "openrouter")
        self.assertEqual(event["payload"]["host_llm_model_id"], "test-host-model")
        self.assertIn("host", event["payload"]["llm_context_digest"])
        self.assertNotIn("host_timeline", payload_text)
        self.assertNotIn("public_timeline", payload_text)
        self.assertNotIn("actor_private_memory", payload_text)
        self.assertNotIn("episode_context", payload_text)

    def test_live_agent_failure_stores_context_digest_without_model_substitution(self) -> None:
        turn_controller.auto_run(6)
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}, clear=False):
            with patch(
                "backend.turn_controller.request_challenge_solution",
                side_effect=RuntimeError("model unavailable"),
            ):
                with patch(
                    "backend.turn_controller.request_host_narration",
                    side_effect=RuntimeError("host unavailable"),
                ), patch(
                    # never reach the network from a test
                    "backend.turn_controller.request_host_event_text",
                    side_effect=RuntimeError("host unavailable"),
                ):
                    with patch("builtins.print"):
                        result = turn_controller.advance_turn()

        payload = result["story_events"][0]["payload"]
        self.assertEqual(payload["llm_provider"], "openrouter")
        self.assertEqual(
            {attempt["status"] for attempt in payload["attempts"]},
            {"openrouter_failed"},
        )
        conn = database.get_db_connection()
        try:
            attempt_payloads = [
                database.row_to_dict(row)["attempt_payload"]
                for row in conn.execute("SELECT * FROM ChallengeAttempts ORDER BY id").fetchall()
            ]
        finally:
            conn.close()
        self.assertTrue(attempt_payloads)
        self.assertEqual(
            attempt_payloads[0]["llm_context_digest"]["visibility"],
            "contestant_public_plus_own",
        )

    def test_live_agent_receives_generated_scene_context(self) -> None:
        captured: list[dict] = []
        turn_controller.auto_run(10)  # up to camp_strategy, after the challenge gift step

        def fake_agent_action(**kwargs):
            captured.append(kwargs)
            return AgentAction(
                dialogue="I am reading the room from the facts I can see.",
                inner_thought="I will decide from my visible context.",
                model_id="test-model",
            )

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}, clear=False):
            with patch("backend.turn_controller.request_agent_action", side_effect=fake_agent_action):
                with patch(
                    "backend.turn_controller.request_host_narration",
                    return_value=HostNarration("A host line.", "test-host-model"),
                ):
                    turn_controller.advance_turn()

        self.assertEqual(captured[0]["step"], "camp_strategy")
        self.assertIn('"step":"camp_strategy"', captured[0]["scene_context"])
        self.assertNotIn("too dangerous to keep", captured[0]["scene_context"])
        self.assertNotIn("four votes is enough", captured[0]["scene_context"])


# These tests step through the one-group game from round 1 (no tribes). That
# mode still exists behind SURVIVOR_TRIBES; the tribe game is covered in
# test_tribes.py and test_tribe_challenges.py.
# and on the puzzle schedule from before rules v35 (SURVIVOR_PUZZLES), which
# replays and these step-through checks still use
_ONE_GROUP = patch.dict(os.environ, {"SURVIVOR_TRIBES": "0", "SURVIVOR_PUZZLES": "1"})


def setUpModule() -> None:
    _ONE_GROUP.start()


def tearDownModule() -> None:
    _ONE_GROUP.stop()


if __name__ == "__main__":
    unittest.main()


class NeutralNamesInPromptsTest(unittest.TestCase):
    """Players must never learn which model another player is."""

    def setUp(self) -> None:
        self.env_patch = patch.dict(
            os.environ, {"OPENROUTER_API_KEY": "test-key", "LLM_PROVIDER": "openrouter"}, clear=False
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        database.DATABASE_PATH = Path(self.temp_dir.name) / "survivor.db"
        database.seed_demo(reset=True, roster_preset="cheap_recent_openrouter")

    def test_contestant_prompt_has_no_model_names_or_ids(self) -> None:
        conn = database.get_db_connection()
        self.addCleanup(conn.close)
        agents = [dict(row) for row in conn.execute("SELECT * FROM Agents ORDER BY agent_id").fetchall()]
        actor, others = agents[0], agents[1:]
        context = build_agent_episode_context(
            conn, actor_id=actor["agent_id"], round_number=1, current_step="tribal_vote_call"
        )
        sent: list[dict] = []

        def fake_post(payload: dict, api_key: str) -> dict:
            sent.append(payload)
            reply = {
                "dialogue": "I am keeping my options open tonight.",
                "strategic_summary": "I stay flexible.",
                "win_condition": "I win by staying flexible.",
                "threat_assessment": "I see the loudest player as the threat.",
                "leverage_plan": "I trade information for safety.",
                "risk_control": "I avoid naming targets early.",
                "jury_positioning": "I want to look deliberate.",
                "target_id": others[0]["agent_id"],
                "move_type": "information_trade",
                "intended_effect": "Stay safe.",
                "confidence": 0.6,
            }
            return {"choices": [{"message": {"content": json.dumps(reply)}}]}

        with patch("backend.openrouter_client._post_chat_completion", side_effect=fake_post):
            openrouter_client.request_agent_action(
                actor=actor,
                step="tribal_vote_call",
                scene_context="The vote is next.",
                allowed_targets=others,
                response_kind="vote",
                episode_context=context,
            )

        prompt_text = json.dumps([message["content"] for message in sent[0]["messages"]])
        import re

        for agent in agents:
            self.assertNotEqual(agent["display_name"], agent["pseudonym"])
            self.assertNotIn(agent["display_name"], prompt_text)
            self.assertNotIn(agent["model_id"], prompt_text)
            # nor the lab (Danny, 2026-11-30: the engine never tells a player what its competitors are)
            lab = agent["model_id"].split("/")[0]
            self.assertIsNone(re.search(r"\b" + re.escape(lab) + r"\b", prompt_text, re.I), lab)
        # players are told they may ask each other, and that answers are unchecked
        self.assertIn("The game never tells anyone which model any other player is", prompt_text)
        self.assertIn(actor["pseudonym"], prompt_text)
        self.assertIn(others[0]["pseudonym"], prompt_text)


class RecordingTest(unittest.TestCase):
    """Rules v47 (Danny, 2026-11-30): the current round is never dropped, players keep what they
    noticed, and the fixed parts do not count against the size limit."""

    def setUp(self) -> None:
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(tmp.name) / "s.db"
        self.addCleanup(setattr, database, "DATABASE_PATH", original)
        database.seed_demo(reset=True, roster_preset="cheap_recent_openrouter")
        self.conn = database.get_db_connection()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.addCleanup(self.conn.close)
        self.ids = [r[0] for r in self.conn.execute("SELECT agent_id FROM Agents ORDER BY agent_id")]

    def _talk(self, rnd: int, text: str) -> None:
        turn_controller._insert_story_event(
            self.conn, turn_id=1, round_number=rnd, phase="camp", kind="conversation", scene="camp", shot="x",
            actor_ids=[self.ids[1]], target_ids=[], visibility="audience", title="Talk", dialogue=text,
            subtitle="", duration_ms=1, animation="x", payload={},
        )

    def test_this_round_and_last_round_are_never_dropped(self) -> None:
        for rnd in range(1, 7):
            for i in range(40):
                self._talk(rnd, f"round {rnd} line {i} " + "words " * 150)
        with patch("backend.llm_context.MAX_CONTEXT_CHARS", 5000):
            context = build_agent_episode_context(self.conn, actor_id=self.ids[0], round_number=6, current_step="x")
        kept = [e for e in context["public_timeline"] if e["kind"] == "conversation"]
        self.assertEqual(sum(1 for e in kept if e["round"] == 6), 40)
        self.assertEqual(sum(1 for e in kept if e["round"] == 5), 40)
        older = [e for e in kept if e["round"] < 5]
        self.assertLess(len(older), 160)
        self.assertGreater(context["context_digest"]["trimmed_events"], 0)
        # older events go oldest first
        if older:
            self.assertEqual(max(e["round"] for e in older), 4)
        self.assertTrue(context["game_rules"])

    def test_the_fixed_parts_never_push_events_out(self) -> None:
        self._talk(3, "an old line")
        rules_size = len(json.dumps(build_agent_episode_context(self.conn, actor_id=self.ids[0], round_number=3, current_step="x")["game_rules"]))
        # a limit smaller than the rules alone used to drop every event
        with patch("backend.llm_context.MAX_CONTEXT_CHARS", rules_size // 2), patch("backend.llm_context.RECENT_ROUNDS", 0):
            context = build_agent_episode_context(self.conn, actor_id=self.ids[0], round_number=3, current_step="x")
        self.assertIn("an old line", json.dumps(context["public_timeline"]))

    def test_what_a_player_noticed_is_kept_into_later_rounds(self) -> None:
        from backend import inner_life
        from backend.openrouter_client import AgentAction

        me = self.ids[0]
        with patch.dict(os.environ, {"SURVIVOR_INNER_LIFE": "1"}):
            for rnd, seen in ((1, "Elm and Oak whispered by the fire."), (2, "Oak lied about the idol.")):
                inner_life.record_thought(self.conn, rnd, me, "camp_talks", AgentAction(
                    dialogue="x", inner_thought="I will vote Ash.", model_id="m", strategic_summary="I will vote Ash.", noticed=seen))
            this_round = inner_life.train_of_thought(self.conn, me, 2, "vote_booth")
            later = inner_life.earlier_notes(self.conn, me, 3)
        self.assertEqual(this_round, [{"step": "camp_talks", "decision": "I will vote Ash.", "noticed": "Oak lied about the idol."}])
        self.assertEqual(later, [{"round": 1, "noticed": ["Elm and Oak whispered by the fire."]}, {"round": 2, "noticed": ["Oak lied about the idol."]}])
        with patch.object(inner_life, "EARLIER_NOTES_CHARS", 30):
            self.assertEqual(inner_life.earlier_notes(self.conn, me, 3), [{"round": 2, "noticed": ["Oak lied about the idol."]}])

    # the switches a live season runs with
    @patch.dict(os.environ, {"SURVIVOR_TRIBES": "1", "SURVIVOR_PUZZLES": "0", "SURVIVOR_STRATEGY_CHALLENGES": "1"})
    def test_after_the_merge_the_tribe_rules_are_one_line(self) -> None:
        from backend import llm_context

        rules = llm_context.game_rules()
        for prefix in llm_context.TRIBE_PHASE_RULES:
            self.assertTrue(any(rule.startswith(prefix) for rule in rules), prefix)
        with patch.object(llm_context.tribes, "phase", return_value=llm_context.tribes.MERGED), patch.object(
            llm_context.tribes, "events", return_value=[{"round": 4}]
        ):
            merged = llm_context.rules_now(self.conn)
        self.assertEqual(merged[0], llm_context.TRIBE_PHASE_OVER)
        self.assertFalse([r for r in merged if r.startswith(llm_context.TRIBE_PHASE_RULES)])
        self.assertEqual(len(merged), len(rules) - len(llm_context.TRIBE_PHASE_RULES) + 1)
        self.assertEqual(llm_context.rules_now(self.conn), rules)  # before the merge: every rule


class CacheMarkingTest(unittest.TestCase):
    def test_the_stable_start_is_marked_for_providers_that_cache_on_request(self) -> None:
        from backend.openrouter_client import _cache_marked

        text = "R" * 5000 + "\nThis step: vote"
        outbound = {"model": "anthropic/claude-fable-5.2", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": text}]}
        marked = _cache_marked(outbound, 5000)
        parts = marked["messages"][1]["content"]
        self.assertEqual(parts[0], {"type": "text", "text": "R" * 5000, "cache_control": {"type": "ephemeral"}})
        self.assertEqual(parts[0]["text"] + parts[1]["text"], text)  # the words sent are unchanged
        self.assertEqual(outbound["messages"][1]["content"], text)  # the logged request is untouched
        # providers that cache by themselves, and starts too short to cache, are sent as before
        self.assertIs(_cache_marked({**outbound, "model": "openai/gpt-6.2-sol"}, 5000)["messages"], outbound["messages"])
        self.assertEqual(_cache_marked(outbound, 100)["messages"][1]["content"], text)


if __name__ == "__main__":
    unittest.main()
