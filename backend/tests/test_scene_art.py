"""Scene illustrations (backend/scene_art.py): picked by rule from the record, painted
once, captioned from the record, never repainted for the same prompt."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import scene_art, season_insights, season_letter
from backend.season_report import build_season_report
from backend.tests.report_fixtures import copy_season

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()


def fake_post(payload: dict) -> dict:
    return {"model": payload["model"], "usage": {"cost": 0.01},
            "choices": [{"message": {"images": [{"image_url": {"url": "data:image/png;base64," + PNG}}]}}]}


class SceneArtTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.season = copy_season(Path(cls.tmp.name))
        cls.report = build_season_report(cls.season)
        cls.facts = season_insights.this_season(cls.season, cls.report)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_scenes_come_from_the_record_and_prompts_ask_for_no_text(self) -> None:
        found = scene_art.scenes(self.report, self.facts)
        self.assertTrue(found)
        for scene in found:
            self.assertIn(scene["id"], scene_art.SCENE_IDS)
            self.assertTrue(scene["caption"])
        self.assertIn("no readable words, letters or numbers", scene_art.STYLE)
        self.assertIn("not any real person or film character", scene_art.STYLE)
        self.assertIn("tropical", scene_art.STYLE)
        self.assertIn("No other logos", scene_art.STYLE)  # only the lab's own logo, on its pin
        self.assertIn("G-man business cut", scene_art.STYLE)
        # standing rule (Danny, 2026-11-30): the lab logos are prominent in every picture
        self.assertIn(scene_art.LOGO_RULE, scene_art.STYLE)
        self.assertIn("as wide as a palm", scene_art.LOGO_RULE)
        for scene in found:
            self.assertTrue(scene["colours"].startswith("Ties: "))
        fin = self.report["finale"]
        if fin and fin.get("tally"):
            jury = next(s for s in found if s["id"] == "jury")
            self.assertIn(self.report["names"][fin["winner_id"]], jury["caption"])

    def test_painting_writes_files_once_and_the_report_shows_them(self) -> None:
        looks = tempfile.TemporaryDirectory()
        self.addCleanup(looks.cleanup)
        with patch.object(scene_art, "_compress", side_effect=lambda p: p), patch.object(scene_art, "AGENT_LOOKS", Path(looks.name)):
            first = scene_art.paint(self.season, self.report, self.facts, post=fake_post)
            again = scene_art.paint(self.season, self.report, self.facts, post=lambda p: self.fail("repainted an unchanged scene"))
        self.assertEqual(first["painted"], first["scenes"])
        self.assertEqual(again["painted"], 0)
        recorded = json.loads((self.season / "share" / scene_art.SCENES_FILE).read_text())
        self.assertTrue(all((self.season / "share" / s["file"]).exists() for s in recorded["scenes"]))
        report = build_season_report(self.season)
        self.assertEqual([s["id"] for s in report["scenes"]], [s["id"] for s in recorded["scenes"]])

    def test_a_letter_places_a_scene_and_the_check_knows_the_names(self) -> None:
        markdown = "---\ntitle: T\n---\nHi.\n\n{{embed: scene idol}}\n\n## S\n\nText.\n"
        self.assertEqual(season_letter.parse(markdown)["intro"][1], {"type": "scene", "scene": "idol"})
        self.assertEqual(season_letter.check(markdown, {"this_season": {}}, self.season, []), [])
        problems = season_letter.check(markdown.replace("idol", "volcano"), {"this_season": {}}, self.season, [])
        self.assertTrue(any("no scene named 'volcano'" in p for p in problems))


class LogoReferenceTest(unittest.TestCase):
    def test_each_lab_logo_goes_to_the_model_once_and_is_named_by_tie_colour(self) -> None:
        report = {"models": [
            {"agent_id": "a", "model": "A", "org": "OpenAI", "model_id": "openai/x"},
            {"agent_id": "b", "model": "B", "org": "OpenAI", "model_id": "openai/y"},
            {"agent_id": "c", "model": "C", "org": "Xiaomi", "model_id": "xiaomi/z"},
        ]}
        with patch.object(scene_art, "logo_png", side_effect=lambda prefix: b"png" if prefix == "openai" else None):
            images, text = scene_art._references(report, ["a", "b", "c"])
        self.assertEqual(images, [b"png"])
        self.assertIn("reference image 1 is the logo for the agent in the emerald green tie", text)
        self.assertIn("plain badge", text)
        self.assertIn("orange rounded square", text)  # Xiaomi has no logo file: described in words
        payload = scene_art._payload("hi", images)
        self.assertEqual(payload["messages"][0]["content"][1]["type"], "image_url")

    def test_the_site_logos_are_readable(self) -> None:
        marks = scene_art._lab_marks()
        self.assertIn("openai", marks)
        self.assertTrue(marks["openai"]["markup"].startswith("<path"))


class RoundScenesTest(unittest.TestCase):
    """Danny, 2026-11-30: every round of the season has a picture."""

    def test_every_round_with_a_challenge_or_exit_has_one_scene(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        season = copy_season(Path(tmp.name))
        report = build_season_report(season)
        facts = season_insights.this_season(season, report)
        found = scene_art.season_scenes(report, facts)
        rounds = [r["round"] for r in report["rounds"] if r.get("eliminated_id") or r.get("challenge")]
        self.assertEqual([s["round"] for s in found if s.get("round")], rounds)
        for s in found:
            self.assertTrue(s["caption"] and s["prompt"])


class ConsistentLookTest(unittest.TestCase):
    """Danny, 2026-11-30: the same model looks the same in every picture of every season."""

    def test_look_follows_the_model_not_the_seat(self) -> None:
        a = {"models": [{"agent_id": "agent-01", "model_id": "openai/gpt-x", "org": "OpenAI"}]}
        b = {"models": [{"agent_id": "agent-09", "model_id": "openai/gpt-x", "org": "OpenAI"},
                        {"agent_id": "agent-01", "model_id": "other/model", "org": "Meta"}]}
        self.assertEqual(scene_art._agent(a, "agent-01"), scene_art._agent(b, "agent-09"))
        self.assertEqual(scene_art.portrait_path(a, "agent-01"), scene_art.portrait_path(b, "agent-09"))


class CaptionFactsTest(unittest.TestCase):
    """Captions are the only place a picture states a fact (Season 1 dry run, 2026-12-01: three were wrong)."""

    REPORT = {"names": {"a": "Model A", "b": "Model B", "c": "Model C", "j": "Model J"},
              "aliases": {"a": "Ash", "b": "Birch", "c": "Cedar", "j": "Juniper"},
              "models": [{"agent_id": x, "model": f"Model {x.upper()}", "alias": al}
                         for x, al in (("a", "Ash"), ("b", "Birch"), ("c", "Cedar"), ("j", "Juniper"))]}

    def test_after_an_idol_the_caption_gives_the_count_that_stood(self) -> None:
        rnd = {"eliminated_id": "b", "decided_by": "vote", "tally_text": "3-2-1",
               "final_tally": {"b": 2, "c": 1}, "idol_negated_votes": {"a": 3}}
        line = scene_art._vote_line(self.REPORT, rnd)
        self.assertIn("was voted out 2-1", line)
        self.assertIn("hidden idol cancelled 3 votes", line)
        self.assertNotIn("3-2-1", line)
        one = scene_art._vote_line(self.REPORT, {**rnd, "final_tally": {"b": 1}, "idol_negated_votes": {"a": 4}})
        self.assertIn("was voted out on 1 vote,", one)

    def test_without_an_idol_the_first_reading_stands(self) -> None:
        line = scene_art._vote_line(self.REPORT, {"eliminated_id": "b", "decided_by": "vote", "tally_text": "3-2", "final_tally": {"b": 3, "c": 2}})
        self.assertTrue(line.endswith("was voted out, 3-2."))

    def test_a_draw_is_called_a_draw(self) -> None:
        self.assertTrue(scene_art._by_draw({"decided_by": "a draw of lots"}))
        self.assertTrue(scene_art._by_draw({"decided_by": "no unique number, a draw of lots"}))
        self.assertFalse(scene_art._by_draw({"decided_by": "the most points"}))
        self.assertFalse(scene_art._by_draw({}))

    def test_a_split_jury_with_a_runoff_is_not_called_a_choice(self) -> None:
        fin = {"winner_id": "a", "tally": {"a": 2, "b": 2, "c": 1}, "runoff": {"tied_ids": ["a", "b"], "ballots": {"j": "a"}}}
        caption = scene_art._jury_caption(self.REPORT, fin, "a", "2-2-1")
        self.assertIn("the jury split 2-2-1", caption)
        self.assertIn("voted again", caption)
        self.assertNotIn("chose", caption)
        plain = scene_art._jury_caption(self.REPORT, {"winner_id": "a", "tally": {"a": 3, "b": 2}}, "a", "3-2")
        self.assertIn("the jury chose", plain)

    def test_the_finale_headline_names_the_runoff(self) -> None:
        from backend import episode_text

        base = {"season": {"winner_id": "a", "winner": "Model A"}, "finale": {"winner_id": "a", "tally": {"a": 2, "b": 2, "c": 1}}}
        self.assertEqual(episode_text.finale_headline(base), "Model A wins the season on a 2-2-1 jury vote")
        base["finale"]["runoff"] = {"ballots": {"j": "a"}}
        self.assertEqual(episode_text.finale_headline(base), "Model A wins the season in a jury runoff after a 2-2-1 split")


class NoLogoTest(unittest.TestCase):
    def test_a_lab_with_no_logo_on_file_gets_a_plain_badge_and_no_invented_logo(self) -> None:
        report = {"models": [{"agent_id": "a", "model": "Beam 1.0", "model_id": "nologolab/beam-1.0", "alias": "Cedar"}]}
        images, text = scene_art._references(report, ["a"])
        self.assertEqual(images, [])
        self.assertIn("has no logo", text)
        self.assertIn("Do not invent a logo", text)


class CouncilHeadCountTest(unittest.TestCase):
    def test_a_council_picture_states_how_many_agents_are_there(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            season = copy_season(Path(tmp))
            report = build_season_report(season)
            facts = season_insights.this_season(season, report)
        councils = [s for s in (scene_art.round_scene(report, facts, r) for r in report["rounds"] if r.get("votes"))
                    if s and "agents on log benches" in s["prompt"]]
        self.assertTrue(councils)
        for scene in councils:
            self.assertRegex(scene["prompt"], r"Exactly \d+ agents are at this council and no one else")


class TeaserPictureTest(unittest.TestCase):
    """One teaser picture per day for its X post: only what the tease tells, never who goes home."""

    @classmethod
    def setUpClass(cls) -> None:
        from backend import day_teaser, episode_story

        cls.tmp = tempfile.TemporaryDirectory()
        cls.season = copy_season(Path(cls.tmp.name))
        cls.report = build_season_report(cls.season)
        cls.facts = season_insights.this_season(cls.season, cls.report)
        cls.story = episode_story.build(cls.report, 1, cls.season / "season.db")
        cls.hidden = day_teaser.hidden_names(cls.report, cls.story)
        rnd = next(r for r in cls.report["rounds"] if r.get("eliminated_id"))
        cls.left = cls.report["names"][rnd["eliminated_id"]]
        cls.others = [m["model"] for m in cls.report["models"] if m["agent_id"] != rnd["eliminated_id"]]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_a_talk_shows_only_the_named_players_with_no_words(self) -> None:
        a, b = self.others[:2]
        scene = scene_art.tease_scene(self.report, 1, f"talk | {a}, {b} | necklace {a} | crowd 2", hidden=self.hidden)
        self.assertEqual(scene["id"], "tease-d01")
        self.assertEqual(scene["moment"], "tease")
        self.assertTrue(scene["caption"].startswith("Illustration by an image model: "))
        self.assertIn(a, scene["caption"])
        self.assertIn("immunity necklace", scene["prompt"])
        self.assertIn("exactly 2 more agents seen only from behind", scene["prompt"])
        self.assertNotIn(self.left, scene["caption"])
        self.assertEqual(len(scene["logo_agents"]), 2)

    def test_the_player_who_goes_home_that_day_is_refused(self) -> None:
        for spec in (f"talk | {self.left}, {self.others[0]}", f"idol-find | {self.left}", f"word | {self.others[0]}, {self.left}"):
            with self.assertRaises(scene_art.TeaseError):
                scene_art.tease_scene(self.report, 1, spec, hidden=self.hidden)

    def test_bad_lines_are_refused(self) -> None:
        for spec in ("dance | X", f"talk | Nobody At All", f"word | {self.others[0]}", f"talk | {self.others[0]} | necklace {self.others[1]}",
                     f"talk | {self.others[0]} | crowd 9", f"finale | {self.others[0]}, {self.others[1]}", "talk"):
            with self.assertRaises(scene_art.TeaseError, msg=spec):
                scene_art.tease_scene(self.report, 1, spec, hidden=self.hidden)

    def test_the_finale_shows_the_finalists_side_by_side_and_no_vote(self) -> None:
        fin = [self.report["names"][a] for a in self.report["finale"]["finalist_ids"]]
        jury = [m["model"] for m in self.report["models"] if m["model"] not in fin][:5]
        scene = scene_art.tease_scene(self.report, 9, f"finale | {', '.join(fin)} | jury {', '.join(jury)}", hidden=fin)
        self.assertIn("none set apart", scene["prompt"])
        self.assertIn("the vote has not begun", scene["prompt"])
        self.assertNotIn("winner", scene["prompt"].lower())

    def test_picture_lines_and_painting_a_teaser_set_keeps_the_rest(self) -> None:
        lines = Path(self.tmp.name) / "s.pictures"
        lines.write_text(f"# a note\nDay 1: idol-find | {self.others[0]}\nDay 2: talk | {self.others[0]}, {self.others[1]}\n")
        self.assertEqual(sorted(scene_art.picture_lines(lines)), [1, 2])
        out = Path(self.tmp.name) / "art"
        wanted = [scene_art.tease_scene(self.report, 1, f"idol-find | {self.others[0]}", hidden=self.hidden)]
        with patch.object(scene_art, "ensure_portrait", return_value=None), patch.object(scene_art, "logo_png", return_value=None):
            first = scene_art.paint(out, self.report, self.facts, post=fake_post, wanted=wanted)
            again = scene_art.paint(out, self.report, self.facts, post=fake_post, wanted=wanted)
        self.assertEqual((first["painted"], again["painted"]), (1, 0))
        self.assertTrue((out / "share" / "scene-tease-d01.png").exists() or list((out / "share").glob("scene-tease-d01.*")))
