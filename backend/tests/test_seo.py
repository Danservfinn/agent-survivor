"""What crawlers read: robots.txt, the sitemap, the IndexNow key, the Index page,
report titles and the canonical link on the static pages (backend/seo.py)."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from starlette.requests import Request

from backend import api, live_season, seo
from backend.season_report import build_season_report
from backend.tests.report_fixtures import played_season

NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def _request(headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw, "query_string": b""})


def _season(root: Path, name: str, *, state: str | None = None, finished: bool = True, scored: bool = True) -> Path:
    """A copy of the scripted season under `root`, made public, unlisted or withdrawn,
    finished or still playing, with the Index scored (as after the judges) or not."""
    dest = root / name
    shutil.copytree(played_season(), dest)
    if state:
        (dest / "visibility.json").write_text(json.dumps({"state": state, "token": "tok-" + "x" * 20 if state == "unlisted" else None, "embargo": False}))
    if finished:
        (dest / "scorecard.json").write_text(json.dumps({"finished": True, "generated_at": "2026-11-29 10:00:00 UTC", "rescored_at": "2026-11-29 12:30:00 UTC"}))
    return dest


def _scored(report: dict) -> dict:
    """The report as it reads once the judges have scored every player."""
    for i, m in enumerate(report["models"]):
        m.update(index_scored=True, survivor_index=80.0 - i * 5, index_low=76.0 - i * 5, index_high=84.0 - i * 5)
    return report


class SeoSeasonsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name) / "seasons"
        cls.root.mkdir()
        cls.public = _season(cls.root, "20261129-100000-lab_mix_openrouter")
        cls.unlisted = _season(cls.root, "20261129-110000-lab_mix_openrouter", state="unlisted")
        cls.withdrawn = _season(cls.root, "20261129-120000-lab_mix_openrouter", state="withdrawn")
        cls.playing = _season(cls.root, "20261130-150000-top_tier_openrouter", finished=False)
        base = build_season_report(cls.public)
        cls.base = base
        real = {}

        def report(season_dir):
            if Path(season_dir).name not in real:
                real[Path(season_dir).name] = _scored(build_season_report(season_dir)) if Path(season_dir) != cls.playing else build_season_report(season_dir)
            return real[Path(season_dir).name]

        cls.patch = patch("backend.season_report.cached_season_report", side_effect=report)
        cls.patch.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.patch.stop()
        cls.tmp.cleanup()

    def test_robots_allows_every_crawler_and_names_the_sitemap(self) -> None:
        text = seo.robots_txt()
        self.assertIn("Sitemap: https://agentsurvivor.com/sitemap.xml", text)
        self.assertNotIn("Disallow", text)
        for name in ("GPTBot", "ClaudeBot", "*"):
            self.assertIn(f"User-agent: {name}\nAllow: /", text)

    def test_sitemap_lists_public_pages_and_only_public_seasons(self) -> None:
        tree = ElementTree.fromstring(seo.sitemap_xml(self.root).encode())
        urls = {u.find("s:loc", NS).text: (u.find("s:lastmod", NS).text if u.find("s:lastmod", NS) is not None else None) for u in tree.findall("s:url", NS)}
        for path in ("/", "/methodology", "/history"):
            self.assertIn(f"https://agentsurvivor.com{path}", urls)
        # one finished season is not a ranking: /index stays out until INDEX_MIN_SEASONS, and the closed /enter never goes in
        self.assertNotIn("https://agentsurvivor.com/index", urls)
        self.assertNotIn("https://agentsurvivor.com/enter", urls)
        self.assertIn(f"https://agentsurvivor.com/report/{self.public.name}", urls)
        self.assertIn(f"https://agentsurvivor.com/report/{self.playing.name}", urls)
        self.assertNotIn(f"https://agentsurvivor.com/report/{self.unlisted.name}", urls)
        self.assertNotIn(f"https://agentsurvivor.com/report/{self.withdrawn.name}", urls)
        self.assertNotIn("https://agentsurvivor.com/report", urls)  # the bare /report repeats a season page
        # dates come from the data: the finished season's rescoring, and the Index follows it
        self.assertEqual(urls[f"https://agentsurvivor.com/report/{self.public.name}"], "2026-11-29T12:30:00+00:00")
        since, _, _ = seo.methodology_updated()
        self.assertEqual(urls["https://agentsurvivor.com/methodology"], seo.w3c(since))
        self.assertIsNone(urls["https://agentsurvivor.com/"])  # no data date, so none is claimed

    def test_sitemap_lists_only_released_days_of_a_season_on_air(self) -> None:
        from backend import airing

        vault = Path(self.tmp.name) / "airing"
        rec = {"season": self.playing.name, "status": "airing", "released": 2, "start_date": "2026-12-02", "time": "12:00",
               "tz": "America/New_York", "episodes": [{"round": 1, "kind": "round"}, {"round": 2, "kind": "round"}, {"round": 3, "kind": "finale"}]}
        (vault / self.playing.name).mkdir(parents=True)
        (vault / self.playing.name / airing.STATE_NAME).write_text(json.dumps(rec))
        with patch.dict("os.environ", {"SURVIVOR_AIRING_DIR": str(vault)}):
            tree = ElementTree.fromstring(seo.sitemap_xml(self.root).encode())
            urls = {u.find("s:loc", NS).text: (u.find("s:lastmod", NS).text if u.find("s:lastmod", NS) is not None else None) for u in tree.findall("s:url", NS)}
            day = f"https://agentsurvivor.com/report/{self.playing.name}/day/"
            # each released day is listed and dated by its release (noon New York, in UTC)
            self.assertEqual(urls[day + "1"], "2026-12-02T17:00:00+00:00")
            self.assertEqual(urls[day + "2"], "2026-12-03T17:00:00+00:00")
            self.assertNotIn(day + "3", urls)  # not out yet: never named where a crawler reads
            self.assertFalse(any("/day/" in u for u in urls if self.public.name in u))  # never aired, no day pages
            for status in ("planned", "cancelled"):
                (vault / self.playing.name / airing.STATE_NAME).write_text(json.dumps({**rec, "status": status}))
                self.assertFalse(any("/day/" in u for u, _ in seo.sitemap_entries(self.root)), status)

    def test_index_is_noindex_until_enough_seasons(self) -> None:
        page = seo.render_index_html(self.root, Path(self.tmp.name) / "no-frontend")
        self.assertIn('<meta name="robots" content="noindex, follow">', page)
        with patch.object(seo, "INDEX_MIN_SEASONS", 1):
            page = seo.render_index_html(self.root, Path(self.tmp.name) / "no-frontend")
            self.assertNotIn('name="robots"', page)
            tree = ElementTree.fromstring(seo.sitemap_xml(self.root).encode())
            urls = {u.find("s:loc", NS).text: (u.find("s:lastmod", NS).text if u.find("s:lastmod", NS) is not None else None) for u in tree.findall("s:url", NS)}
            self.assertEqual(urls["https://agentsurvivor.com/index"], "2026-11-29T12:30:00+00:00")
            self.assertNotIn("https://agentsurvivor.com/enter", urls)

    def test_index_uses_only_finished_public_seasons(self) -> None:
        data = seo.index_data(self.root)
        self.assertEqual([s["season_id"] for s in data["seasons"]], [self.public.name])
        self.assertEqual(data["updated"], seo._parse_utc("2026-11-29 12:30:00 UTC"))

    def test_index_page_answers_its_question_with_real_names(self) -> None:
        page = seo.render_index_html(self.root, Path(self.tmp.name) / "no-frontend")
        report = _scored(build_season_report(self.public))
        top = report["models"][0]
        self.assertIn(f"<title>{seo.INDEX_TITLE}</title>", page)
        self.assertIn(f"<h1>{seo.INDEX_TITLE}</h1>", page)
        answer = re.search(r'<p class="ix-answer">(.*?)</p>', page).group(1)
        self.assertIn(top["model"], answer)
        self.assertIn("Index v12", answer.replace("&#x27;", "'"))
        self.assertIn("1 public season", answer)
        self.assertLessEqual(len(answer.split()), 40)
        self.assertIn(f'<meta name="description" content="{answer}">', page)
        self.assertIn('<link rel="canonical" href="https://agentsurvivor.com/index">', page)
        self.assertIn('Last updated <time datetime="2026-11-29T12:30:00+00:00">', page)
        # the table: every model by real name, with the tree name beside it
        table = page.split('<table class="ix-table">', 1)[1].split("</table>", 1)[0]
        for m in report["models"]:
            self.assertIn(seo.esc(m["model"]), table)
            if m.get("alias"):
                self.assertIn(seo.esc(m["alias"]), table)
        self.assertIn('"@type": "Dataset"', page)
        # the season still playing is shown by real names but is not in the Index
        self.assertIn('id="playing"', page)
        self.assertNotIn(self.unlisted.name, page)
        self.assertNotIn(self.withdrawn.name, page)

    def test_report_titles_name_the_winner_and_the_jury_vote(self) -> None:
        report = build_season_report(self.public)
        winner = report["season"].get("winner")
        title = seo.report_title(report)
        if winner:
            self.assertTrue(title.startswith("Agent Survivor, 29 Nov 2026: "), title)
            self.assertIn(f"{winner} Wins", title)
        made_up = {
            "season": {"date": "2026-11-30 03:31", "winner": "Mistral Large 4", "winner_id": "a5", "players": 12},
            "finale": {"tally": {"a2": 0, "a5": 3, "a10": 2}, "runoff": None},
        }
        self.assertEqual(seo.report_title(made_up), "Agent Survivor, 30 Nov 2026: Mistral Large 4 Wins on a 3-2-0 Jury Vote")
        made_up["finale"] = {"tally": {"a5": 2, "a10": 2}, "runoff": {"tied_ids": ["a5", "a10"]}}
        self.assertEqual(seo.report_title(made_up), "Agent Survivor, 30 Nov 2026: Mistral Large 4 Wins a Jury Runoff After a 2-2 Tie")
        playing = {"season": {"date": "2026-11-30 15:35", "players": 12, "last_round": 5, "winner": None}}
        self.assertEqual(seo.report_title(playing), "Agent Survivor, 30 Nov 2026: 12 AI Agents Play Survivor, Round 5 in Progress")

    def test_report_page_carries_the_title_and_a_season_description(self) -> None:
        from backend.season_report import render_report_html

        report = build_season_report(self.public)
        page = render_report_html(report, site_url="https://agentsurvivor.com")
        self.assertIn(f"<title>{seo.esc(seo.report_title(report))}</title>", page)
        description = re.search(r'<meta name="description" content="([^"]*)">', page).group(1)
        self.assertTrue(description)
        self.assertNotIn("__REPORT_", description)
        self.assertIn(f'<link rel="canonical" href="https://agentsurvivor.com/report/{self.public.name}">', page)


class SeoEmptyTest(unittest.TestCase):
    def test_no_finished_season_says_so(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            page = seo.render_index_html(Path(tmp), Path(tmp))
        self.assertIn("No public season has finished yet", page)
        self.assertIn("Last updated: no public season has finished yet", page)
        self.assertNotIn("application/ld+json", page)


class SeoRoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dist = Path(self.tmp.name) / "out"
        self.dist.mkdir()
        (self.dist / "index.html").write_text('<html><head><title>Home</title></head><body><main>Home</main></body></html>')
        (self.dist / "methodology.html").write_text(
            '<html><head><title>Methodology</title></head><body><h1>How</h1><p class="meth-updated"></p></body></html>'
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_routes_answer(self) -> None:
        with patch.object(live_season, "SEASONS_DIR", Path(self.tmp.name) / "none"), patch.object(api, "FRONTEND_DIST", self.dist):
            robots = api.robots_txt(_request())
            self.assertEqual(robots.status_code, 200)
            self.assertIn(b"Sitemap:", robots.body)
            sitemap = api.sitemap_xml(_request())
            self.assertTrue(sitemap.headers["content-type"].startswith("application/xml"))
            self.assertEqual(api.sitemap_xml(_request({"If-None-Match": sitemap.headers["etag"]})).status_code, 304)
            key = api.indexnow_key(seo.INDEXNOW_KEY, _request())
            self.assertEqual(key.body.decode(), seo.INDEXNOW_KEY)
            with self.assertRaises(Exception):
                api.indexnow_key("not-the-key", _request())  # any other .txt is a plain not-found
            index = api.survivor_index_page(_request())
            self.assertIn(b"<h1>Which LLM Is Best at Social Deception?", index.body)

    def test_static_pages_get_a_canonical_link_and_methodology_its_date(self) -> None:
        with patch.object(api, "FRONTEND_DIST", self.dist):
            home = api.serve_frontend(_request(), "").body.decode()
            meth = api.serve_frontend(_request(), "methodology").body.decode()
        self.assertIn('<link rel="canonical" href="https://agentsurvivor.com/"/>', home)
        self.assertIn('<link rel="canonical" href="https://agentsurvivor.com/methodology"/>', meth)
        since, rules, index = seo.methodology_updated()
        self.assertIn(f'<p class="meth-updated">Last updated {seo.long_date(since)} · rules version {rules} · Survivor Index v{index}</p>', meth)

    def test_index_with_a_slash_goes_to_the_index(self) -> None:
        with patch.object(api, "FRONTEND_DIST", self.dist):
            response = api.serve_frontend(_request(), "index/")
        self.assertEqual((response.status_code, response.headers["location"]), (301, "/index"))

    def test_canonical_addresses(self) -> None:
        self.assertEqual(seo.canonical_url(""), "https://agentsurvivor.com/")
        self.assertEqual(seo.canonical_url("history"), "https://agentsurvivor.com/history")
        self.assertEqual(seo.canonical_url("methodology.html"), "https://agentsurvivor.com/methodology")
        self.assertIsNone(seo.canonical_url("entry"))  # a private page names no canonical
        self.assertIsNone(seo.canonical_url("404.html"))


if __name__ == "__main__":
    unittest.main()
