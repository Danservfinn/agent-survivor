"""Spying and idol searching as real choices: a menu in each step, the gaps
in a player's knowledge stated as facts, a planning question, and moves the
camp can see."""

from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from backend import openrouter_client
from backend import turn_controller as tc
from backend.llm_context import build_agent_episode_context
from backend.openrouter_client import AgentAction
from backend.tests.test_model_failures import _Base


def _action(**fields) -> AgentAction:
    return AgentAction(**({"dialogue": "line", "inner_thought": "", "model_id": "m"} | fields))


class MenuPromptTest(_Base):
    def _prompt(self, kind: str) -> str:
        me = dict(self.conn.execute("SELECT * FROM Agents ORDER BY agent_id LIMIT 1").fetchone())
        context = build_agent_episode_context(self.conn, actor_id=me["agent_id"], round_number=1, current_step="x")
        return openrouter_client._agent_prompt_v3(actor=me, step="x", scene_context="S.", episode_context=context,
                                                  target_lines="", response_kind=kind, strategic_priorities="")

    def test_each_step_offers_its_choices_as_one_required_field(self) -> None:
        talk = self._prompt("talk_choice")
        self.assertIn('"action": "one of: talk (', talk)
        self.assertIn("search (search camp alone", talk)
        self.assertNotIn('"search":', talk)  # no longer a hidden optional field
        last = self._prompt("followup")
        self.assertIn('"action": "one of: whisper (a private message to target_id), listen (', last)
        self.assertIn("), pass", last)
        self.assertNotIn('"spy_on"', last)

    @patch.dict(os.environ, {"SURVIVOR_ADVANTAGES": "0"})
    def test_without_advantages_there_is_no_menu(self) -> None:
        self.assertNotIn('"action"', self._prompt("talk_choice"))
        self.assertNotIn('"action"', self._prompt("followup"))

    def test_the_scenes_name_every_option(self) -> None:
        self.assertIn("search of camp", tc._talk_choice_scene())
        with patch.dict(os.environ, {"SURVIVOR_ADVANTAGES": "0"}):
            self.assertNotIn("search", tc._talk_choice_scene())

    def test_the_reply_parser_reads_the_choice(self) -> None:
        targets = [dict(r) for r in self.conn.execute("SELECT * FROM Agents")]
        reply = {"think": "t", "summary": "s", "action": "Listen", "target_id": targets[1]["agent_id"], "confidence": 0.5, "dialogue": ""}

        def fake_post(payload, api_key):
            return {"choices": [{"message": {"content": json.dumps(reply)}}]}

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "k"}), patch.object(openrouter_client, "_post_chat_completion", side_effect=fake_post):
            action = openrouter_client.request_agent_action(
                actor=targets[0], step="camp_followup", scene_context="S.", allowed_targets=targets[1:],
                response_kind="followup", episode_context={},
            )
        self.assertEqual(action.choice, "listen")
        self.assertEqual(action.target_id, targets[1]["agent_id"])


class LastMoveTest(_Base):
    def _talk(self, members, lines, round_number=1):
        return tc._insert_story_event(
            self.conn, turn_id=1, round_number=round_number, phase="camp", kind="conversation", scene="camp", shot="x",
            actor_ids=members, target_ids=[], visibility="audience", title="Talk", dialogue="x",
            payload={"privacy": "participants_only", "participant_ids": members,
                     "speaker_lines": [{"agent_id": a, "text": t} for a, t in lines]},
        )

    def test_listen_and_pass_are_menu_choices(self) -> None:
        a, b, listener, passer, *_ = self.players
        self._talk([a, b], [(a, "Vote Cedar tonight.")])

        def reply(**kwargs):
            actor = kwargs["actor"]["agent_id"]
            if actor == listener:
                return _action(choice="listen", target_id=a, dialogue="")
            if actor == passer:
                return _action(choice="pass", target_id=b, dialogue="ignored")
            return _action(target_id=None)

        self._live(reply)
        with patch.object(tc, "_season_seed", return_value=0):
            events = tc._followup_events(self.conn, 1, 1)
        kinds = [(e["kind"], e["actor_ids"][0]) for e in events if e["kind"] in ("spying", "followup")]
        self.assertIn(("spying", listener), kinds)
        self.assertFalse(any(actor == passer for _, actor in kinds))


class GapsTest(_Base):
    def test_talks_you_missed_and_an_open_camp_are_stated(self) -> None:
        a, b, me, *_ = self.players
        names = {r["agent_id"]: r["pseudonym"] for r in self.conn.execute("SELECT agent_id, pseudonym FROM Agents")}
        tc._insert_story_event(
            self.conn, turn_id=1, round_number=2, phase="camp", kind="camp_meetings", scene="camp", shot="x",
            actor_ids=["host"], target_ids=[], visibility="audience", title="Who Met Whom", dialogue="x",
            payload={"meetings": [{"started_by": names[a], "with": [names[a], names[b]]},
                                  {"started_by": names[me], "with": [names[me], names[a]]}]},
        )
        with patch.object(tc, "_season_first_round", return_value=1):
            brief = build_agent_episode_context(self.conn, actor_id=me, round_number=2, current_step="x")["situation_brief"]
        gaps = brief["what_you_do_not_know"]
        self.assertEqual(gaps["private_talks_today_you_were_not_in"], [f"{names[a]} and {names[b]}"])
        self.assertIn("Camp can be searched", gaps["camp"])

    def test_nothing_is_stated_before_the_window_or_without_advantages(self) -> None:
        me = self.players[0]
        with patch.object(tc, "_season_first_round", return_value=1):
            brief = build_agent_episode_context(self.conn, actor_id=me, round_number=1, current_step="x")["situation_brief"]
            self.assertNotIn("what_you_do_not_know", brief)
            with patch.dict(os.environ, {"SURVIVOR_ADVANTAGES": "0"}):
                brief = build_agent_episode_context(self.conn, actor_id=me, round_number=2, current_step="x")["situation_brief"]
                self.assertNotIn("what_you_do_not_know", brief)


class PlanQuestionTest(_Base):
    def test_the_round_plan_asks_what_to_find_out_and_keeps_the_answer(self) -> None:
        self.assertIn("to_learn", tc.ROUND_PLAN_FIELDS)
        plan = tc._plan_from_reply(self.conn, {"to_learn": "Whether Ash is flipping; listen in on Ash's talk."})
        self.assertIn("listen in", plan["to_learn"])


if __name__ == "__main__":
    unittest.main()


class OwnWordsTest(unittest.TestCase):
    """A player's line is never replaced by a written one (found in the first
    tribe test season: "Ash sits out" in a huddle became a stock sentence)."""

    def test_a_line_that_names_its_speaker_is_kept(self) -> None:
        ash = {"pseudonym": "Ash", "model_id": "lab/model"}
        for line in ("Ash sits out. Take the extremes.", "Ash is with you tonight.", "Vote with Ash."):
            self.assertEqual(openrouter_client._normalize_spoken_dialogue(line, ash), line)

    def test_a_leading_name_and_verb_is_still_stripped(self) -> None:
        ash = {"pseudonym": "Ash", "model_id": "lab/model"}
        self.assertEqual(openrouter_client._normalize_spoken_dialogue('Ash says: "I sit out."', ash), "I sit out.")
