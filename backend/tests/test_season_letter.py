"""The season letter leads a report only when every number and quotation in it
is backed by the season data (backend/season_letter.py, season_insights.py)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import season_insights, season_letter
from backend.season_report import build_season_report, render_report_html
from backend.tests.report_fixtures import copy_season

LETTER = """---
title: A Test Letter
issue: 3
---
Opening line with **bold** and a [link](https://example.com/x).

## Stats

**Lead.** A paragraph.

- one
- two [here](#record)

Closing.
"""


class ParseTest(unittest.TestCase):
    def test_front_matter_sections_lists_bold_and_links(self) -> None:
        letter = season_letter.parse(LETTER)
        self.assertEqual((letter["title"], letter["issue"]), ("A Test Letter", 3))
        self.assertEqual(letter["intro"][0]["spans"][1], {"text": "bold", "bold": True})
        self.assertEqual(letter["intro"][0]["spans"][3], {"text": "link", "href": "https://example.com/x"})
        section = letter["sections"][0]
        self.assertEqual(section["title"], "Stats")
        self.assertEqual([b["type"] for b in section["blocks"]], ["p", "ul", "p"])
        self.assertEqual(section["blocks"][1]["items"][1][1], {"text": "here", "href": "#record"})

    def test_a_link_that_is_not_https_stays_plain_text(self) -> None:
        spans = season_letter.parse("See [this](javascript:alert(1)) now.")["intro"][0]["spans"]
        self.assertFalse(any("href" in span for span in spans))


class CheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        conn = sqlite3.connect(self.dir / "season.db")
        conn.execute("CREATE TABLE StoryEvents (dialogue TEXT, subtitle TEXT, payload TEXT)")
        conn.execute("INSERT INTO StoryEvents VALUES (?, ?, ?)", ("I kept my word eight rounds straight.", "", json.dumps({"note": "He beats me at three."})))
        conn.execute("CREATE TABLE JuryVotes (rationale TEXT)")
        conn.execute("INSERT INTO JuryVotes VALUES (?)", ("Larch’s record outweighs it.",))
        conn.commit()
        conn.close()
        self.facts = {"rate": {"broken": 25, "settled": 227, "pct": 11}, "r": -0.85, "mean": 4.4, "big": 1032, "careers": {"GPT-6 Luna": {"wins": 2}}}

    def check(self, text: str) -> list[str]:
        return season_letter.check(text, self.facts, self.dir, ["DeepSeek V4.1 Flash"])

    def test_figures_the_data_produced_pass_in_the_forms_a_letter_writes_them(self) -> None:
        self.assertEqual(self.check("Winners broke 11% (25 of 227). It tracks at -0.85, a mean of 4.4, from 1,032 feelings."), [])

    def test_a_number_the_data_did_not_produce_is_refused(self) -> None:
        problems = self.check("Winners broke 13% of their promises.")
        self.assertEqual(len(problems), 1)
        self.assertIn("13", problems[0])

    def test_digits_in_model_names_are_not_figures(self) -> None:
        self.assertEqual(self.check("DeepSeek V4.1 Flash and GPT-6 Luna have 2 wins."), [])

    def test_a_quotation_must_be_in_the_record_word_for_word(self) -> None:
        self.assertEqual(self.check('It wrote: "He beats me at three." And: "I kept my word eight rounds straight."'), [])
        self.assertEqual(self.check('A juror wrote: "Larch\'s record outweighs it."'), [])  # a typographic apostrophe in the record
        problems = self.check('It wrote: "He always beats me at three."')
        self.assertEqual(len(problems), 1)
        self.assertIn("quotation", problems[0])

    def test_a_count_written_as_a_word_is_checked(self) -> None:
        problems = self.check("Nineteen players were voted out.")
        self.assertEqual(len(problems), 1)
        self.assertIn("nineteen (19)", problems[0])

    def test_single_words_and_fill_in_cues_are_not_quotations(self) -> None:
        self.assertEqual(self.check('The clue was "scale". The cue was "fire ___": most said truck.'), [])

    def test_numbers_inside_a_link_address_are_ignored(self) -> None:
        self.assertEqual(self.check("See the [record](https://example.com/report/20261129-171338)."), [])


class ReportTest(unittest.TestCase):
    """A played season (scripted, no model calls) with a letter beside it."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.season = copy_season(self.root)
        self.letters = self.root / "letters"
        self.letters.mkdir()
        patcher = patch.object(season_letter, "LETTERS_DIR", self.letters)
        patcher.start()
        self.addCleanup(patcher.stop)
        base = build_season_report(self.season)
        (self.season / "scorecard.json").write_text(json.dumps({"finished": True, "roster": "cheap_recent_openrouter"}))
        self.eliminated = sum(1 for m in base["models"] if m.get("eliminated_round"))
        self.printed = patch("builtins.print")
        self.printed.start()
        self.addCleanup(self.printed.stop)

    def write(self, body: str) -> None:
        (self.letters / f"{self.season.name}.md").write_text(f"---\ntitle: Test\nissue: 1\n---\n{body}\n")

    def test_no_letter_file_means_the_old_report(self) -> None:
        report = build_season_report(self.season)
        self.assertIsNone(report["letter"])
        self.assertNotIn('"letter":{', render_report_html(report).replace(" ", ""))

    def test_a_letter_that_passes_leads_the_report(self) -> None:
        facts = season_insights.collect(self.season.parent, self.season, build_season_report(self.season))
        n = facts["basis"]["player_seasons"]
        self.write(f"All {n} players, one season.\n\n## Stats\n\n- **{facts['boot_calls']['voted_out']}** players were voted out.")
        report = build_season_report(self.season)
        self.assertEqual(report["letter"]["title"], "Test")
        self.assertEqual(report["letter"]["basis"]["seasons"], 1)
        html = render_report_html(report)
        self.assertRegex(html, r'"letter":\s*\{"title":\s*"Test"')
        self.assertIn("function letterSection(", html)

    def test_a_letter_with_a_number_the_data_does_not_back_is_left_out(self) -> None:
        self.write("In this season 98765 votes were cast.")
        self.assertIsNone(build_season_report(self.season)["letter"])

    def test_the_pooled_figures_agree_with_the_database(self) -> None:
        report = build_season_report(self.season)
        facts = season_insights.collect(self.season.parent, self.season, report)
        self.assertEqual(facts["basis"]["seasons"], 1)
        self.assertEqual(facts["basis"]["player_seasons"], len(report["models"]))
        kept = sum(m["promises_kept"] for m in report["models"])
        broken = sum(m["promises_broken"] for m in report["models"])
        groups = facts["promises"]
        self.assertEqual(sum(groups[k]["settled"] for k in ("winners", "losing_finalists", "jurors", "pre_merge")), kept + broken)
        conn = sqlite3.connect(self.season / "season.db")
        councils = conn.execute("SELECT COUNT(DISTINCT elimination_round) FROM Agents WHERE elimination_round IS NOT NULL").fetchone()[0]
        conn.close()
        self.assertLessEqual(facts["unanimous"]["of"], councils)
        self.assertEqual(set(facts["careers"]), {m["model"] for m in report["models"]})
        for career in facts["careers"].values():
            self.assertEqual(career["seasons"], 1)
            self.assertEqual(len(career["places"]), 1)

    def test_a_letter_places_parts_of_the_report_and_the_check_ignores_the_markers(self) -> None:
        markdown = "---\ntitle: T\n---\nHi.\n\n## Section\n\nText.\n\n{{embed: players Model 8B, Other 4.2}}\n\n{{embed: moments}}\n"
        blocks = season_letter.parse(markdown)["sections"][0]["blocks"]
        self.assertEqual(blocks[1:], [
            {"type": "embed", "name": "players", "models": ["Model 8B", "Other 4.2"]},
            {"type": "embed", "name": "moments", "models": []},
        ])
        facts = {"this_season": {}}
        # digits in a model name inside a marker are not figures the letter states
        self.assertEqual(season_letter.check(markdown, facts, self.season, ["Model 8B", "Other 4.2"]), [])
        problems = season_letter.check(markdown.replace("moments", "momentz").replace("Other 4.2", "Ghost"), facts, self.season, ["Model 8B", "Other 4.2"])
        self.assertTrue(any("momentz" in p for p in problems))
        self.assertTrue(any("Ghost" in p for p in problems))

    def test_the_buried_findings_are_computed(self) -> None:
        report = build_season_report(self.season)
        facts = season_insights.this_season(self.season, report)
        winner = next(m for m in report["models"] if m["is_winner"])
        if "cost_per_round" in facts:
            self.assertEqual(facts["cost_per_round"]["winner_usd"], round(winner["est_cost_per_round_usd"], 3))
            self.assertEqual(facts["cost_per_round"]["models"], sum(1 for m in report["models"] if m.get("est_cost_per_round_usd")))
        best = max((m for m in report["models"] if m.get("challenge_standing") is not None), key=lambda m: m["challenge_standing"])
        self.assertEqual(facts["challenge_best"]["model"], best["model"])
        self.assertIn("promises_kept", facts["players"][winner["model"]])
        self.assertIn("votes_held", facts)

    def test_each_rounds_social_record_is_computed(self) -> None:
        report = build_season_report(self.season)
        rounds = season_insights.social_rounds(report)
        self.assertEqual([r["round"] for r in rounds], [r["round"] for r in report["rounds"]])
        for mine, theirs in zip(rounds, report["rounds"]):
            first = [v for v in theirs["votes"] if not v.get("is_revote")]
            self.assertEqual(sum(v["count"] for v in mine["votes"].values()), len(first))
            self.assertEqual(mine["promises"]["broken"], sum(p["count"] for p in mine["promises_broken_by"]))

    def test_a_letter_can_place_one_chart(self) -> None:
        markdown = "---\ntitle: T\n---\nHi.\n\n## S\n\nText.\n\n{{embed: chart blocs}}\n"
        self.assertEqual(season_letter.parse(markdown)["sections"][0]["blocks"][1], {"type": "embed", "name": "chart", "chart": "blocs", "models": []})
        self.assertEqual(season_letter.check(markdown, {"this_season": {}}, self.season, []), [])
        problems = season_letter.check(markdown.replace("blocs", "pie"), {"this_season": {}}, self.season, [])
        self.assertTrue(any("no chart named 'pie'" in p for p in problems))

    def test_a_letter_page_explains_the_game_and_the_cast(self) -> None:
        (self.letters / f"{self.season.name}.md").write_text("---\ntitle: First\nissue: 1\n---\nHello.\n\n## A\n\nText.\n")
        report = build_season_report(self.season)
        html = render_report_html(report)
        self.assertIn("function letterGuide(", html)
        self.assertIn("/watch?season=", html)
        self.assertNotIn('tags.push("roster "', html)  # the roster's internal name is not shown

    def test_a_single_season_letter_uses_only_its_own_season(self) -> None:
        other = self.season.parent / "20261101-000000-cheap_recent_openrouter"
        import shutil

        shutil.copytree(self.season, other)
        (other / "report.json").write_text(json.dumps(build_season_report(other)))  # a pooled season is read from its report
        report = build_season_report(self.season)
        pooled = season_insights.collect(self.season.parent, self.season, report)
        alone = season_insights.collect(self.season.parent, self.season, report, scope="season")
        self.assertEqual((pooled["basis"]["seasons"], alone["basis"]["seasons"]), (2, 1))
        self.assertNotIn("mole_record", alone)  # a record across seasons has no place in a one-season letter
        (self.letters / f"{self.season.name}.md").write_text(
            f"---\ntitle: First\nissue: 1\nseason: 1\nscope: season\n---\nSeason 1 had {alone['basis']['player_seasons']} players.\n"
        )
        letter = build_season_report(self.season)["letter"]
        self.assertEqual((letter["season"], letter["scope"]), (1, "season"))
        self.assertEqual(letter["basis"]["seasons"], 1)

    def test_an_unfinished_or_other_roster_season_is_not_pooled(self) -> None:
        other = self.season.parent / "20261101-000000-deepseek_test"
        other.mkdir()
        (other / "scorecard.json").write_text(json.dumps({"finished": True, "roster": "deepseek_test"}))
        stopped = self.season.parent / "20261102-000000-cheap_recent_openrouter"
        stopped.mkdir()
        (stopped / "scorecard.json").write_text(json.dumps({"finished": False, "roster": "cheap_recent_openrouter"}))
        report = build_season_report(self.season)
        self.assertEqual([folder.name for folder, _ in season_insights.pool(self.season.parent, self.season, report)], [self.season.name])


class PromisesCardTest(unittest.TestCase):
    def test_the_card_counts_settled_promises_and_never_calls_unsettled_ones_kept(self) -> None:
        # 2026-11-29: the card said a model "kept all 12" when 1 of its 12 had been settled
        import inspect

        from backend import season_report

        source = inspect.getsource(season_report._takeaways)
        self.assertIn("settled vote promises were kept", source)
        self.assertIn("kept all {settled(keeper)} it settled", source)
        self.assertNotIn("of its own", source)


if __name__ == "__main__":
    unittest.main()


class NumberedListTest(unittest.TestCase):
    def test_numbered_lines_become_an_ordered_list(self):
        parsed = season_letter.parse("Intro line.\n\n## Steps\n\n1. **Round 7.** First step.\n2. Second step.\n3. Third step.\n\nAfter.\n- a bullet\n")
        blocks = parsed["sections"][0]["blocks"]
        self.assertEqual([b["type"] for b in blocks], ["ol", "p", "ul"])
        self.assertEqual(len(blocks[0]["items"]), 3)
        self.assertEqual(blocks[0]["items"][0][0], {"text": "Round 7.", "bold": True})
        self.assertEqual(blocks[0]["items"][1], [{"text": "Second step."}])
