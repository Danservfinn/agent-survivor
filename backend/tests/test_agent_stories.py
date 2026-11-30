"""Each agent's story (backend/agent_stories.py): built from the record, checked against it."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import agent_stories


def _season(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    db = folder / "season.db"
    c = sqlite3.connect(db)
    c.executescript("""
    CREATE TABLE Agents (agent_id TEXT, pseudonym TEXT, display_name TEXT, model_id TEXT, elimination_round INTEGER);
    CREATE TABLE GameState (winner TEXT);
    CREATE TABLE StoryEvents (id INTEGER PRIMARY KEY, round INTEGER, kind TEXT, actor_ids TEXT, target_ids TEXT, visibility TEXT, dialogue TEXT, subtitle TEXT, payload TEXT);
    CREATE TABLE TribeRounds (round INTEGER, agent_id TEXT, tribe TEXT);
    CREATE TABLE PrivatePlans (id INTEGER PRIMARY KEY, round INTEGER, agent_id TEXT, plan TEXT);
    CREATE TABLE RoundThoughts (id INTEGER PRIMARY KEY, round INTEGER, agent_id TEXT, step TEXT, text TEXT, noticed TEXT);
    CREATE TABLE Votes (id INTEGER PRIMARY KEY, round INTEGER, voter_id TEXT, target_id TEXT, is_revote INTEGER, predicted_eliminated TEXT, prediction_confidence REAL);
    """)
    c.executemany("INSERT INTO Agents VALUES (?,?,?,?,?)", [
        ("agent-01", "Maple", "Muse Wonder", "meta/muse-wonder", None),
        ("agent-02", "Ash", "MiMo V2.6 Pro", "xiaomi/mimo-v2.6-pro", None),
        ("agent-09", "Alder", "GPT-6.2 Astra Pro", "openai/gpt-6.2-astra-pro", 2),
    ])
    c.execute("INSERT INTO GameState VALUES (NULL)")
    c.executemany("INSERT INTO TribeRounds VALUES (?,?,?)", [(2, a, "Ember") for a in ("agent-01", "agent-02", "agent-09")])
    c.execute("INSERT INTO StoryEvents (round, kind, actor_ids, target_ids, visibility, dialogue, subtitle, payload) VALUES (2,'elimination','[\"host\"]','[\"agent-09\"]','audience','Alder, your run ends here.','',?)",
              (json.dumps({"eliminated_id": "agent-09", "final_tally": {"agent-09": 4, "agent-01": 2}}),))
    c.execute("INSERT INTO StoryEvents (round, kind, actor_ids, target_ids, visibility, dialogue, subtitle, payload) VALUES (2,'tribal_council','[]','[]','audience','2 players spoke.','',?)",
              (json.dumps({"speaker_lines": [{"agent_id": "agent-01", "text": "Alder keeps changing the name, so my vote stays on Alder."},
                                             {"agent_id": "agent-09", "text": "One Maple vote forces a tie."}]}),))
    c.execute("INSERT INTO PrivatePlans (round, agent_id, plan) VALUES (2,'agent-09',?)", (json.dumps({"expected_out": "agent-02", "allies": "Aspen and Cedar"}),))
    c.execute("INSERT INTO RoundThoughts (round, agent_id, step, text, noticed) VALUES (2,'agent-02','camp_talk_1','I tell Alder honestly that they are the target.','Alder is already isolated and cannot rally a real counter.')")
    c.execute("INSERT INTO RoundThoughts (round, agent_id, step, text, noticed) VALUES (2,'agent-09','vote_booth','I show my Maple ballot.',NULL)")
    c.executemany("INSERT INTO Votes (round, voter_id, target_id, is_revote, predicted_eliminated, prediction_confidence) VALUES (?,?,?,?,?,?)", [
        (2, "agent-01", "agent-09", 0, "agent-09", 0.85), (2, "agent-02", "agent-09", 0, "agent-09", 0.85), (2, "agent-09", "agent-01", 0, "agent-01", 0.03)])
    c.commit()
    c.close()
    return folder


GOOD = """---
agent: agent-09
model: GPT-6.2 Astra Pro
writer: anthropic/claude-opus-5.5
---
**Voted out in round 2: it had no firm ally.**

## The game it played

GPT-6.2 Astra Pro counted on two allies.

## How it went out

MiMo V2.6 Pro saw that "Alder is already isolated and cannot rally a real counter." It lost 4-2 and gave its own vote a 3% chance.
"""


class AgentStoriesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.season = _season(Path(self.tmp.name) / "20261130-000000-test")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_dossier_holds_the_vote_the_thoughts_and_the_names(self) -> None:
        d = agent_stories.dossier(self.season, "agent-09")
        self.assertEqual(d["agent"]["model"], "GPT-6.2 Astra Pro")
        r2 = next(r for r in d["rounds"] if r["round"] == 2)
        self.assertEqual(r2["voted_out"]["final_tally"], {"GPT-6.2 Astra Pro": 4, "Muse Wonder": 2})
        self.assertEqual(r2["your_private_plan"]["expected_out"], "MiMo V2.6 Pro")  # an id becomes a name
        self.assertTrue(any("isolated" in x.get("noticed", "") for x in r2["others_about_you"]))
        self.assertTrue(any(x["text"].startswith("One Maple vote") for x in r2["you_said"]))
        self.assertEqual(len(r2["every_vote_at_your_council"]), 3)
        self.assertEqual(r2["your_vote"][0]["your_confidence"], 0.03)

    def test_a_story_true_to_the_record_passes(self) -> None:
        d = agent_stories.dossier(self.season, "agent-09")
        self.assertEqual(agent_stories.check(GOOD, self.season, d), [])

    def test_a_misquote_or_an_invented_figure_is_caught(self) -> None:
        d = agent_stories.dossier(self.season, "agent-09")
        bad = GOOD.replace("cannot rally a real counter", "could never rally anyone").replace("4-2", "5-1")
        problems = agent_stories.check(bad, self.season, d)
        self.assertTrue(any("quotation" in p for p in problems))
        self.assertTrue(any("number 5" in p for p in problems))

    def test_a_full_stop_inside_the_marks_is_not_a_misquote(self) -> None:
        d = agent_stories.dossier(self.season, "agent-09")
        story = GOOD.replace('counter." It lost', 'counter." It lost').replace("cannot rally a real counter.", "cannot rally a real counter,")
        self.assertEqual(agent_stories.check(story, self.season, d), [])

    def test_for_report_leaves_out_a_failing_story(self) -> None:
        with mock.patch.object(agent_stories, "STORIES_DIR", Path(self.tmp.name) / "stories"):
            folder = agent_stories.STORIES_DIR / self.season.name
            folder.mkdir(parents=True)
            (folder / "agent-09.md").write_text(GOOD)
            (folder / "agent-01.md").write_text(GOOD.replace("4-2", "7-0"))
            out = agent_stories.for_report(self.season, {"models": []})
        self.assertEqual(sorted(out), ["agent-09"])
        self.assertEqual(out["agent-09"]["writer"], "anthropic/claude-opus-5.5")
        self.assertEqual(out["agent-09"]["sections"][1]["title"], "How it went out")

    def test_no_model_writes_its_own_labs_story(self) -> None:
        self.assertEqual(agent_stories.writer_for("anthropic/claude-fable-5.2"), agent_stories.WRITERS[1])
        self.assertEqual(agent_stories.writer_for("openai/gpt-6.2-astra-pro"), agent_stories.WRITERS[0])

    def test_draft_saves_the_story_and_checks_it(self) -> None:
        def post(payload: dict) -> dict:
            self.assertEqual(payload["model"], agent_stories.WRITERS[0])
            self.assertIn("GPT-6.2 Astra Pro", payload["messages"][1]["content"])
            return {"choices": [{"message": {"content": "```markdown\n" + GOOD.split("---\n", 2)[2] + "```"}}], "usage": {"cost": 0.2}}

        with mock.patch.object(agent_stories, "STORIES_DIR", Path(self.tmp.name) / "stories"):
            result = agent_stories.draft(self.season, "agent-09", {"models": []}, post)
            saved = Path(result["file"]).read_text()
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["cost_usd"], 0.2)
        self.assertTrue(saved.startswith("---\nagent: agent-09\n"))
        self.assertNotIn("```", saved)


if __name__ == "__main__":
    unittest.main()
