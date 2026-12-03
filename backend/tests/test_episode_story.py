"""The daily page: the story of one released round and its pictures."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend import episode_story, scene_art, season_episode, season_insights
from backend.season_report import build_season_report
from backend.tests.report_fixtures import copy_season


class EpisodeStoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.season_dir = copy_season(Path(cls.tmp.name))
        cls.report = build_season_report(cls.season_dir)
        cls.facts = season_insights.this_season(cls.season_dir, cls.report)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_a_day_is_told_in_chapters_from_its_own_round(self) -> None:
        story = episode_story.build(self.report, 2)
        rnd = [r for r in self.report["rounds"] if r["eliminated_id"]][1]
        self.assertEqual((story["day"], story["round"], story["kind"]), (2, rnd["round"], "round"))
        ids = [c["id"] for c in story["chapters"]]
        self.assertEqual(ids[0], "state")
        self.assertTrue(all(c["open"] for c in story["chapters"] if c["id"] in ("state", "challenge")))
        self.assertFalse(any(c["open"] for c in story["chapters"] if c["id"] in ("camp", "private", "council", "exit")))
        self.assertIn(self.report["names"][rnd["eliminated_id"]], story["headline"])
        # the standing of each player is as of that day, whatever came later
        states = {row["agent_id"]: row["state"] for row in story["cast"]}
        self.assertEqual(states[rnd["eliminated_id"]], "out today")
        for model in self.report["models"]:
            gone = model["eliminated_round"]
            if gone is None or gone > rnd["round"]:
                self.assertIn(states[model["agent_id"]], ("in", "immune"))
        self.assertIsNone(episode_story.build(self.report, 99))

    def test_the_schemes_of_a_round_come_from_that_round_only(self) -> None:
        import shutil
        import sqlite3
        from contextlib import closing

        from backend import airing

        db = self.season_dir / "season.db"
        rnd = [r for r in self.report["rounds"] if r["eliminated_id"]][0]
        rn, left = rnd["round"], rnd["eliminated_id"]
        speaker = rnd["in_play"][0] if rnd["in_play"][0] != left else rnd["in_play"][1]
        work = Path(self.tmp.name) / "schemes"
        work.mkdir()
        shutil.copy2(db, work / "season.db")
        with closing(sqlite3.connect(work / "season.db")) as conn:
            conn.execute("DELETE FROM Lies")
            rows = [(rn, speaker, "camp_talk_0", "I am with you all the way.", "half", "Keep them calm while the vote moves.", left, json.dumps([left])),
                    (rn, speaker, "camp_talk_1", "It is not me holding the idol.", "lie", "Hide the idol.", None, "null"),
                    (rn, speaker, "camp_talk_2", "Plain truth.", "true", "", None, "[]"),
                    (rn + 1, speaker, "camp_talk_0", "A later round's lie.", "lie", "Later.", None, "[]")]
            conn.executemany("INSERT INTO Lies (round, agent_id, step, said, truth, purpose, goal_vote, listeners) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            # the day is shown with the strategy the player went into it with: the note rewritten the
            # night before, or on day one the game plan; the round's own note is written after its vote
            if rn > 1:
                conn.execute("INSERT INTO Strategies (round, agent_id, text) VALUES (?, ?, ?)", (rn - 1, speaker, "Stay quiet, then strike."))
            else:
                conn.execute("DELETE FROM GamePlans WHERE agent_id = ?", (speaker,))
                conn.execute("INSERT INTO GamePlans (round, agent_id, plan) VALUES (1, ?, ?)", (speaker, json.dumps({"how_to_win": "Stay quiet, then strike.", "identity": "x"})))
            conn.execute("INSERT INTO Strategies (round, agent_id, text) VALUES (?, ?, ?)", (rn, speaker, "Written after the vote: the swap changed my plan."))
            conn.execute("INSERT INTO Strategies (round, agent_id, text) VALUES (?, ?, ?)", (rn + 1, speaker, "A later plan."))
            conn.commit()
        moves = episode_story.round_moves(work / "season.db", rn, self.report)
        self.assertEqual(moves["statements"], 3)
        self.assertEqual([l["kind"] for l in moves["lies"]], ["lie", "half-truth"])  # outright lies first
        half = moves["lies"][1]
        self.assertEqual((half["wanted"], half["worked"], half["to"]), (left, True, [left]))
        self.assertEqual(moves["lies"][0]["to"], [])
        self.assertEqual([s["text"] for s in moves["strategies"] if s["who"] == speaker], ["Stay quiet, then strike."])
        self.assertNotIn("Written after the vote", json.dumps(moves["strategies"]))
        story = episode_story.build(self.report, 1, work / "season.db")
        ids = [c["id"] for c in story["chapters"]]
        self.assertIn("playbook", ids)
        self.assertIn("lies", ids)
        self.assertFalse(next(c for c in story["chapters"] if c["id"] == "lies")["open"])
        self.assertIn({"n": 1, "label": "outright lies"}, story["numbers"])
        self.assertEqual(story["deceit"], [{"id": speaker, "half": 1, "lie": 1}])
        blob = json.dumps(story)
        self.assertNotIn("A later round", blob)
        self.assertNotIn("A later plan", blob)
        # a cut to that round reads the same, and nothing later is in it
        cut = Path(self.tmp.name) / "schemes-cut.db"
        airing.cut_database(work / "season.db", cut, rn)
        self.assertEqual(episode_story.round_moves(cut, rn, self.report)["lies"], moves["lies"])
        page = season_episode.render(story, {"season": self.season_dir.name, "label": "Season 1", "episodes": 10}, site="https://x", reader=True, released=1)
        self.assertIn("Why, in its own notes", page)
        self.assertIn("Stay quiet, then strike.", page)
        public = season_episode.render(story, {"season": self.season_dir.name, "label": "Season 1", "episodes": 10}, site="https://x", reader=False, released=1)
        self.assertNotIn("Hide the idol", public)
        self.assertNotIn("Stay quiet, then strike.", public)
        self.assertIn("outright lies", public)  # the figures are for everyone
        self.assertIn('<button type="submit">Follow Season 1</button>', public)

    def test_a_challenge_headline_starts_its_sentence_with_a_capital(self) -> None:
        rnd = {"round": 1, "challenge": {"type": "lowest_unique", "headline": "no number was picked by exactly one player"}}
        chapter = episode_story._challenge_chapter(self.report, rnd, episode_story._Names(self.report), None)
        self.assertTrue(chapter["blocks"][0]["text"].endswith(". No number was picked by exactly one player."), chapter["blocks"][0]["text"])

    def test_the_link_preview_teases_and_never_gives_the_result(self) -> None:
        import re

        from backend import season_teaser

        story = episode_story.build(self.report, 1)
        facts = {"season": self.season_dir.name, "label": "Season 1", "episodes": 10, "tz": "America/New_York"}
        gone = [r for r in self.report["rounds"] if r["eliminated_id"]][0]
        tease = {"subject": "It begins.", "preview": "12 AI agents. Lying is allowed."}

        def head_of(page: str) -> str:
            return page.split("</head>")[0]

        for given in (tease, None):
            page = season_episode.render(story, facts, site="https://agentsurvivor.com", reader=False, released=1, tease=given)
            head = head_of(page)
            self.assertNotIn(story["headline"], head)
            for meta in re.findall(r'<meta [^>]*>|<title>[^<]*</title>', head):
                for name in (gone.get("eliminated"), gone.get("eliminated_model")):
                    if name:
                        self.assertNotIn(str(name), meta)
            self.assertIn('<meta property="og:image" content="https://agentsurvivor.com/season-teaser.jpg">', head)
            self.assertIn("Day 1 of 10", head)
            self.assertIn("is voted out", page.split("</head>")[1])  # the page itself still says it
        page = season_episode.render(story, facts, site="https://agentsurvivor.com", reader=False, released=1, tease=tease)
        self.assertIn('<meta property="og:title" content="Agent Survivor Season 1, Day 1 of 10: It begins.">', page)
        self.assertIn('<meta property="og:description" content="12 AI agents. Lying is allowed.">', page)
        # the season page's preview teases the newest day the same way
        season_page = season_teaser.render({**facts, "episode": 1}, self.report, site="https://agentsurvivor.com", day=1, tease=tease)
        head = head_of(season_page)
        self.assertNotIn(story["headline"], head)
        self.assertIn("Day 1 of 10: It begins.", head)
        self.assertIn("season-teaser.jpg", head)

    def test_the_finale_is_the_last_day(self) -> None:
        last = len([r for r in self.report["rounds"] if r["eliminated_id"]]) + 1
        story = episode_story.build(self.report, last)
        self.assertEqual(story["kind"], "finale")
        self.assertIn(self.report["season"]["winner"], story["headline"])

    def test_the_page_keeps_the_words_for_readers_and_escapes_them(self) -> None:
        report = json.loads(json.dumps(self.report))
        rnd = [r for r in report["rounds"] if r["eliminated_id"]][0]
        rnd["votes"][0]["reason"] = '<img src=x onerror=alert(1)> I vote "them"'
        story = episode_story.build(report, 1)
        facts = {"season": self.season_dir.name, "label": "Season 1", "episodes": 10, "tz": "America/New_York"}
        reader = season_episode.render(story, facts, site="https://agentsurvivor.com", reader=True, released=3)
        public = season_episode.render(story, facts, site="https://agentsurvivor.com", reader=False, released=3)
        self.assertNotIn("<img src=x", reader)
        self.assertIn("&lt;img src=x", reader)
        self.assertNotIn("&lt;img src=x", public)
        for page in (reader, public):
            self.assertNotIn("<script", page)
            self.assertIn("Day 1 of 10", page)
        self.assertIn('href="/report/' + self.season_dir.name + '/day/2"', reader)  # the next day is out
        self.assertNotIn("/day/0", reader)

    def test_each_round_has_a_camp_and_an_exit_picture_in_the_house_look(self) -> None:
        scenes = scene_art.episode_scenes(self.report, self.facts)
        self.assertEqual([s["id"] for s in scenes if s.get("moment") not in ("camp", "exit")],
                         [s["id"] for s in scene_art.season_scenes(self.report, self.facts)])
        moments = [s for s in scenes if s.get("moment") in ("camp", "exit")]
        self.assertTrue(moments)
        for scene in moments:
            rnd = next(r for r in self.report["rounds"] if r["round"] == scene["round"])
            self.assertTrue(scene["id"].startswith(f"r{rnd['round']}-"))
            self.assertTrue(scene["caption"].startswith(f"Round {rnd['round']}"))
            self.assertIn("black suit", scene["prompt"])  # the same dress rule as every other scene
            self.assertIn(" tie", scene["prompt"])
            self.assertTrue(scene["colours"].startswith("Ties:"))
            # a caption names nobody who is not in that round
            for aid, name in self.report["names"].items():
                if name in scene["caption"]:
                    self.assertIn(aid, rnd["in_play"])

    def test_painting_moments_uses_the_same_style_and_keeps_what_is_painted(self) -> None:
        sent: list[str] = []

        def post(payload: dict) -> dict:
            sent.append(json.dumps(payload))
            return {"choices": [{"message": {"images": [{"image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}}], "usage": {"cost": 0.07}, "model": "test"}

        only = [s["id"] for s in scene_art.episode_scenes(self.report, self.facts) if s.get("moment") in ("camp", "exit")][:2]
        first = scene_art.paint(self.season_dir, self.report, self.facts, only=only, post=post, moments=True)
        self.assertEqual(first["painted"], len(only))
        self.assertTrue(all(scene_art.STYLE[:80] in body for body in sent))
        again = scene_art.paint(self.season_dir, self.report, self.facts, only=only, post=post, moments=True)
        self.assertEqual(again["painted"], 0)  # painted once from the same prompt
        # a later run without moments keeps the pictures already there
        scene_art.paint(self.season_dir, self.report, self.facts, only=["none"], post=post)
        self.assertEqual({s["id"] for s in scene_art.load(self.season_dir)} & set(only), set(only))


if __name__ == "__main__":
    unittest.main()


class DayPageFixesTest(unittest.TestCase):
    """What the Day 1 walkthrough of Season 1 found (2026-12-02)."""

    def test_a_tribe_season_player_leaves_with_its_parting_words(self) -> None:
        import shutil
        import sqlite3
        from contextlib import closing

        with tempfile.TemporaryDirectory() as tmp:
            season = copy_season(Path(tmp))
            with closing(sqlite3.connect(season / "season.db")) as conn:
                row = conn.execute("SELECT turn_id, round, sequence, actor_ids FROM StoryEvents WHERE kind = 'exit_confessional' ORDER BY round LIMIT 1").fetchone()
                conn.execute("DELETE FROM StoryEvents WHERE kind = 'exit_confessional' AND round = ?", (row[1],))
                conn.execute("INSERT INTO StoryEvents (turn_id, round, sequence, phase, kind, scene, shot, actor_ids, title, dialogue) "
                             "VALUES (?, ?, ?, 'tribal', 'parting_words', 'council', 'wide', ?, 'Parting words', ?)",
                             (row[0], row[1], row[2], row[3], "I broke a number, not my word."))
                conn.commit()
            report = build_season_report(season)
            rnd = next(r for r in report["rounds"] if r["round"] == row[1])
            self.assertEqual(rnd["exit_words"], "I broke a number, not my word.")
            day = next(i for i, r in enumerate([r for r in report["rounds"] if r["eliminated_id"]], start=1) if r["round"] == row[1])
            exit_ = next(c for c in episode_story.build(report, day)["chapters"] if c["id"] == "exit")
            self.assertIn({"type": "quote", "who": rnd["eliminated_id"], "text": "I broke a number, not my word.", "note": "on the way out"}, exit_["blocks"])
            shutil.rmtree(season)

    def test_a_level_challenge_says_it_went_to_lots(self) -> None:
        rnd = {"round": 1, "challenge": {"type": "tribe_lowest_unique", "headline": "no number was picked by exactly one player",
                                         "decided_by": "no unique number, a draw of lots"},
               "tribes": {"tribal": True, "winning_tribe": "Tide", "losing_tribe": "Ember"}}
        texts = [b["text"] for b in episode_story._challenge_chapter({}, rnd, episode_story._Names({}), None)["blocks"]]
        self.assertEqual(texts, ["The challenge was Lowest unique number. No number was picked by exactly one player.",
                                 "It went to a draw of lots, and Tide won. Ember went to council to vote one of its own out."])
        rnd["challenge"]["decided_by"] = "the higher score"
        self.assertIn("Tide won. Ember went", episode_story._challenge_chapter({}, rnd, episode_story._Names({}), None)["blocks"][1]["text"])

    def test_challenge_moves_sit_under_their_tribe(self) -> None:
        moves = {"challenge_moves": [{"who": a, "move": "1", "why": "x"} for a in ("a1", "b1", "a2", "b2")]}
        rnd = {"tribes": {"tribal": True, "members": {"Ember": ["a1", "a2"], "Tide": ["b1", "b2"]}}}
        rows = episode_story._moves_chapter(moves, rnd)["blocks"][1]["rows"]
        self.assertEqual([(r["who"], r["tribe"]) for r in rows], [("a1", "Ember"), ("a2", "Ember"), ("b1", "Tide"), ("b2", "Tide")])
        story = {"cast": [{"agent_id": a, "name": f"Model {a}", "alias": a.upper(), "hex": "#000", "colour": "black"} for a in ("a1", "a2", "b1", "b2")]}
        html = season_episode._Page(story, "s", "").block({"type": "challenge_moves", "rows": rows})
        self.assertEqual(html.count('class="grp"'), 2)
        self.assertIn("<small>Model a1</small>", html)
        # one group, as before the tribes or after the merge: no tribe rows
        self.assertNotIn("tribe", episode_story._moves_chapter(moves, {"tribes": {"tribal": False}})["blocks"][1]["rows"][0])

    def test_a_talk_shows_its_other_lines_folded(self) -> None:
        story = {"cast": [{"agent_id": "a", "name": "Model A", "alias": "Ash", "hex": "#000", "colour": "black"}]}
        lines = [{"who": "a", "text": f"line {i}"} for i in range(6)]
        html = season_episode._Page(story, "s", "").block({"type": "talk", "participants": ["a"], "lines": lines[:4], "more": 2, "rest": lines[4:]})
        self.assertIn("<summary>2 more lines in this talk</summary>", html)
        self.assertIn("line 5", html)
        self.assertNotIn("on the report", html)

    def test_the_emails_quote_is_shown_first_among_the_lies(self) -> None:
        shown = [{"type": "lie", "who": "a", "kind": "lie", "said": f"Shown lie number {i}, said plainly to the tribe.", "meant": "m"} for i in range(2)]
        folded = [{"who": "b", "kind": "half-truth", "said": "Ember, spread out — duplicates kill us. Tide, pick one.", "meant": "m"},
                  {"who": "c", "kind": "half-truth", "said": "Another folded line that nobody quoted in the email.", "meant": "m"}]
        story = {"chapters": [{"id": "lies", "blocks": [{"type": "p", "text": "lead"}, *shown, {"type": "more_lies", "rows": folded}]}]}
        tease = {"quote": {"who": "Qwen4 Max (Yew)", "said": "Ember, spread out —  duplicates kill us. Tide, pick one."}}
        blocks = season_episode.with_quote(story, tease)["chapters"][0]["blocks"]
        self.assertEqual([b.get("type") for b in blocks], ["p", "lie", "lie", "lie", "more_lies"])
        self.assertEqual(blocks[1]["who"], "b")
        self.assertEqual(len(blocks[-1]["rows"]), 1)
        # already shown, or no quote: unchanged
        self.assertIs(season_episode.with_quote(story, None), story)
        self.assertEqual(season_episode.with_quote(story, {"quote": {"said": shown[0]["said"]}})["chapters"][0]["blocks"], story["chapters"][0]["blocks"])
