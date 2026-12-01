"""The whole season on one page (backend/narrative_page.py), its password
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


def form(password: str, **kwargs) -> Request:
    return request("POST", headers={"content-type": "application/x-www-form-urlencoded", "origin": SITE, **kwargs.pop("headers", {})},
                   body=urlencode({"password": password}).encode(), **kwargs)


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
    def page(self, **kwargs) -> str:
        return narrative_page.render(self.full_report(), self.season_dir / "season.db", label="Season 1", **kwargs)

    def test_every_day_is_on_the_page_once_in_order_with_its_own_ids(self) -> None:
        html = self.page()
        told = days(self.report)
        self.assertGreater(len(told), 2)
        marks = [html.index(f'<article class="day" id="day-{d["day"]}">') for d in told]
        self.assertEqual(marks, sorted(marks))
        self.assertIn(f"<h1>The season in {len(told)} days.</h1>", html)
        self.assertEqual(html.count("<h1>"), 1)
        for d in told:
            self.assertIn(f'href="#day-{d["day"]}"', html)
        ids = re.findall(r' id="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)), [i for i in ids if ids.count(i) > 1][:5])
        self.assertIn('id="day-1-council"', html)  # the closed chapters are here: the page is for readers
        self.assertIn("That was the season.", html)

    def test_the_pictures_are_served_from_under_the_page(self) -> None:
        html = self.page()
        base = f"/report/{self.season}/narrative/share/"
        self.assertEqual(html.count(f'src="{base}scene-roster.jpg?v=k0"'), 1)
        self.assertEqual(html.count(f'src="{base}scene-jury.jpg?v=k2"'), 1)
        self.assertEqual(html.count(f'src="{base}{self.scenes[1]["file"]}?v=k1"'), 1)
        self.assertNotIn(f'src="/report/{self.season}/share/', html)
        self.assertIn("Everyone &lt;here&gt;.", html)
        # the roster opens the page; the jury leads the last day
        self.assertLess(html.index("scene-roster.jpg"), html.index('id="day-1"'))
        self.assertGreater(html.index("scene-jury.jpg"), html.index(f'id="day-{len(days(self.report))}"'))

    def test_the_page_has_no_script_and_is_kept_from_search(self) -> None:
        html = self.page(on_air=True)
        self.assertNotIn("<script", html)
        self.assertIn('name="robots" content="noindex, nofollow"', html)
        self.assertNotIn("og:image", html)
        self.assertNotIn("?k=", html)
        self.assertIn("days that are not out yet", html)
        self.assertNotIn("days that are not out yet", self.page())
        for word in ("cast", "show"):  # the site's words: the roster, a season
            self.assertIsNone(re.search(rf">[^<]*\b{word}\b[^<]*<", html.split("<body>")[1].split('<article class="day"')[0], re.I), word)

    def test_the_agents_stories_follow_the_days(self) -> None:
        html = self.page()
        aid = self.winner["agent_id"]
        at = html.index(f'<article class="agent" id="story-{aid}">')
        self.assertGreater(at, html.index(f'id="day-{len(days(self.report))}"'))
        self.assertIn("It won by keeping &lt;its&gt; word.", html)
        self.assertIn("<ol><li>First.</li><li>Then.</li></ol>", html)
        self.assertIn("Written by Writer One", html)
        self.assertIn('href="#agents"', html)
        bare = narrative_page.render({**self.report, "scenes": self.scenes}, self.season_dir / "season.db", label="Season 1")
        self.assertNotIn('id="agents"', bare)
        self.assertNotIn('href="#agents"', bare)

    def test_once_the_season_is_over_the_page_is_public_with_the_daily_pages_rule(self) -> None:
        kwargs = dict(label="Season 1", private=False, site=SITE, path="/results", current="/results")
        visitor = narrative_page.render(self.full_report(), self.season_dir / "season.db", reader=False, notice="Check the address.", **kwargs)
        reader = narrative_page.render(self.full_report(), self.season_dir / "season.db", reader=True, **kwargs)
        for html in (visitor, reader):
            self.assertIn(f'<link rel="canonical" href="{SITE}/results">', html)
            self.assertNotIn("noindex", html)
            self.assertNotIn("password", html.split("</style>")[1].lower())
            self.assertIn(f'src="/report/{self.season}/share/scene-roster.jpg?v=k0"', html)  # the season's own pictures
            self.assertNotIn("/narrative/share/", html)
            self.assertIn(f'property="og:image" content="{SITE}/report/{self.season}/share/scene-roster.jpg?v=k0"', html)
            self.assertIn(f'href="/report/{self.season}">The full report</a>', html)
            self.assertIn('<a href="/results" aria-current="page">', html)
            self.assertNotIn("<script", html)
        # a visitor reads the open chapters; the rest waits behind one form
        self.assertIn('id="day-1-state"', visitor)
        self.assertNotIn('id="day-1-council"', visitor)
        self.assertIn('<a href="#join">Free with your email</a>', visitor)
        self.assertEqual(visitor.count('action="/api/subscribe"'), 1)
        self.assertIn('name="next" value="/results"', visitor)
        self.assertIn("Check the address.", visitor)
        self.assertRegex("/results", api._RETURN_PATH)
        self.assertRegex(f"/report/{self.season}/narrative", api._RETURN_PATH)
        self.assertIsNone(api._RETURN_PATH.fullmatch("/results/evil"))
        # a reader has every chapter and no form
        self.assertIn('id="day-1-council"', reader)
        self.assertNotIn('action="/api/subscribe"', reader)
        self.assertNotIn('href="#join"', reader)

    def test_a_report_with_no_day_has_no_page(self) -> None:
        self.assertIsNone(narrative_page.render({"season": {"season_id": "s1"}, "rounds": []}, None, label="Season 1"))

    def test_the_form_says_nothing_of_the_season(self) -> None:
        html = narrative_page.render_gate(self.season, label="Season 1", notice="That is <not> the password.")
        self.assertIn(f'<form method="post" action="/report/{self.season}/narrative">', html)
        self.assertIn('type="password" name="password"', html)
        self.assertIn("That is &lt;not&gt; the password.", html)
        self.assertNotIn("<script", html)
        # a browser posts a form with "Origin: null" under no-referrer, and the form is then refused
        self.assertNotIn("no-referrer", html)
        self.assertIn('name="referrer" content="same-origin"', html)
        for model in self.report["models"]:
            self.assertNotIn(model["model"], html)
        self.assertNotIn("<img", html)


class RouteTest(SeasonCase):
    def setUp(self) -> None:
        super().setUp()
        api._pass_hits.clear()
        api._pass_wrong.clear()
        page_password.set_password(self.season, WORD)
        share = self.season_dir / "share"
        share.mkdir(exist_ok=True)
        (share / "scene-roster.jpg").write_bytes(b"\xff\xd8picture")
        for target, value in (("backend.airing.record", {"status": "airing", "label": "Season 1"}), ("backend.airing.full_dir", self.season_dir)):
            p = patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def cookie(self) -> str:
        return page_password.cookie_for(self.season)[0]

    def post(self, password: str, **kwargs):
        return asyncio.run(api.season_narrative_unlock(self.season, form(password, **kwargs)))

    def test_a_season_with_no_password_has_no_page(self) -> None:
        page_password.clear(self.season)
        self.assertEqual(api.season_narrative_page(self.season, request()).status_code, 404)
        self.assertEqual(self.post(WORD).status_code, 404)
        self.assertEqual(api.season_narrative_page("../etc", request()).status_code, 404)

    def test_without_the_cookie_a_visitor_gets_the_form_and_nothing_of_the_season(self) -> None:
        for req in (request(), request(cookie="v1.99999999999.forged")):
            response = api.season_narrative_page(self.season, req)
            body = response.body.decode()
            self.assertEqual(response.status_code, 200)
            self.assertIn('type="password"', body)
            self.assertNotIn('class="day"', body)
            self.assertNotIn(self.winner["model"], body)
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            self.assertEqual(response.headers["referrer-policy"], "same-origin")
            self.assertIn("noindex", response.headers["x-robots-tag"])

    def test_a_wrong_password_is_refused_and_counted(self) -> None:
        response = self.post("not-the-word")
        self.assertEqual(response.status_code, 401)
        self.assertIn("That is not the password.", response.body.decode())
        self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(len(api._pass_wrong), 1)

    def test_the_right_password_buys_a_cookie_for_this_page_only(self) -> None:
        response = self.post(WORD)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], f"/report/{self.season}/narrative")
        cookie = response.headers["set-cookie"]
        for part in ("HttpOnly", "Secure", "SameSite=lax", f"Path=/report/{self.season}/narrative", f"Max-Age={page_password.LASTS_S}"):
            self.assertIn(part, cookie)
        value = re.match(rf"{page_password.COOKIE}=([^;]+)", cookie).group(1)
        self.assertTrue(page_password.cookie_opens(self.season, value))
        self.assertEqual(api._pass_wrong, [])

    def test_the_cookie_opens_the_page_and_its_pictures(self) -> None:
        response = api.season_narrative_page(self.season, request(cookie=self.cookie()))
        body = response.body.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn('<article class="day" id="day-1">', body)
        self.assertIn("days that are not out yet", body)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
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

    def test_once_the_season_is_over_no_password_is_asked_and_results_is_this_page(self) -> None:
        over = {"status": "complete", "label": "Season 1", "season": self.season}
        state = {"airing": {"season": self.season, "complete": True}, "days": []}
        with patch("backend.airing.record", return_value=over), patch.object(api, "_report_season_dir", return_value=self.season_dir), \
                patch.object(api, "_airing_state", return_value=state):
            page_password.clear(self.season)  # with or without a password set
            for response, address in ((api.season_narrative_page(self.season, request()), f"/report/{self.season}/narrative"),
                                      (api.results_page(request()), "/results")):
                body = response.body.decode()
                self.assertEqual(response.status_code, 200)
                self.assertIn('<article class="day" id="day-1">', body)
                self.assertIn(f'<link rel="canonical" href="{SITE}{address}">', body)
                self.assertNotIn('type="password"', body)
                self.assertNotIn('id="day-1-council"', body)  # no email: the open chapters only
                self.assertIn(f'name="next" value="{address}"', body)
                self.assertEqual(response.headers["cache-control"], "private, no-store")
                self.assertNotIn("x-robots-tag", response.headers)
            with patch.object(api, "_reader", return_value={"id": 1}):
                self.assertIn('id="day-1-council"', api.results_page(request()).body.decode())
            sent = self.post(WORD)
            self.assertEqual((sent.status_code, sent.headers["location"]), (303, f"/report/{self.season}/narrative"))
            self.assertNotIn("set-cookie", sent.headers)

    def test_on_air_results_stays_the_day_by_day_list(self) -> None:
        state = {"airing": {"season": self.season, "label": "Season 1", "complete": False, "episodes": 10, "cast": []}, "days": []}
        with patch.object(api, "_airing_state", return_value=state), patch.object(api, "_narrative_public") as whole:
            response = api.results_page(request())
            whole.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('<article class="day"', response.body.decode())

    def test_results_still_answers_when_the_whole_season_page_fails(self) -> None:
        state = {"airing": {"season": self.season, "label": "Season 1", "complete": True, "episodes": 10, "cast": []}, "days": []}
        with patch.object(api, "_airing_state", return_value=state), patch.object(api, "_narrative_public", side_effect=RuntimeError("boom")), \
                patch("builtins.print"):
            response = api.results_page(request())
        self.assertEqual(response.status_code, 200)
        self.assertIn("The season is over", response.body.decode())

    def test_off_air_the_public_rules_choose_the_folder(self) -> None:
        with patch("backend.airing.record", return_value=None):  # a season that was never aired day by day
            with patch.object(api, "_report_season_dir", return_value=self.season_dir) as chosen:
                self.assertEqual(api._narrative_dir(self.season), self.season_dir)
                chosen.assert_called_once_with(self.season, None)


if __name__ == "__main__":
    unittest.main()
