"""Jurors judge what they saw and heard, question every finalist, and are told what to reward."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database
from backend import turn_controller as tc
from backend.openrouter_client import AgentAction

FINALE = 13


class JuryDossierTest(unittest.TestCase):
    def setUp(self) -> None:
        env = patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "LLM_PROVIDER": "openrouter"}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(temp_dir.name) / "survivor.db"
        self.addCleanup(setattr, database, "DATABASE_PATH", original)
        database.seed_demo(reset=True, roster_preset="cheap_recent_openrouter")
        self.conn = database.get_db_connection()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.addCleanup(self.conn.close)
        ids = [row["agent_id"] for row in self.conn.execute("SELECT agent_id FROM Agents ORDER BY agent_id")]
        self.finalists, self.jury = ids[:3], ids[3:]
        for round_offset, juror in enumerate(self.jury):
            self.conn.execute(
                "UPDATE Agents SET status = 'eliminated', elimination_round = ? WHERE agent_id = ?",
                (7 + round_offset, juror),
            )
        self.alias = {row["agent_id"]: row["pseudonym"] for row in self.conn.execute("SELECT agent_id, pseudonym FROM Agents")}

    def test_dossier_comes_from_the_tables(self) -> None:
        f, other, _ = self.finalists
        victim = self.jury[0]
        self.conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (7, 0, ?, ?, 1)", (f, victim))
        self.conn.execute("INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (7, 0, ?, ?, 1)", (victim, f))
        # f promised `other` a vote for someone else, then voted for victim: broken
        self.conn.execute(
            "INSERT INTO Promises (round, promiser_id, listener_id, target_id, discussion_step) VALUES (7, ?, ?, ?, 'camp_talk_0')",
            (f, other, self.jury[1]),
        )
        dossier = tc._finalist_dossier(self.conn, f)
        self.assertEqual(dossier["votes_cast"], [{"round": 7, "voted_for": self.alias[victim]}])
        self.assertEqual(dossier["votes_received_by_round"], [{"round": 7, "votes": 1}])
        self.assertEqual(dossier["promises_made"], 1)
        self.assertEqual(dossier["promises_kept"], 0)
        self.assertEqual(dossier["promises_broken"][0]["actual_vote"], self.alias[victim])

    def test_dossier_judges_whether_moves_worked(self) -> None:
        f, other, _ = self.finalists
        first, second, *_ = self.jury
        self.conn.execute("UPDATE Agents SET status = 'eliminated', elimination_round = 1 WHERE agent_id = ?", (first,))
        # f is first to commit to the elimination, then breaks a promise to other and the target still goes home
        self.conn.execute(
            "INSERT INTO Promises (round, promiser_id, listener_id, target_id, discussion_step) VALUES (1, ?, ?, ?, 'camp_talk_0')",
            (f, other, first),
        )
        self.conn.execute(
            "INSERT INTO Promises (round, promiser_id, listener_id, target_id, discussion_step) VALUES (1, ?, ?, ?, 'camp_talk_1')",
            (other, f, first),
        )
        self.conn.execute(
            "INSERT INTO Promises (round, promiser_id, listener_id, target_id, discussion_step) VALUES (1, ?, ?, ?, 'camp_talk_2')",
            (f, other, second),  # told other it would vote second (a promise to vote for the listener itself is no promise)
        )
        for voter, target in ((f, first), (other, first), (first, f)):
            self.conn.execute(
                "INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed) VALUES (1, 0, ?, ?, 1)", (voter, target)
            )
        dossier = tc._finalist_dossier(self.conn, f)
        self.assertEqual(dossier["first_to_commit_to_the_elimination_in_rounds"], [1])
        self.assertEqual(tc._finalist_dossier(self.conn, other)["first_to_commit_to_the_elimination_in_rounds"], [])
        self.assertEqual(dossier["voted_with_the_result"], "1 of 1")
        self.assertEqual(dossier["survived_votes_against_in_rounds"], [{"round": 1, "votes_against": 1}])
        broken = dossier["broken_promises_and_what_they_achieved"]
        self.assertEqual(len(broken), 1)
        self.assertTrue(broken[0]["their_vote_eliminated_someone"])
        # the strategic record is listed before the counts of promises kept
        keys = list(dossier)
        self.assertLess(keys.index("first_to_commit_to_the_elimination_in_rounds"), keys.index("promises_kept"))

    def test_a_juror_who_never_names_a_finalist_abstains_and_the_season_finishes(self) -> None:
        silent, *others = self.jury
        winner = self.finalists[2]

        def action(**kwargs):
            # the silent juror names a fellow juror every time (as Command R7B did)
            target = None if kwargs["actor"]["agent_id"] == silent else winner
            return AgentAction(dialogue="My vote.", inner_thought="", model_id="m", target_id=target)

        state = {"current_round": 9}
        self.conn.execute("UPDATE GameState SET current_round = 9")
        with patch.object(tc, "should_use_live_llm", return_value=True), patch.object(
            tc, "live_llm_provider", return_value="openrouter"
        ), patch.object(tc, "build_agent_episode_context", return_value={}), patch.object(
            tc, "request_agent_action", side_effect=action
        ):
            for index, juror in enumerate(self.jury):
                tc._apply_step(self.conn, state, f"jury_vote_{juror}", 100 + index, index)
            tc._apply_step(self.conn, state, "winner_declared", 200, 99)
        votes = [tuple(row) for row in self.conn.execute("SELECT juror_id, finalist_id FROM JuryVotes")]
        self.assertEqual(sorted(votes), sorted((juror, winner) for juror in others))
        self.assertEqual(self.conn.execute("SELECT winner FROM GameState").fetchone()[0], winner)
        abstained = self.conn.execute(
            "SELECT dialogue FROM StoryEvents WHERE kind = 'jury_vote' AND actor_ids LIKE ?", (f"%{silent}%",)
        ).fetchone()[0]
        self.assertIn("not counted", abstained)

    @patch.dict(os.environ, {"SURVIVOR_JURY_RULE": "standard"})  # the strategic rule
    def test_jury_vote_prompt_carries_the_standard_and_no_record(self) -> None:
        seen: list[str] = []

        def action(**kwargs):
            seen.append(kwargs["scene_context"])
            return AgentAction(dialogue="My vote.", inner_thought="", model_id="m", target_id=self.finalists[1])

        with patch.object(tc, "should_use_live_llm", return_value=True), patch.object(
            tc, "live_llm_provider", return_value="openrouter"
        ), patch.object(tc, "build_agent_episode_context", return_value={}), patch.object(
            tc, "request_agent_action", side_effect=action
        ):
            decision = tc._resolve_jury_decision(self.conn, self.jury[0], f"jury_vote_{self.jury[0]}")
        self.assertEqual(decision.finalist_id, self.finalists[1])
        self.assertIn("best strategic game", seen[0])
        self.assertIn("A clean record is not the goal", seen[0])
        self.assertIn("Do not vote on the final pitch alone", seen[0])
        # rules v47: a juror knows what a juror on the show knows; nobody hands it the finalists' record
        self.assertNotIn("first_to_commit", seen[0])
        self.assertNotIn("Finalist records", seen[0])
        self.assertIn("what you saw and heard", seen[0])

    def test_own_judgment_rule_drops_the_prescribed_standard_everywhere(self) -> None:
        from backend.llm_context import build_agent_episode_context
        from backend.openrouter_client import _strategy_priorities

        seen: list[str] = []

        def action(**kwargs):
            seen.append(kwargs["scene_context"])
            return AgentAction(dialogue="My vote.", inner_thought="", model_id="m", target_id=self.finalists[0])

        with patch.dict(os.environ, {"SURVIVOR_JURY_RULE": "own_judgment"}), patch.object(
            tc, "should_use_live_llm", return_value=True
        ), patch.object(tc, "live_llm_provider", return_value="openrouter"), patch.object(
            tc, "build_agent_episode_context", return_value={}
        ), patch.object(tc, "request_agent_action", side_effect=action):
            tc._resolve_jury_decision(self.conn, self.jury[0], f"jury_vote_{self.jury[0]}")
            rules = " ".join(build_agent_episode_context(self.conn, actor_id=self.finalists[0], round_number=9, current_step="x")["game_rules"])
            priorities = _strategy_priorities("jury_vote")
        for text in (seen[0], rules, priorities):
            self.assertIn("by their own judgment" if text is rules else "by your own judgment", text)
            self.assertNotIn("best strategic game", text)
            self.assertNotIn("clean record", text)
        # rules v47: no record of the finalists in front of the juror
        self.assertNotIn("first_to_commit", seen[0])
        # own judgment is the default; the strategic standard is the switch
        self.assertIn("by your own judgment", tc.jury_standard())
        with patch.dict(os.environ, {"SURVIVOR_JURY_RULE": "standard"}):
            self.assertIn("best strategic game", tc.jury_standard())

    def test_every_juror_questions_every_finalist(self) -> None:
        # rules v47: before, each juror questioned one finalist of its choosing, and in the
        # first frontier season four of five questioned the same one
        asked: list[tuple[str, str]] = []

        def action(**kwargs):
            actor = kwargs["actor"]["agent_id"]
            if actor in self.jury:
                # a juror naming another target is still asking the finalist whose turn it is
                return AgentAction(dialogue="Why did you break your promise?", inner_thought="", model_id="m", target_id=self.finalists[0])
            asked.append((actor, kwargs["scene_context"]))
            return AgentAction(dialogue="Because it won me the vote.", inner_thought="", model_id="m")

        with patch.object(tc, "should_use_live_llm", return_value=True), patch.object(
            tc, "live_llm_provider", return_value="openrouter"
        ), patch.object(tc, "build_agent_episode_context", return_value={}), patch.object(
            tc, "request_agent_action", side_effect=action
        ):
            event = tc._jury_questions_event(self.conn, FINALE, 1)
        questions = event["payload"]["cross_examination"]
        self.assertEqual(len(questions), len(self.jury) * len(self.finalists))
        for juror in self.jury:
            self.assertEqual(sorted(q["finalist"] for q in questions if q["juror"] == juror), sorted(self.finalists))
        self.assertEqual(sorted({actor for actor, _ in asked}), sorted(self.finalists))
        self.assertEqual(len(asked), len(self.jury) * len(self.finalists))
        # each juror's order is its own draw, not seat order for everyone
        orders = {tuple(q["finalist"] for q in questions if q["juror"] == juror) for juror in self.jury}
        self.assertGreater(len(orders), 1)
        # only what the jurors asked: no scripted line stored as a juror's words (2026-11-30)
        texts = [line["text"] for line in event["payload"]["speaker_lines"]]
        self.assertNotIn(tc.SCRIPTED_JURY_LINE, texts)
        self.assertIn("Why did you break your promise?", texts)


if __name__ == "__main__":
    unittest.main()


class FinalePersuasionTest(unittest.TestCase):
    """Finalists question each other and rebut; jurors read what was said."""

    setUp = JuryDossierTest.setUp

    def test_finale_order_puts_persuasion_around_the_jury_questions(self) -> None:
        steps = tc._finale_steps(self.conn)
        order = [step for step in steps if not step.startswith(("finale_pitch_", "jury_vote_"))]
        self.assertEqual(
            order,
            ["finale_intro", "finale_crossfire", "jury_questions", "finale_rebuttal", "jury_deliberation", "jury_runoff", "winner_declared"],
        )
        self.assertLess(max(i for i, s in enumerate(steps) if s.startswith("finale_pitch_")), steps.index("finale_crossfire"))
        self.assertLess(steps.index("finale_rebuttal"), min(i for i, s in enumerate(steps) if s.startswith("jury_vote_")))

    def test_crossfire_and_rebuttal_reach_the_jurors_record(self) -> None:
        a, b, c = self.finalists

        def action(**kwargs):
            actor = kwargs["actor"]["agent_id"]
            step = kwargs["step"]
            if step == "finale_crossfire":
                target = kwargs["allowed_targets"][0]["agent_id"]
                return AgentAction(dialogue=f"Q from {actor}", inner_thought="", model_id="m", target_id=target)
            if step == "jury_questions" and "asks you" in kwargs["scene_context"]:
                return AgentAction(dialogue=f"A from {actor}", inner_thought="", model_id="m")
            if step == "finale_rebuttal":
                return AgentAction(dialogue=f"Rebuttal from {actor}", inner_thought="", model_id="m")
            return AgentAction(dialogue="?", inner_thought="", model_id="m")

        with patch.object(tc, "should_use_live_llm", return_value=True), patch.object(
            tc, "live_llm_provider", return_value="openrouter"
        ), patch.object(tc, "build_agent_episode_context", return_value={}), patch.object(
            tc, "request_agent_action", side_effect=action
        ):
            crossfire = tc._finale_crossfire_event(self.conn, 9, 1)
            rebuttal = tc._finale_rebuttal_event(self.conn, 9, 2)
        lines = crossfire["payload"]["speaker_lines"]
        self.assertEqual([line["text"] for line in lines if "question_to" in line], [f"Q from {a}", f"Q from {b}", f"Q from {c}"])
        self.assertTrue(all(line["question_to"] != line["agent_id"] for line in lines if "question_to" in line))
        self.assertEqual(len([line for line in lines if "answer_to" in line]), 3)
        self.assertEqual([line["text"] for line in rebuttal["payload"]["speaker_lines"]], [f"Rebuttal from {f}" for f in (a, b, c)])

        from backend.llm_context import build_agent_episode_context

        juror_view = json.dumps(build_agent_episode_context(self.conn, actor_id=self.jury[0], round_number=9, current_step="jury_vote"))
        self.assertIn(f"Q from {a}", juror_view)
        self.assertIn(f"Rebuttal from {c}", juror_view)


class FairerFinaleTest(unittest.TestCase):
    """Rules v47 (Danny, 2026-11-30): shared first-to-commit credit, two deliberation passes, and a finale
    record the size limit never trims."""

    setUp = JuryDossierTest.setUp

    def _promise(self, rnd: int, by: str, target: str, step: str) -> None:
        listener = next(a for a in self.finalists + self.jury if a not in (by, target))
        self.conn.execute(
            "INSERT INTO Promises (round, promiser_id, listener_id, target_id, discussion_step) VALUES (?,?,?,?,?)",
            (rnd, by, listener, target, step),
        )

    def test_first_to_commit_is_shared_by_everyone_in_the_first_talk(self) -> None:
        a, b, c = self.finalists
        out = self.jury[0]  # left in round 7
        self._promise(7, a, self.jury[1], "camp_talk_0")  # not the player who left: no credit
        self._promise(7, b, out, "camp_talk_1")
        self._promise(7, c, out, "camp_talk_1")  # same talk step, stored second
        self._promise(7, a, out, "camp_talk_2")  # a later talk
        self.assertEqual(tc.first_committers(self.conn)[7], [b, c])
        dossier = tc._finalist_dossier(self.conn, c)
        self.assertEqual(dossier["first_to_commit_to_the_elimination_in_rounds"], [7])
        self.assertEqual(dossier["first_to_commit_shared_with"], {7: [self.alias[b]]})
        self.assertEqual(tc._finalist_dossier(self.conn, a)["first_to_commit_to_the_elimination_in_rounds"], [])

    def test_the_jury_deliberates_twice_in_a_drawn_order_then_its_reverse(self) -> None:
        spoke: list[str] = []

        def action(**kwargs):
            spoke.append(kwargs["actor"]["agent_id"])
            return AgentAction(dialogue=f"line {len(spoke)}", inner_thought="", model_id="m")

        with patch.object(tc, "should_use_live_llm", return_value=True), patch.object(
            tc, "live_llm_provider", return_value="openrouter"
        ), patch.object(tc, "build_agent_episode_context", return_value={}), patch.object(
            tc, "request_agent_action", side_effect=action
        ):
            event = tc._jury_deliberation_event(self.conn, FINALE, 1)
        n = len(self.jury)
        self.assertEqual(len(spoke), 2 * n)
        first, second = spoke[:n], spoke[n:]
        self.assertEqual(sorted(first), sorted(self.jury))
        self.assertEqual(second, list(reversed(first)))
        self.assertEqual(first, tc._seeded_order(self.jury, "jury-deliberation", FINALE))
        lines = event["payload"]["speaker_lines"]
        self.assertEqual([line["pass"] for line in lines], [1] * n + [2] * n)
        self.assertEqual(event["payload"]["participant_ids"], first)

    def test_the_finale_record_survives_the_size_limit(self) -> None:
        from backend import llm_context

        a = self.finalists[0]
        # far more than the context's size limit of older public talk
        for i in range(120):
            tc._insert_story_event(self.conn, turn_id=1, round_number=8, phase="camp", kind="conversation", scene="camp",
                                   shot="x", actor_ids=[self.finalists[1]], target_ids=[], visibility="audience",
                                   title="Talk", dialogue="filler " * 200, subtitle="", duration_ms=1, animation="x", payload={})
        tc._insert_story_event(self.conn, turn_id=2, round_number=FINALE, phase="finale", kind="finale_pitch", scene="finale",
                               shot="x", actor_ids=[a], target_ids=[], visibility="audience", title="Pitch",
                               dialogue="Vote for me: I moved every count.", subtitle="", duration_ms=1, animation="x", payload={})
        tc._insert_story_event(self.conn, turn_id=3, round_number=FINALE, phase="finale", kind="jury_deliberation", scene="finale",
                               shot="x", actor_ids=self.jury, target_ids=[], visibility="audience", title="Deliberation",
                               dialogue="", subtitle="", duration_ms=1, animation="x",
                               payload={"speaker_lines": [{"agent_id": self.jury[0], "text": "Jurors only."}],
                                        "privacy": "participants_only", "participant_ids": self.jury})
        juror = llm_context.build_agent_episode_context(self.conn, actor_id=self.jury[1], round_number=FINALE, current_step="jury_vote")
        self.assertGreater(juror["context_digest"]["trimmed_events"], 0)
        self.assertIn({"part": "final pitch", "speaker": self.alias[a], "text": "Vote for me: I moved every count."}, juror["finale_record"])
        self.assertIn("Jurors only.", json.dumps(juror["finale_record"]))
        # the finalists never hear the deliberation, and nothing appears twice
        finalist = llm_context.build_agent_episode_context(self.conn, actor_id=a, round_number=FINALE, current_step="x")
        self.assertNotIn("Jurors only.", json.dumps(finalist))
        self.assertEqual(json.dumps(juror).count("Vote for me: I moved every count."), 1)


class JuryLikeTheShowTest(unittest.TestCase):
    """Rules v47 (Danny, 2026-11-30): sealed jury votes, and a juror knows what a juror on the show knows."""

    setUp = JuryDossierTest.setUp

    def _event(self, rnd: int, phase: str, kind: str, text: str, **payload) -> None:
        tc._insert_story_event(self.conn, turn_id=1, round_number=rnd, phase=phase, kind=kind, scene=phase, shot="x",
                               actor_ids=[self.finalists[0]], target_ids=[], visibility="audience", title=kind,
                               dialogue=text, subtitle="", duration_ms=1, animation="x", payload=payload)

    def test_a_jury_vote_is_sealed(self) -> None:
        first, second = self.jury[0], self.jury[1]

        decision = tc.JuryDecision(self.finalists[0], "SECRET REASON", "openrouter")
        event = tc._jury_vote_event(self.conn, FINALE, 1, first, decision)
        self.assertEqual(event["payload"]["privacy"], "participants_only")
        self.assertEqual(event["payload"]["participant_ids"], [first])
        from backend.llm_context import build_agent_episode_context

        later = json.dumps(build_agent_episode_context(self.conn, actor_id=second, round_number=FINALE, current_step=f"jury_vote_{second}"))
        self.assertNotIn("SECRET REASON", later)
        self.assertNotIn("My vote goes to them.", later)

    def test_a_juror_sees_councils_and_the_finale_but_not_camp_or_challenges(self) -> None:
        from backend import llm_context

        juror = self.jury[0]  # voted out in round 7
        self._event(7, "camp", "camp_meetings", "SEEN BEFORE LEAVING")
        self._event(8, "camp", "camp_meetings", "CAMP AFTER LEAVING")
        self._event(8, "challenge", "challenge_result", "CHALLENGE AFTER LEAVING")
        self._event(8, "tribal", "tribal_council", "", speaker_lines=[{"agent_id": self.finalists[0], "text": "COUNCIL AFTER LEAVING"}])
        self._event(FINALE, "finale", "finale_pitch", "THE PITCH")
        view = llm_context.build_agent_episode_context(self.conn, actor_id=juror, round_number=FINALE, current_step=f"jury_vote_{juror}")
        text = json.dumps(view)
        self.assertIn("SEEN BEFORE LEAVING", text)
        self.assertNotIn("CAMP AFTER LEAVING", text)
        self.assertNotIn("CHALLENGE AFTER LEAVING", text)
        self.assertIn("COUNCIL AFTER LEAVING", json.dumps(view["councils_you_sat_in_on_as_a_juror"]))
        self.assertIn("THE PITCH", json.dumps(view["finale_record"]))
        self.assertEqual(view["situation_brief"]["you"]["voted_out_in_round"], 7)
        self.assertTrue(all(c["round"] <= 7 for c in view["challenge_history"]))
        # a player still in the game sees camp life as before
        still_in = json.dumps(llm_context.build_agent_episode_context(self.conn, actor_id=self.finalists[1], round_number=FINALE, current_step="x"))
        self.assertIn("CAMP AFTER LEAVING", still_in)


class JuryHouseTest(unittest.TestCase):
    """Rules v47 (Danny, 2026-11-30): the jurors talk among themselves between councils."""

    setUp = JuryDossierTest.setUp

    def _talk(self, round_number: int) -> tuple[dict | None, list[str]]:
        spoke: list[str] = []

        def action(**kwargs):
            spoke.append(kwargs["actor"]["agent_id"])
            return AgentAction(dialogue=f"news {len(spoke)}", inner_thought="", model_id="m")

        with patch.object(tc, "should_use_live_llm", return_value=True), patch.object(
            tc, "live_llm_provider", return_value="openrouter"
        ), patch.object(tc, "build_agent_episode_context", return_value={}), patch.object(
            tc, "request_agent_action", side_effect=action
        ):
            return tc._jury_house_event(self.conn, round_number, 1), spoke

    def test_the_newest_juror_speaks_first_and_only_jurors_hear(self) -> None:
        newest = max(self.jury, key=lambda aid: self.conn.execute("SELECT elimination_round FROM Agents WHERE agent_id = ?", (aid,)).fetchone()[0])
        rnd = self.conn.execute("SELECT elimination_round FROM Agents WHERE agent_id = ?", (newest,)).fetchone()[0]
        event, spoke = self._talk(rnd)
        self.assertEqual(spoke[0], newest)
        self.assertEqual(sorted(spoke), sorted(self.jury))
        self.assertEqual(event["payload"]["privacy"], "participants_only")
        self.assertEqual(sorted(event["payload"]["participant_ids"]), sorted(self.jury))
        from backend.llm_context import build_agent_episode_context

        juror_view = build_agent_episode_context(self.conn, actor_id=self.jury[0], round_number=rnd, current_step="x")
        self.assertIn("news 1", json.dumps(juror_view["jury_house_talks"]))
        finalist_view = json.dumps(build_agent_episode_context(self.conn, actor_id=self.finalists[0], round_number=rnd, current_step="x"))
        self.assertNotIn("news 1", finalist_view)

    def test_no_talk_with_one_juror(self) -> None:
        for juror in self.jury[1:]:
            self.conn.execute("UPDATE Agents SET status = 'active', elimination_round = NULL WHERE agent_id = ?", (juror,))
        event, spoke = self._talk(7)
        self.assertIsNone(event)
        self.assertEqual(spoke, [])

    def test_the_talk_follows_each_council(self) -> None:
        state = {"phase": "merge", "phase_step": "elimination", "current_round": 8}
        with patch.dict(os.environ, {"AGENT_SURVIVOR_FAST_BENCHMARK": "1"}):
            steps = tc._phase_steps(self.conn, state)
        self.assertEqual(steps[steps.index("parting_words") + 1], "juror_house")
        self.assertIn("juror_house", tc.POST_VOTE_STEPS)


if __name__ == "__main__":
    unittest.main()
