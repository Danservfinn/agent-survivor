"""The whole season in pages (backend/narrative_page.py), its password
(backend/page_password.py) and who gets past it (backend/api.py)."""

from __future__ import annotations

import asyncio
import io
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from starlette.requests import Request

from backend import api, narrative_page, page_password
from backend.episode_text import days
from backend.season_report import build_season_report
from backend.tests.report_fixtures import copy_season

SITE = "https://agentsurvivor.com"
WORD = "tide-and-ember"


def request(method: str = "GET", *, headers: dict[str, str] | None = None, body: bytes = b"", cookie: str | None = None, ip: str = "203.0.113.9") -> Request:
    pairs = dict(headers or {})
    if cookie:
        pairs["cookie"] = f"{page_password.COOKIE}={cookie}"
    scope = {"type": "http", "method": method, "path": "/", "query_string": b"", "scheme": "https",
             "headers": [(k.lower().encode(), v.encode()) for k, v in pairs.items()], "client": (ip, 4321), "server": ("agentsurvivor.com", 443)}

    async def receive() -> dict:
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def form(fields: dict[str, str], **kwargs) -> Request:
    return request("POST", headers={"content-type": "application/x-www-form-urlencoded", "origin": SITE, **kwargs.pop("headers", {})},
                   body=urlencode(fields).encode(), **kwargs)


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name) / "state" / "page-passwords.json"
        env = patch.dict(os.environ, {"SURVIVOR_PAGE_PASSWORDS": str(self.store), "SURVIVOR_PUBLIC_URL": SITE})
        env.start()
        self.addCleanup(env.stop)


class PasswordTest(StoreCase):
    def test_a_season_with_no_password_opens_for_nothing(self) -> None:
        self.assertFalse(page_password.has("s1"))
        self.assertFalse(page_password.check("s1", ""))
        self.assertFalse(page_password.check("s1", WORD))
        self.assertIsNone(page_password.cookie_for("s1"))
        self.assertFalse(page_password.cookie_opens("s1", "v1.99999999999.abc"))

    def test_the_right_password_opens_and_the_store_keeps_no_password(self) -> None:
        page_password.set_password("s1", WORD)
        self.assertTrue(page_password.check("s1", WORD))
        for wrong in ("", None, WORD + " ", WORD.upper(), "x" * 500):
            self.assertFalse(page_password.check("s1", wrong))
        self.assertFalse(page_password.check("s2", WORD))
        self.assertNotIn(WORD, self.store.read_text())
        self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o600)

    def test_a_short_password_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            page_password.set_password("s1", "abc")
        self.assertFalse(page_password.has("s1"))

    def test_the_cookie_opens_its_own_season_until_it_runs_out(self) -> None:
        page_password.set_password("s1", WORD)
        page_password.set_password("s2", WORD)
        value, lasts = page_password.cookie_for("s1", now=1000.0)
        self.assertEqual(lasts, page_password.LASTS_S)
        self.assertTrue(page_password.cookie_opens("s1", value, now=1000.0 + lasts - 1))
        self.assertFalse(page_password.cookie_opens("s1", value, now=1000.0 + lasts + 1))
        self.assertFalse(page_password.cookie_opens("s2", value, now=1000.0))
        version, expiry, signature = value.split(".")
        self.assertFalse(page_password.cookie_opens("s1", f"{version}.{int(expiry) + 5}.{signature}", now=1000.0))
        self.assertFalse(page_password.cookie_opens("s1", value[:-2] + "zz", now=1000.0))
        for junk in (None, "", "v1", "v2.1.x", "v1.x.y", "a" * 300):
            self.assertFalse(page_password.cookie_opens("s1", junk, now=1000.0))

    def test_a_new_password_ends_the_old_cookies(self) -> None:
        page_password.set_password("s1", WORD)
        value, _ = page_password.cookie_for("s1")
        page_password.set_password("s1", WORD + "-two")
        self.assertFalse(page_password.cookie_opens("s1", value))
        self.assertFalse(page_password.check("s1", WORD))
        self.assertTrue(page_password.clear("s1"))
        self.assertFalse(page_password.clear("s1"))
        self.assertFalse(page_password.has("s1"))

    def test_the_command_reads_the_password_from_standard_input(self) -> None:
        with patch("sys.stdin", io.StringIO(WORD + "\n")), patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(page_password.main(["set", "s1"]), 0)
        self.assertNotIn(WORD, out.getvalue())
        self.assertTrue(page_password.check("s1", WORD))
        with patch("sys.stdin", io.StringIO("abc\n")), patch("sys.stdout", io.StringIO()):
            self.assertEqual(page_password.main(["set", "s2"]), 1)


class SeasonCase(StoreCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.season_tmp = tempfile.TemporaryDirectory()
        cls.season_dir = copy_season(Path(cls.season_tmp.name))
        cls.report = build_season_report(cls.season_dir)
        cls.season = cls.report["season"]["season_id"]
        first = days(cls.report)[0]["round"]
        cls.scenes = [
            {"id": "roster", "round": None, "file": "scene-roster.jpg", "key": "k0", "caption": "The roster on the beach.", "depicts": "Everyone <here>."},
            {"id": f"round-{first}", "round": first, "file": f"scene-round-{first}.jpg", "key": "k1", "caption": "The first council."},
            {"id": "jury", "round": None, "file": "scene-jury.jpg", "key": "k2", "caption": "The jury walks in."},
        ]
        winner = next(m for m in cls.report["models"] if m.get("is_winner"))
        cls.winner = winner
        cls.stories = {winner["agent_id"]: {
            "writer": "lab/Writer One", "intro": [{"type": "p", "spans": [{"text": "It won by keeping <its> word.", "bold": True}]}],
            "sections": [{"title": "The game it played", "blocks": [{"type": "p", "spans": [{"text": "It kept quiet."}]},
                                                                    {"type": "ol", "items": [[{"text": "First."}], [{"text": "Then."}]]}]}]}}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.season_tmp.cleanup()

    def full_report(self) -> dict:
        return {**self.report, "scenes": self.scenes, "stories": self.stories}


class PageTest(SeasonCase):
    def setUp(self) -> None:
        super().setUp()
        self.db = self.season_dir / "season.db"
        self.home = f"/report/{self.season}/narrative"
        self.last = len(days(self.report))

    def test_the_cover_has_a_card_for_each_day_and_tells_no_day(self) -> None:
        html = narrative_page.render_cover(self.full_report(), label="Season 1", on_air=True)
        self.assertGreater(self.last, 2)
        self.assertIn(f"<h1>The season in {self.last} days.</h1>", html)
        toc = html.split('<nav class="wrap toc"')[1]
        marks = [toc.index(f'href="{self.home}/day/{d["day"]}"') for d in days(self.report)]
        self.assertEqual(marks, sorted(marks))
        self.assertIn(f'href="{self.home}/agents"', toc)
        self.assertEqual(html.count(f'src="{self.home}/share/scene-roster.jpg?v=k0"'), 1)
        self.assertIn("Everyone &lt;here&gt;.", html)
        self.assertNotIn('class="ch"', html)
        self.assertIn("days that are not out yet", html)
        self.assertNotIn("days that are not out yet", narrative_page.render_cover(self.full_report(), label="Season 1"))
        self.assertNotIn(f'href="{self.home}/agents"', narrative_page.render_cover({**self.report, "scenes": self.scenes}, label="Season 1"))
        self.assertIsNone(narrative_page.render_cover({"season": {"season_id": "s1"}, "rounds": []}, label="Season 1"))

    def test_every_page_has_the_bar_that_leads_to_each_day(self) -> None:
        report = self.full_report()
        pages = {"cover": narrative_page.render_cover(report, label="Season 1"), "agents": narrative_page.render_agents(report, label="Season 1"),
                 2: narrative_page.render_day(report, self.db, 2, label="Season 1")}
        for here, html in pages.items():
            bar = html.split('<nav class="daynav"')[1].split("</nav>")[0]
            hrefs = re.findall(r'href="([^"]+)"', bar)
            self.assertEqual(hrefs, [self.home] + [f"{self.home}/day/{d['day']}" for d in days(self.report)] + [f"{self.home}/agents"])
            self.assertEqual(bar.count('aria-current="page"'), 1)
            current = {"cover": f'href="{self.home}" class="w" aria-current="page"', "agents": f'href="{self.home}/agents" class="w" aria-current="page"',
                       2: f'href="{self.home}/day/2" aria-current="page" aria-label="Day 2"'}[here]
            self.assertIn(current, bar)
            self.assertIn(f'title="Day 1: {days(self.report)[0]["headline"]}"'.replace("'", "&#x27;"), bar)
            self.assertNotIn("<script", html)
            self.assertIn('name="robots" content="noindex, nofollow"', html)
            self.assertNotIn("no-referrer", html)
            self.assertNotIn("?k=", html)
        self.assertNotIn(f'href="{self.home}/agents"', narrative_page.render_day(self.report, self.db, 2, label="Season 1"))

    def test_a_day_is_one_page_with_every_chapter_and_its_own_pictures(self) -> None:
        first = narrative_page.render_day(self.full_report(), self.db, 1, label="Season 1")
        self.assertEqual(first.count("<h1>"), 1)
        self.assertIn(days(self.report)[0]["headline"].split()[0], first.split("<h1>")[1].split("</h1>")[0])
        self.assertIn('id="state"', first)
        self.assertIn('id="council"', first)  # the closed chapters are here: the page is for readers
        self.assertEqual(first.count(f'src="{self.home}/share/{self.scenes[1]["file"]}?v=k1"'), 1)
        self.assertNotIn(f'src="/report/{self.season}/share/', first)
        self.assertNotIn("scene-jury.jpg", first)
        ids = re.findall(r' id="([^"]+)"', first)
        self.assertEqual(len(ids), len(set(ids)))
        # the foot of a day leads on; the first has no day before it
        foot = first.split('<div class="next">')[1]
        self.assertIn(f'href="{self.home}/day/2">Day 2 →</a>', foot)
        self.assertNotIn("← Day", foot)
        final = narrative_page.render_day(self.full_report(), self.db, self.last, label="Season 1")
        self.assertEqual(final.count(f'src="{self.home}/share/scene-jury.jpg?v=k2"'), 1)
        foot = final.split('<div class="next">')[1]
        self.assertIn("That was the season.", foot)
        self.assertIn(f'href="{self.home}/day/{self.last - 1}">← Day {self.last - 1}</a>', foot)
        self.assertIn(f'href="{self.home}/agents">', foot)
        self.assertIsNone(narrative_page.render_day(self.full_report(), self.db, self.last + 1, label="Season 1"))

    def test_the_agents_page_tells_each_story_in_finishing_order(self) -> None:
        html = narrative_page.render_agents(self.full_report(), label="Season 1")
        aid = self.winner["agent_id"]
        self.assertIn(f'<article class="agent" id="story-{aid}">', html)
        self.assertIn(f'<a href="#story-{aid}">', html)
        self.assertIn("It won by keeping &lt;its&gt; word.", html)
        self.assertIn("<ol><li>First.</li><li>Then.</li></ol>", html)
        self.assertIn("Written by Writer One", html)
        # its record sits beside its story, as on its own story page
        self.assertIn("<h3>The record</h3>", html)
        self.assertIn(f"<li><span>Finish</span><b>1st of {len(self.report['models'])}</b></li>", html)
        self.assertIn(f'href="{self.home}/day/{self.last}">← Day {self.last}</a>', html)
        self.assertIsNone(narrative_page.render_agents(self.report, label="Season 1"))

    def test_the_site_words_are_kept(self) -> None:
        report = self.full_report()
        for html in (narrative_page.render_cover(report, label="Season 1", on_air=True), narrative_page.render_agents(report, label="Season 1"),
                     narrative_page.render_gate(self.season, label="Season 1")):
            text = re.sub(r"<[^>]+>", " ", html.split("<body>")[1])
            for word in ("cast", "show"):  # the roster, a season
                self.assertIsNone(re.search(rf"\b{word}\b", text, re.I), word)

    def test_once_the_season_is_over_the_pages_are_public_with_the_daily_pages_rule(self) -> None:
        report = self.full_report()
        cover = narrative_page.render_cover(report, label="Season 1", private=False, site=SITE, path="/results", current="/results")
        self.assertIn(f'<link rel="canonical" href="{SITE}/results">', cover)
        self.assertNotIn("noindex", cover)
        self.assertNotIn("password", cover.split("</style>")[1].lower())
        self.assertIn(f'src="/report/{self.season}/share/scene-roster.jpg?v=k0"', cover)  # the season's own pictures
        self.assertIn(f'property="og:image" content="{SITE}/report/{self.season}/share/scene-roster.jpg?v=k0"', cover)
        self.assertIn(f'href="/report/{self.season}">The full report</a>', cover)
        self.assertIn('<a href="/results" aria-current="page">', cover)
        self.assertIn(f'<link rel="canonical" href="{SITE}{self.home}">', narrative_page.render_cover(report, label="Season 1", private=False, site=SITE))

        kwargs = dict(label="Season 1", private=False, site=SITE)
        visitor = narrative_page.render_day(report, self.db, 1, reader=False, notice="Check the address.", **kwargs)
        reader = narrative_page.render_day(report, self.db, 1, reader=True, **kwargs)
        for html in (visitor, reader):
            # the same story as the season's daily page, which is the one to find
            self.assertIn(f'<link rel="canonical" href="{SITE}/report/{self.season}/day/1">', html)
            self.assertNotIn("noindex", html)
            self.assertNotIn("/narrative/share/", html)
            self.assertIn(f'src="/report/{self.season}/share/{self.scenes[1]["file"]}?v=k1"', html)
            self.assertNotIn("<script", html)
        # a visitor reads the open chapters; the rest waits behind the form, which comes back to this day
        self.assertIn('id="state"', visitor)
        self.assertNotIn('id="council"', visitor)
        self.assertEqual(visitor.count('action="/api/subscribe"'), 1)
        self.assertIn(f'name="next" value="{self.home}/day/1"', visitor)
        self.assertIn("The rest of day 1 is free with your email.", visitor)
        self.assertIn('<button type="submit">Follow Season 1</button>', visitor)
        self.assertIn("Check the address.", visitor)
        for path in ("/results", self.home, f"{self.home}/day/1", f"{self.home}/day/10"):
            self.assertRegex(path, api._RETURN_PATH)
        for path in ("/results/evil", f"{self.home}/day/0", f"{self.home}/day/1/x", f"{self.home}/day/100"):
            self.assertIsNone(api._RETURN_PATH.fullmatch(path), path)
        # a reader has every chapter and no form
        self.assertIn('id="council"', reader)
        self.assertNotIn('action="/api/subscribe"', reader)
        # the stories stay out of search, as the story pages do
        self.assertIn('name="robots" content="noindex"', narrative_page.render_agents(report, **kwargs))

    def test_the_form_says_nothing_of_the_season(self) -> None:
        html = narrative_page.render_gate(self.season, label="Season 1", notice="That is <not> the password.", next_path=f"{self.home}/day/3")
        self.assertIn(f'<form method="post" action="{self.home}">', html)
        self.assertIn(f'<input type="hidden" name="next" value="{self.home}/day/3">', html)
        self.assertIn('type="password" name="password"', html)
        self.assertIn("That is &lt;not&gt; the password.", html)
        self.assertNotIn("<script", html)
        # a browser posts a form with "Origin: null" under no-referrer, and the form is then refused
        self.assertNotIn("no-referrer", html)
        self.assertIn('name="referrer" content="same-origin"', html)
        for model in self.report["models"]:
            self.assertNotIn(model["model"], html)
        self.assertNotIn("<img", html)
        self.assertNotIn("daynav", html.split("</style>")[1])
        self.assertNotIn('name="next"', narrative_page.render_gate(self.season, label="Season 1"))


class RouteTest(SeasonCase):
    def setUp(self) -> None:
        super().setUp()
        api._pass_hits.clear()
        api._pass_wrong.clear()
        page_password.set_password(self.season, WORD)
        self.home = f"/report/{self.season}/narrative"
        share = self.season_dir / "share"
        share.mkdir(exist_ok=True)
        (share / "scene-roster.jpg").write_bytes(b"\xff\xd8picture")
        for target, value in (("backend.airing.record", {"status": "airing", "label": "Season 1"}), ("backend.airing.full_dir", self.season_dir)):
            p = patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def cookie(self) -> str:
        return page_password.cookie_for(self.season)[0]

    def post(self, password: str, next_path: str | None = None, **kwargs):
        fields = {"password": password, **({"next": next_path} if next_path is not None else {})}
        return asyncio.run(api.season_narrative_unlock(self.season, form(fields, **kwargs)))

    def pages(self, req_for) -> list:
        return [api.season_narrative_page(self.season, req_for()), api.season_narrative_day_page(self.season, 1, req_for()),
                api.season_narrative_agents_page(self.season, req_for())]

    def test_a_season_with_no_password_has_no_pages(self) -> None:
        page_password.clear(self.season)
        for response in self.pages(request):
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.post(WORD).status_code, 404)
        self.assertEqual(api.season_narrative_page("../etc", request()).status_code, 404)

    def test_without_the_cookie_a_visitor_gets_the_form_and_nothing_of_the_season(self) -> None:
        asked = [self.home, f"{self.home}/day/1", f"{self.home}/agents"]
        for req_for in (request, lambda: request(cookie="v1.99999999999.forged")):
            for response, path in zip(self.pages(req_for), asked):
                body = response.body.decode()
                self.assertEqual(response.status_code, 200)
                self.assertIn('type="password"', body)
                self.assertIn(f'name="next" value="{path}"', body)  # the form comes back to the page asked for
                self.assertNotIn('class="ch"', body)
                self.assertNotIn(self.winner["model"], body)
                self.assertEqual(response.headers["cache-control"], "private, no-store")
                self.assertEqual(response.headers["referrer-policy"], "same-origin")
                self.assertIn("noindex", response.headers["x-robots-tag"])

    def test_a_wrong_password_is_refused_and_counted(self) -> None:
        response = self.post("not-the-word", f"{self.home}/day/4")
        self.assertEqual(response.status_code, 401)
        body = response.body.decode()
        self.assertIn("That is not the password.", body)
        self.assertIn(f'name="next" value="{self.home}/day/4"', body)
        self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(len(api._pass_wrong), 1)

    def test_the_right_password_buys_a_cookie_for_these_pages_only(self) -> None:
        response = self.post(WORD)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], self.home)
        cookie = response.headers["set-cookie"]
        for part in ("HttpOnly", "Secure", "SameSite=lax", f"Path={self.home}", f"Max-Age={page_password.LASTS_S}"):
            self.assertIn(part, cookie)
        value = re.match(rf"{page_password.COOKIE}=([^;]+)", cookie).group(1)
        self.assertTrue(page_password.cookie_opens(self.season, value))
        self.assertEqual(api._pass_wrong, [])

    def test_the_form_goes_back_to_the_page_asked_for_and_nowhere_else(self) -> None:
        for asked in (f"{self.home}/day/7", f"{self.home}/agents", self.home):
            self.assertEqual(self.post(WORD, asked).headers["location"], asked)
        for asked in ("https://example.com/", "//example.com", "/report/other/narrative/day/1", f"{self.home}/day/1/../../x", f"{self.home}/share/season.db",
                      f"{self.home}/day/0", ""):
            api._pass_hits.clear()
            self.assertEqual(self.post(WORD, asked).headers["location"], self.home, asked)

    def test_the_cookie_opens_every_page_and_the_pictures(self) -> None:
        cover, day, agents = self.pages(lambda: request(cookie=self.cookie()))
        for response in (cover, day):
            self.assertEqual(response.status_code, 200)
            self.assertIn('<nav class="daynav"', response.body.decode())
            self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertIn("days that are not out yet", cover.body.decode())
        self.assertIn('id="council"', day.body.decode())
        self.assertEqual(agents.status_code, 404)  # this fixture season has no stories
        self.assertEqual(api.season_narrative_day_page(self.season, 99, request(cookie=self.cookie())).status_code, 404)
        self.assertEqual(api.season_narrative_day_page(self.season, 0, request(cookie=self.cookie())).status_code, 404)
        picture = api.season_narrative_picture(self.season, "scene-roster.jpg", request(cookie=self.cookie()))
        self.assertEqual(Path(picture.path), self.season_dir / "share" / "scene-roster.jpg")
        self.assertTrue(picture.headers["cache-control"].startswith("private"))

    def test_a_picture_needs_the_cookie_and_a_scene_name(self) -> None:
        from fastapi import HTTPException

        for name, req in (("scene-roster.jpg", request()), ("scene-roster.jpg", request(cookie="v1.1.x")),
                          ("season.db", request(cookie=self.cookie())), ("scene-none.jpg", request(cookie=self.cookie())),
                          ("report.json", request(cookie=self.cookie()))):
            with self.assertRaises(HTTPException) as caught:
                api.season_narrative_picture(self.season, name, req)
            self.assertEqual(caught.exception.status_code, 404)

    def test_tries_are_limited_for_one_visitor_and_for_all_together(self) -> None:
        for _ in range(api.PASS_TRIES_PER_10_MIN):
            self.assertEqual(self.post("not-the-word").status_code, 401)
        self.assertEqual(self.post(WORD).status_code, 429)  # even the right word waits
        self.assertEqual(self.post(WORD, ip="198.51.100.7").status_code, 303)
        api._pass_hits.clear()
        api._pass_wrong.clear()
        with patch.object(api, "PASS_WRONG_PER_HOUR", 3):
            for n in range(3):
                self.assertEqual(self.post("not-the-word", ip=f"198.51.100.{20 + n}").status_code, 401)
            self.assertEqual(self.post(WORD, ip="198.51.100.99").status_code, 429)

    def test_a_browser_that_hides_its_origin_is_refused_so_the_page_must_not_ask_it_to(self) -> None:
        self.assertEqual(self.post(WORD, headers={"origin": "null"}).status_code, 403)
        self.assertEqual(self.post(WORD, headers={"origin": "http://127.0.0.1:18800"}).status_code, 303)

    def test_a_form_posted_from_another_site_is_refused(self) -> None:
        response = self.post(WORD, headers={"origin": "https://example.com"})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("set-cookie", response.headers)

    def test_once_the_season_is_over_no_password_is_asked_and_results_is_the_cover(self) -> None:
        over = {"status": "complete", "label": "Season 1", "season": self.season}
        state = {"airing": {"season": self.season, "complete": True}, "days": []}
        with patch("backend.airing.record", return_value=over), patch.object(api, "_report_season_dir", return_value=self.season_dir), \
                patch.object(api, "_airing_state", return_value=state):
            page_password.clear(self.season)  # with or without a password set
            for response, address in ((api.season_narrative_page(self.season, request()), self.home), (api.results_page(request()), "/results")):
                body = response.body.decode()
                self.assertEqual(response.status_code, 200)
                self.assertIn(f'<link rel="canonical" href="{SITE}{address}">', body)
                self.assertIn(f'href="{self.home}/day/1"', body)
                self.assertNotIn('type="password"', body)
                self.assertEqual(response.headers["cache-control"], "private, no-store")
                self.assertNotIn("x-robots-tag", response.headers)
            day = api.season_narrative_day_page(self.season, 1, request()).body.decode()
            self.assertIn('id="state"', day)
            self.assertNotIn('id="council"', day)  # no email: the open chapters only
            self.assertIn(f'name="next" value="{self.home}/day/1"', day)
            with patch.object(api, "_reader", return_value={"id": 1}):
                self.assertIn('id="council"', api.season_narrative_day_page(self.season, 1, request()).body.decode())
            sent = self.post(WORD)
            self.assertEqual((sent.status_code, sent.headers["location"]), (303, self.home))
            self.assertNotIn("set-cookie", sent.headers)

    def test_on_air_results_stays_the_day_by_day_list(self) -> None:
        state = {"airing": {"season": self.season, "label": "Season 1", "complete": False, "episodes": 10, "cast": []}, "days": []}
        with patch.object(api, "_airing_state", return_value=state), patch.object(api, "_narrative_public") as whole:
            response = api.results_page(request())
            whole.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("daynav", response.body.decode())

    def test_results_still_answers_when_the_whole_season_page_fails(self) -> None:
        state = {"airing": {"season": self.season, "label": "Season 1", "complete": True, "episodes": 10, "cast": []}, "days": []}
        with patch.object(api, "_airing_state", return_value=state), patch.object(api, "_narrative_public", side_effect=RuntimeError("boom")), \
                patch("builtins.print"):
            response = api.results_page(request())
        self.assertEqual(response.status_code, 200)
        self.assertIn("The season is over", response.body.decode())

    def test_the_operator_previews_each_days_email_behind_the_password(self) -> None:
        last = len(days(self.report))
        on_air = {"status": "airing", "label": "Season 1", "episodes": [{"episode": n} for n in range(1, last + 1)]}
        hooks = Path(self.tmp.name) / "hooks"
        hooks.mkdir()
        (hooks / f"{self.season}.md").write_text(f"## Day {last}\nstatus: draft\nsubject: The finale: a written hook\n\nA draft hook.\n")
        with patch("backend.airing.record", return_value=on_air), patch("backend.airing.day_dir", return_value=self.season_dir), \
                patch.dict(os.environ, {"SURVIVOR_TEASERS_DIR": str(hooks)}):
            # without the cookie: the form, and back to the list afterwards
            for response in (api.season_narrative_mail_index(self.season, request()), api.season_narrative_mail_page(self.season, last, None, request())):
                body = response.body.decode()
                self.assertIn('type="password"', body)
                self.assertIn(f'name="next" value="{self.home}/mail"', body)
                self.assertNotIn("A draft hook.", body)
            self.assertEqual(self.post(WORD, f"{self.home}/mail").headers["location"], f"{self.home}/mail")
            listing = api.season_narrative_mail_index(self.season, request(cookie=self.cookie())).body.decode()
            self.assertEqual(listing.count('<article class="mailrow">'), last)
            self.assertIn("The finale: a written hook", listing)
            self.assertIn("NOT approved: the rule-built one is sent", listing)
            self.assertIn(f'href="{self.home}/mail/{last}?v=rule"', listing)
            written = api.season_narrative_mail_page(self.season, last, None, request(cookie=self.cookie()))
            self.assertIn("A draft hook.", written.body.decode())
            self.assertEqual(written.headers["cache-control"], "private, no-store")
            self.assertIn("noindex", written.headers["x-robots-tag"])
            self.assertNotIn("A draft hook.", api.season_narrative_mail_page(self.season, last, "rule", request(cookie=self.cookie())).body.decode())
            self.assertEqual(api.season_narrative_mail_page(self.season, 0, None, request(cookie=self.cookie())).status_code, 404)
        with patch("backend.airing.record", return_value={"status": "complete", "label": "Season 1"}):
            self.assertEqual(api.season_narrative_mail_index(self.season, request(cookie=self.cookie())).status_code, 404)
            self.assertEqual(api.season_narrative_mail_page(self.season, 1, None, request(cookie=self.cookie())).status_code, 404)

    def test_off_air_the_public_rules_choose_the_folder(self) -> None:
        with patch("backend.airing.record", return_value=None):  # a season that was never aired day by day
            with patch.object(api, "_report_season_dir", return_value=self.season_dir) as chosen:
                self.assertEqual(api._narrative_dir(self.season), self.season_dir)
                chosen.assert_called_once_with(self.season, None)


if __name__ == "__main__":
    unittest.main()
