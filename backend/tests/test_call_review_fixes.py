"""Fixes from the review of every call in the 2026-11-26 cheap test season
(968 calls): each test names what went wrong in that season."""

from __future__ import annotations

import json
import re
import unittest
from unittest.mock import patch

from backend import openrouter_client as oc
from backend import tribes
from backend import turn_controller as tc
from backend.llm_context import _tribe_challenge_entry, build_agent_episode_context
from backend.tests.test_model_failures import _Base
from backend.tests.test_tribes import _Drawn

TARGETS = [
    {"agent_id": "agent-04", "pseudonym": "Juniper"},
    {"agent_id": "agent-05", "pseudonym": "Spruce"},
    {"agent_id": "agent-06", "pseudonym": "Willow"},
    {"agent_id": "agent-08", "pseudonym": "Maple"},
]
ACTOR = {"agent_id": "agent-11", "pseudonym": "Yew", "model_id": "m", "status": "active"}


def _reply(content: dict) -> dict:
    return {"choices": [{"message": {"content": json.dumps(content)}, "finish_reason": "stop"}]}


def _template(prompt: str) -> str:
    return prompt.split("Reply with one JSON object, fields in this order:\n", 1)[1].split("\n}\n", 1)[0] + "\n}"


class ClientTest(unittest.TestCase):
    def test_invites_written_as_one_string_name_everyone(self) -> None:
        # MiniMax wrote "agent-06, agent-04, agent-05, agent-08" five rounds running
        self.assertEqual(
            oc._resolve_invites("agent-06, agent-04, agent-05, agent-08", TARGETS),
            ("agent-06", "agent-04", "agent-05", "agent-08"),
        )
        self.assertEqual(oc._resolve_invites("Willow and Maple", TARGETS), ("agent-06", "agent-08"))
        self.assertEqual(oc._resolve_invites(["agent-04"], TARGETS), ("agent-04",))

    def test_an_ordinary_line_with_tells_is_kept(self) -> None:
        line = "If Willow tells me no, I am voting Maple with you."
        self.assertEqual(oc._normalize_spoken_dialogue(line, ACTOR), line)
        self.assertTrue(oc._looks_like_narrated_speech("Yew tells Willow the plan."))
        self.assertFalse(oc._looks_like_narrated_speech(line))

    def test_the_fallback_prompt_fills_in_no_player_and_no_move(self) -> None:
        sent = []

        def post(payload, _key):
            sent.append(payload)
            return _reply({"dialogue": "I vote Maple.", "strategic_summary": "Maple.", "target_id": "agent-08"})

        context = {"situation_brief": {"tribes": {"your_tribe": "Tide"}}, "game_rules": ["x" * 20000]}
        with patch.object(oc, "_post_chat_completion", side_effect=post):
            action = oc._request_minimal_agent_action_with_model(
                model_id="m", actor=ACTOR, step="vote", scene_context="Vote.", allowed_targets=TARGETS,
                response_kind="vote", episode_context=context,
            )
        prompt = sent[0]["messages"][1]["content"]
        self.assertNotIn('"target_id": "agent-04"', prompt)
        self.assertNotIn("reassure_ally", prompt)
        self.assertIn("your_tribe", prompt)  # the situation first; the long rules block left out whole
        self.assertNotIn("x" * 100, prompt)
        self.assertEqual(action.target_id, "agent-08")
        self.assertIsNone(action.move_type)

    def _prompt(self, response_kind: str, allowed: list[dict], actor: dict = ACTOR, step: str = "camp_talks") -> str:
        return oc._agent_prompt_v3(
            actor=actor, step=step, scene_context="Scene.", episode_context={"game_rules": ["Rule one."]},
            target_lines=oc._target_lines(allowed), response_kind=response_kind, strategic_priorities="-",
            allowed_targets=allowed,
        )

    def test_the_reply_template_is_valid_json_with_no_quoted_words(self) -> None:
        for kind in oc.V3_REPLY_FIELDS:
            fields = json.loads(_template(self._prompt(kind, TARGETS)))
            self.assertIn("dialogue", fields)
            for description in fields.values():
                self.assertNotIn("'", description.replace("'s ", "").replace("n't", ""), kind)

    def test_no_target_is_asked_for_when_none_is_allowed(self) -> None:
        fields = json.loads(_template(self._prompt("dialogue", [])))
        self.assertNotIn("target_id", fields)
        self.assertIn("target_id", json.loads(_template(self._prompt("dialogue", TARGETS))))

    def test_a_ballot_is_written_not_said_and_spoken_lines_have_a_cap(self) -> None:
        self.assertIn("Nobody hears it", json.loads(_template(self._prompt("vote", TARGETS)))["dialogue"])
        self.assertIn("at most 80 words", json.loads(_template(self._prompt("group_conversation", TARGETS)))["dialogue"])

    def test_the_rules_come_first_and_the_notebook_once(self) -> None:
        context = {
            "game_rules": ["Rule one."],
            "actor_private_memory": [{"kind": "confessional_memory", "memory": "NOTEBOOK TEXT"}, {"kind": "other"}],
        }
        prompt = oc._agent_prompt_v3(
            actor={**ACTOR, "confessional_memory": "NOTEBOOK TEXT"}, step="s", scene_context="Scene.",
            episode_context=context, target_lines="", response_kind="dialogue", strategic_priorities="-",
        )
        self.assertLess(prompt.index("Rule one."), prompt.index("This step:"))
        self.assertEqual(prompt.count("NOTEBOOK TEXT"), 1)

    def test_a_juror_is_not_told_it_can_still_win(self) -> None:
        juror = {**ACTOR, "status": "eliminated"}
        prompt = self._prompt("jury_vote", TARGETS[:2], actor=juror, step="jury_vote_agent-11")
        self.assertIn("a juror", prompt)
        self.assertNotIn("You win only if", prompt)
        parting = self._prompt("dialogue", [], actor=juror, step="parting_words")
        self.assertIn("voted out", parting)
        self.assertNotIn("Where are the votes tonight", parting)

    def test_an_immune_player_can_be_spoken_to_but_not_promised(self) -> None:
        allowed = [{**TARGETS[0], "immune": True}, TARGETS[1]]
        self.assertIn("immune tonight", oc._target_lines(allowed))
        self.assertEqual([t["agent_id"] for t in oc._vote_targets(allowed)], ["agent-05"])

    def test_a_talk_with_nobody_in_camp_is_asked_again(self) -> None:
        replies = iter([
            _reply({"action": "talk", "invite": ["agent-01"], "summary": "s"}),
            _reply({"action": "talk", "invite": ["agent-05"], "summary": "s"}),
        ])
        with patch.object(oc, "_post_chat_completion", side_effect=lambda *_: next(replies)), \
                patch.dict("os.environ", {"OPENROUTER_API_KEY": "k"}):
            action = oc._request_agent_action_with_model(
                model_id="m", actor=ACTOR, step="camp_talks", scene_context="s", allowed_targets=TARGETS,
                response_kind="talk_choice", episode_context={},
            )
        self.assertEqual(action.invite_ids, ("agent-05",))

    def test_a_puzzle_call_carries_only_what_bears_on_the_challenge(self) -> None:
        sent = []

        def post(payload, _key):
            sent.append(payload)
            return _reply({"answers": {}, "thrown": [], "explanation": "x"})

        puzzle = {"puzzle_id": "p1", "difficulty": "easy", "prompt": "?", "examples": [], "answer": "1", "answer_format": "integer"}
        with patch.object(oc, "_post_chat_completion", side_effect=post), patch.dict("os.environ", {"OPENROUTER_API_KEY": "k"}):
            oc.request_challenge_solution(
                actor=ACTOR, puzzles=[puzzle],
                episode_context={"public_timeline": ["TIMELINE"], "challenge_history": ["HISTORY"], "game_rules": ["RULES"]},
            )
        prompt = sent[0]["messages"][1]["content"]
        self.assertIn("HISTORY", prompt)
        self.assertNotIn("TIMELINE", prompt)
        self.assertNotIn("RULES", prompt)


class EngineTest(_Base):
    def test_a_promise_repeated_line_after_line_is_one_promise(self) -> None:
        a, b, c = self.players[:3]
        for _ in range(4):
            tc._record_promise(self.conn, 1, a, [a, b], c, "camp_talk_1")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) AS n FROM Promises").fetchone()["n"], 1)
        # rows stored twice before the fix are read once
        self.conn.execute(
            "INSERT INTO Promises (round, promiser_id, listener_id, target_id, discussion_step) VALUES (1, ?, ?, ?, 'x')", (a, b, c)
        )
        self.assertEqual(len(tc.promise_record(self.conn, a)), 1)

    def test_the_notebook_keeps_its_plan_and_reads_as_text(self) -> None:
        written = {
            "players": {f"Player{i}": "trust low; threat high; voted Oak; owes me a vote " * 3 for i in range(11)},
            "image": "Seen as the swing vote.",
            "lessons": "Fir lied about Oak.",
            "plan": {"next_round": "Vote Oak", "backup": ["Fir"]},
        }
        note = tc._render_notebook(written)
        self.assertTrue(note.startswith("Plan: next_round: Vote Oak; backup: Fir"))
        self.assertIn("Lessons: Fir lied about Oak.", note)
        self.assertLessEqual(len(note), tc.NOTEBOOK_MAX_CHARS)
        self.assertNotIn("{'", note)
        self.assertEqual(tc._plain_text({"early": {"aim": "lie low"}}), "early: aim: lie low")

    def test_talk_scene_tells_a_safe_tribe_it_has_no_vote(self) -> None:
        safe = tc._talk_choice_scene(False)
        self.assertIn("no vote tonight", safe)
        self.assertNotIn("Before tonight's vote", safe)
        self.assertEqual(tc._talk_choice_scene(True).count("tonight's vote"), 1)

    def test_tribe_rounds_read_in_the_challenge_history(self) -> None:
        names = {"agent-03": "Linden", "agent-10": "Fir"}
        row = {"round": 1, "challenge_type": "tribe_relay", "winning_tribe_id": "Ember"}
        result = {
            "challenge": "relay", "decided_by": "time", "losing_tribe": "Tide", "solved": {"Ember": 1, "Tide": 1},
            "relay": {"Ember": [{"agent_id": "agent-03", "correct": False, "rung": 0, "seconds": 3.1},
                                {"agent_id": "agent-10", "correct": True, "rung": 1, "seconds": 5.5}]},
            "sat_out": [],
        }
        entry = _tribe_challenge_entry(row, result, names)
        self.assertEqual(entry["winning_tribe"], "Ember")
        self.assertEqual(entry["tribe_at_council"], "Tide")
        self.assertIn("Fir: puzzle 2 solved in 5.5 s", entry["legs"]["Ember"])


class VisibilityTest(_Drawn):
    def test_the_other_tribes_council_never_reaches_your_reputation(self) -> None:
        self._result(1, tribes.EMBER)
        speaker, named = self.tide[0], self.ember[0]
        tc._insert_story_event(
            self.conn, turn_id=1, round_number=1, phase="tribal", kind="tribal_council", scene="tribal", shot="x",
            actor_ids=["host"], target_ids=[], visibility="audience", title="Tribal Council", dialogue="x",
            payload={"speaker_lines": [{"agent_id": speaker, "text": f"{self.names[named]} is the real threat."}]},
        )
        brief = build_agent_episode_context(self.conn, actor_id=named, round_number=2, current_step="x")["situation_brief"]
        self.assertNotIn("the real threat", json.dumps(brief))

    def test_the_other_tribes_meetings_are_not_meetings_without_you(self) -> None:
        tide_talk = [{"started_by": self.names[self.tide[0]], "with": [self.names[a] for a in self.tide[:2]]}]
        tc._insert_story_event(
            self.conn, turn_id=1, round_number=1, phase="camp", kind="camp_meetings", scene="camp", shot="x",
            actor_ids=["host"], target_ids=[], visibility="audience", title="Meetings", dialogue="x",
            payload={"meetings": tide_talk, "visible_to": sorted(self.tide), "tribe": tribes.TIDE},
        )
        text = json.dumps(build_agent_episode_context(self.conn, actor_id=self.ember[0], round_number=1, current_step="x"))
        self.assertNotIn("went ahead without you", text)
        self.assertNotRegex(text, r'"meetings_held_without_you":\s*[1-9]')

    def test_the_jury_is_five_and_pre_merge_boots_are_not_on_it(self) -> None:
        self.assertEqual(tribes.jury_size(self.conn), tribes.merge_at(len(self.players)) - 3)


if __name__ == "__main__":
    unittest.main()
