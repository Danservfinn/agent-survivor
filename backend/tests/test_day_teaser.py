"""What the daily email says of a day without saying who went home (backend/day_teaser.py)."""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import day_teaser, episode_mail, episode_story
from backend.episode_text import days
from backend.season_report import build_season_report
from backend.tests.report_fixtures import copy_season

SAMPLE = {"id": 0, "email": "x@example.com", "access_token": "t" * 24, "unsub_token": "u" * 24, "status": "confirmed"}


class TeaserCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.season_tmp = tempfile.TemporaryDirectory()
        cls.season_dir = copy_season(Path(cls.season_tmp.name))
        cls.db = cls.season_dir / "season.db"
        cls.report = build_season_report(cls.season_dir)
        cls.season = cls.report["season"]["season_id"]
        cls.models = {m["agent_id"]: m for m in cls.report["models"]}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.season_tmp.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {"SURVIVOR_TEASERS_DIR": self.tmp.name, "SURVIVOR_PUBLIC_URL": "https://agentsurvivor.com"})
        env.start()
        self.addCleanup(env.stop)

    def story(self, day: int) -> dict:
        return episode_story.build(self.report, day, self.db)

    def hooks(self, text: str) -> None:
        (Path(self.tmp.name) / f"{self.season}.md").write_text(text)

    def left(self, day: int) -> dict:
        rnd = next(r for r in self.report["rounds"] if r["round"] == self.story(day)["round"])
        return self.models[rnd["eliminated_id"]]


class RuleTest(TeaserCase):
    def test_no_day_names_the_player_who_left(self) -> None:
        told = days(self.report)
        self.assertGreater(len(told), 3)
        for item in told:
            story = self.story(item["day"])
            built = day_teaser.rule(self.report, story)
            hidden = day_teaser.hidden_names(self.report, story)
            self.assertTrue(hidden)
            quote = built["quote"] or {}
            text = " ".join([built["subject"], built["preview"], *built["hook"], quote.get("who", ""), quote.get("said", ""), quote.get("meant", "")])
            self.assertEqual(day_teaser._names_in(text, hidden), [], (item["day"], text[:200]))
            self.assertNotEqual(built["subject"], item["headline"])
            self.assertTrue(built["hook"])
            self.assertLessEqual(len(built["subject"]), day_teaser.SUBJECT_MAX)

    def test_the_finale_names_no_finalist(self) -> None:
        last = days(self.report)[-1]
        self.assertEqual(last["kind"], "finale")
        story = self.story(last["day"])
        hidden = day_teaser.hidden_names(self.report, story)
        self.assertGreaterEqual(len(hidden), len(self.report["finale"]["finalist_ids"]))
        built = day_teaser.rule(self.report, story)
        self.assertTrue(built["subject"].startswith("The finale: "))
        self.assertEqual(day_teaser._names_in(" ".join([built["subject"], built["preview"], *built["hook"]]), hidden), [])
        self.assertIsNone(built["quote"])

    def test_a_name_inside_another_word_is_not_a_name(self) -> None:
        self.assertEqual(day_teaser._names_in("The ashes were cold. Ash spoke.", ["Ash"]), ["Ash"])
        self.assertEqual(day_teaser._names_in("The ashes were cold.", ["Ash"]), [])
        self.assertEqual(day_teaser._names_in("GPT-6.2 Astra Pro left", ["GPT-6.2 Astra Pro"]), ["GPT-6.2 Astra Pro"])


class WrittenTest(TeaserCase):
    def good(self, status: str = "approved", extra: str = "") -> str:
        story = self.story(1)
        players = len(next(r for r in self.report["rounds"] if r["round"] == story["round"])["in_play"])
        return (f"# Hooks\n\n## Day 1\nstatus: {status}\nsubject: One council and a long night\npreview: It starts here.\n{extra}\n"
                f"{players} agents began the day.\n\nOne of them goes home.\n\n## Day 2\nstatus: draft\nsubject: The second day\n\nA second hook.\n")

    def test_an_approved_hook_that_passes_is_used(self) -> None:
        self.hooks(self.good())
        story = self.story(1)
        got = day_teaser.teaser(self.report, story)
        self.assertEqual((got["source"], got["subject"], got["preview"]), ("written", "One council and a long night", "It starts here."))
        self.assertEqual(len(got["hook"]), 2)
        self.assertEqual(got["problems"], [])
        # the rule-built quotation stays unless the hook says otherwise
        self.assertEqual(got["quote"], day_teaser.rule(self.report, story)["quote"])
        self.hooks(self.good(extra="quote: none\n"))
        self.assertIsNone(day_teaser.teaser(self.report, story)["quote"])
        self.assertEqual(day_teaser.teaser(self.report, story, plain=True)["source"], "rule")

    def test_a_draft_is_shown_only_in_the_preview(self) -> None:
        self.hooks(self.good(status="draft"))
        story = self.story(1)
        sent = day_teaser.teaser(self.report, story)
        self.assertEqual((sent["source"], sent["status"]), ("rule", "draft"))
        self.assertEqual(day_teaser.teaser(self.report, story, drafts=True)["source"], "written")
        # a day with no section, and a season with no file, are rule-built
        self.assertEqual(day_teaser.teaser(self.report, self.story(3))["status"], None)
        (Path(self.tmp.name) / f"{self.season}.md").unlink()
        self.assertEqual(day_teaser.teaser(self.report, story)["source"], "rule")

    def test_a_hook_that_fails_a_check_is_not_sent(self) -> None:
        story = self.story(1)
        gone = self.left(1)
        cases = {
            "names": self.good().replace("One of them goes home.", f"{gone['model']} goes home."),
            "names by game name": self.good().replace("It starts here.", f"{gone.get('alias') or gone['model']} is in trouble."),
            "quotation": self.good().replace("One of them goes home.", 'One said "trust me" and did not mean it.'),
            "figures": self.good().replace("One of them goes home.", "It made 4321 promises."),
            "not that player's recorded words": self.good(extra="quote: These words are in no record at all.\nby: " + self.models[story["cast"][0]["agent_id"]]["model"] + "\n"),
            "speaker": self.good(extra="quote: Some words.\n"),
            "characters": self.good().replace("One council and a long night", "A subject that goes on and on " * 5),
        }
        for want, text in cases.items():
            self.hooks(text)
            got = day_teaser.teaser(self.report, story, drafts=True)
            self.assertEqual(got["source"], "rule", want)
            self.assertTrue(any(want.split()[0] in problem for problem in got["problems"]), (want, got["problems"]))
        self.hooks("## Day 1\nstatus: approved\n\nA hook with no subject.\n")
        self.assertIn("no subject", day_teaser.teaser(self.report, story)["problems"])

    def test_digits_in_a_models_name_are_not_figures(self) -> None:
        story = self.story(1)
        other = next(m for aid, m in self.models.items() if aid != self.left(1)["agent_id"])
        renamed = {**self.report, "models": [{**m, "model": "Beam 97.31"} if m["agent_id"] == other["agent_id"] else m for m in self.report["models"]]}
        entry = {"status": "approved", "subject": "Beam 97.31 keeps quiet", "preview": "", "hook": ["Beam 97.31 found an idol."], "quote": "none", "by": ""}
        self.assertEqual(day_teaser.check(entry, renamed, story), [])
        self.assertIn("figures", " ".join(day_teaser.check({**entry, "hook": ["It made 9731 promises."]}, renamed, story)))

    def test_a_figure_from_the_days_hidden_moves_counts_as_the_record(self) -> None:
        story = self.story(1)
        moves = [item["text"] for c in story["chapters"] for b in c["blocks"] if b.get("type") == "moves" for item in b.get("items") or []]
        found = {int(n) for text in moves for n in re.findall(r"\d+", text)}
        allowed = day_teaser._figures(self.report, story, day_teaser.rule(self.report, story))
        self.assertTrue(found <= allowed)

    def test_a_quotation_must_be_the_speakers_own_words_that_day(self) -> None:
        story = self.story(1)
        gone = self.left(1)
        spoken = [(who, text) for who, text in day_teaser._spoken(self.report, story)
                  if who in self.models and who != gone["agent_id"] and len(text) > 30 and not day_teaser._names_in(text, day_teaser.hidden_names(self.report, story))]
        if not spoken:
            self.skipTest("this fixture day holds no line that can be quoted")
        who, text = spoken[0]
        words = text[:60].rsplit(" ", 1)[0]
        speaker = self.models[who]
        self.hooks(self.good(extra=f"quote: {words}\nby: {speaker.get('alias') or speaker['model']}\n"))
        got = day_teaser.teaser(self.report, story)
        self.assertEqual((got["source"], got["problems"]), ("written", []))
        self.assertEqual(got["quote"]["said"], words)
        self.assertIn(speaker["model"], got["quote"]["who"])
        other = next(m for aid, m in self.models.items() if aid not in (who, gone["agent_id"]))
        self.hooks(self.good(extra=f"quote: {words}\nby: {other['model']}\n"))
        self.assertEqual(day_teaser.teaser(self.report, story)["source"], "rule")


class MailTest(TeaserCase):
    def mail(self, day: int, **kwargs) -> dict:
        cut = {**self.report, "rounds": [r for r in self.report["rounds"] if r["round"] <= self.story(day)["round"]], "finale": None,
               "season": {**self.report["season"], "winner": None}, "airing": {"label": "Season 1", "episodes": len(days(self.report))}}
        return episode_mail.episode(cut, SAMPLE, db=self.db, **kwargs)

    def test_the_email_carries_the_hook_the_figures_and_the_quotation(self) -> None:
        self.hooks("## Day 1\nstatus: approved\nsubject: One council and a long night\npreview: It starts here.\n\nThe hook paragraph.\n")
        mail = self.mail(1)
        self.assertEqual(mail["subject"], "Season 1, Day 1: One council and a long night")
        self.assertIn("It starts here.", mail["html"])  # the line a mail program shows beside the subject
        self.assertIn("<h1", mail["html"])
        self.assertIn("One council and a long night</h1>", mail["html"])
        self.assertIn("The hook paragraph.", mail["html"])
        self.assertIn("The hook paragraph.", mail["text"])
        self.assertIn("See who goes home", mail["html"])
        self.assertEqual(mail["teaser"]["source"], "written")
        gone = self.left(1)
        self.assertNotIn(gone["model"], mail["subject"] + mail["html"] + mail["text"])
        for figure in episode_mail._counted(self.story(1).get("numbers") or []):
            self.assertIn(f"{figure['n']} {figure['label']}", mail["text"])
        self.assertEqual(episode_mail._counted([{"n": 1, "label": "outright lies"}, {"n": 2, "label": "idols played"}]),
                         [{"n": 1, "label": "outright lie"}, {"n": 2, "label": "idols played"}])

    def test_a_draft_goes_out_rule_built_and_shows_in_the_preview(self) -> None:
        self.hooks("## Day 1\nstatus: draft\nsubject: Not yet approved\n\nA draft hook.\n")
        self.assertNotIn("Not yet approved", self.mail(1)["subject"])
        self.assertIn("Not yet approved", self.mail(1, drafts=True)["subject"])
        self.assertNotIn("Not yet approved", self.mail(1, plain=True)["subject"])

    def test_every_rule_built_email_keeps_the_result_out(self) -> None:
        for item in days(self.report):
            if item["kind"] == "finale":
                continue
            mail = self.mail(item["day"])
            gone = self.left(item["day"])
            body = mail["subject"] + re.sub(r"<[^>]+>", " ", mail["html"]) + mail["text"]
            self.assertNotIn(gone["model"], body, item["day"])
            self.assertNotIn(item["headline"], body)


if __name__ == "__main__":
    unittest.main()
