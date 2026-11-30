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
        self.assertIn("No logos", scene_art.STYLE)
        self.assertIn("crew cut (not slicked back)", scene_art.STYLE)  # slicked hair pulled the model toward a real actor
        for scene in found:
            self.assertTrue(scene["colours"].startswith("Ties: "))
        fin = self.report["finale"]
        if fin and fin.get("tally"):
            jury = next(s for s in found if s["id"] == "jury")
            self.assertIn(self.report["names"][fin["winner_id"]], jury["caption"])

    def test_painting_writes_files_once_and_the_report_shows_them(self) -> None:
        with patch.object(scene_art, "_compress", side_effect=lambda p: p):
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
