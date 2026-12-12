"""The public report: an aired season read by anyone with no email, cookie or
key; and the optional sign-up, confirm and unsubscribe, and the emails (no
network anywhere)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

from backend import airing, api, episode_mail, live_season, mailer, season_teaser, season_visibility, subscribers
from backend.season_report import build_season_report
from backend.tests.report_fixtures import copy_season
from backend.tests.test_story_pages import _report as story_report

SITE = "https://agentsurvivor.com"


def request(method: str = "GET", *, headers: dict[str, str] | None = None, body: bytes = b"", query: str = "") -> Request:
    pairs = dict(headers or {})
    scope = {"type": "http", "method": method, "path": "/", "query_string": query.encode(), "scheme": "https",
             "headers": [(k.lower().encode(), v.encode()) for k, v in pairs.items()], "client": ("203.0.113.9", 4321), "server": ("agentsurvivor.com", 443)}

    async def receive() -> dict:
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def visit(path: str, query: str = "") -> tuple[int, dict[str, str], bytes]:
    """A GET through the app itself, as a stranger sends it: no cookie, no key, nothing."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "path": path, "raw_path": path.encode(),
             "root_path": "", "query_string": query.encode(), "scheme": "https", "headers": [(b"host", b"agentsurvivor.com")],
             "client": ("203.0.113.9", 4321), "server": ("agentsurvivor.com", 443)}
    sent: list[dict] = []
    asked = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive() -> dict:
        if asked:
            return asked.pop()
        await asyncio.sleep(3600)  # a browser that stays on the line
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    asyncio.run(api.app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], {k.decode().lower(): v.decode() for k, v in start["headers"]}, body


def form(fields: dict[str, str], **kwargs) -> Request:
    from urllib.parse import urlencode

    return request("POST", headers={"content-type": "application/x-www-form-urlencoded", "origin": SITE, **kwargs.pop("headers", {})},
                   body=urlencode(fields).encode(), **kwargs)


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.mail_env = self.root / "mail.env"
        env = patch.dict(os.environ, {
            "SURVIVOR_SUBSCRIBERS_DB": str(self.root / "subscribers.db"), "SURVIVOR_ACCESS_KEY_FILE": str(self.root / "access-key"),
            "SURVIVOR_MAIL_ENV_FILE": str(self.mail_env), "SURVIVOR_AIRING_DIR": str(self.root / "vault"), "SURVIVOR_AIRING": "1",
            "SURVIVOR_PUBLIC_URL": SITE,
        })
        env.start()
        self.addCleanup(env.stop)
        api._signup_hits.clear()

    def mail_on(self) -> None:
        self.mail_env.write_text("MAIL_ON=1\nRESEND_API_KEY=re_test\nMAIL_FROM=Agent Survivor <rounds@agentsurvivor.com>\n"
                                 "MAIL_REPLY_TO=d@kurult.ai\nMAIL_POSTAL=PO Box 1, Raleigh NC\nRESEND_WEBHOOK_SECRET=whsec_" + base64.b64encode(b"k" * 24).decode() + "\n")


class SubscribersTest(StoreCase):
    def test_addresses(self) -> None:
        for good in ("a@b.co", "First.Last+tag@sub.example.org"):
            self.assertTrue(subscribers.valid(subscribers.normalize(good)))
        for bad in ("", "a@b", "a b@c.de", "@b.co", "a@.co", "a@b..co", "x" * 70 + "@b.co", "a@b.co\nBcc: x@y.z"):
            self.assertFalse(subscribers.valid(subscribers.normalize(bad)), bad)

    def test_the_store_is_private_and_one_row_per_address(self) -> None:
        one = subscribers.subscribe(" Reader@Example.com ", source="report/x", ip="198.51.100.7")
        two = subscribers.subscribe("reader@example.com")
        self.assertEqual(one["id"], two["id"])
        self.assertEqual(one["status"], "pending")
        self.assertEqual(oct(subscribers.db_path().stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct(subscribers.key_path().stat().st_mode & 0o777), "0o600")
        self.assertNotIn("198.51.100.7", one["ip_hash"])
        self.assertNotEqual(one["access_token"], one["unsub_token"])

    def test_statuses(self) -> None:
        sub = subscribers.subscribe("reader@example.com")
        self.assertEqual(subscribers.mailable(), [])
        self.assertTrue(subscribers.confirm(sub["id"]))
        self.assertEqual([s["email"] for s in subscribers.mailable()], ["reader@example.com"])
        subscribers.unsubscribe(sub["id"])
        self.assertEqual(subscribers.mailable(), [])
        self.assertFalse(subscribers.confirm(sub["id"]))  # only a pending address is confirmed
        self.assertEqual(subscribers.subscribe("reader@example.com")["status"], "pending")  # asking again starts over
        subscribers.mark("reader@example.com", "complained")
        self.assertEqual(subscribers.subscribe("reader@example.com")["status"], "complained")
        self.assertTrue(subscribers.remove("reader@example.com"))
        self.assertIsNone(subscribers.by_email("reader@example.com"))

    def test_confirmation_limits_and_repeat_safe_sends(self) -> None:
        sub = subscribers.subscribe("reader@example.com")
        self.assertTrue(subscribers.may_send_confirmation(sub, now=5000.0))
        subscribers.note_confirmation_sent(sub["id"], now=5000.0)
        sub = subscribers.get(sub["id"])
        self.assertFalse(subscribers.may_send_confirmation(sub, now=5000.0 + 60))
        self.assertTrue(subscribers.may_send_confirmation(sub, now=5000.0 + 700))
        for step in (1, 2):
            subscribers.note_confirmation_sent(sub["id"], now=5000.0 + 700 * step)
        self.assertFalse(subscribers.may_send_confirmation(subscribers.get(sub["id"]), now=5000.0 + 2500))  # three in a day
        self.assertTrue(subscribers.claim_send(sub["id"], "episode", "s", 1))
        self.assertFalse(subscribers.claim_send(sub["id"], "episode", "s", 1))
        subscribers.settle_send(sub["id"], "episode", "s", 1, ok=False)
        self.assertTrue(subscribers.claim_send(sub["id"], "episode", "s", 1))  # a failed send may be tried again
        subscribers.settle_send(sub["id"], "episode", "s", 1, ok=True, provider_id="id-1")
        self.assertFalse(subscribers.claim_send(sub["id"], "episode", "s", 1))


class MailerTest(StoreCase):
    def test_off_until_switched_on_with_everything_set(self) -> None:
        self.assertEqual(mailer.send("a@b.co", "s", "<p>h</p>", "t"), {"ok": False, "off": True})
        self.mail_env.write_text("MAIL_ON=1\nRESEND_API_KEY=re_test\nMAIL_FROM=x@agentsurvivor.com\n")  # no postal address
        self.assertFalse(mailer.enabled())
        self.mail_on()
        self.assertTrue(mailer.enabled())
        self.assertNotIn("RESEND_API_KEY", os.environ)

    def test_a_send_names_itself_and_retries_only_what_can_pass(self) -> None:
        self.mail_on()
        calls: list[tuple] = []

        def flaky(payload, key, idem):
            calls.append((payload, key, idem))
            return (500, {"message": "try later"}) if len(calls) == 1 else (200, {"id": "em_1"})

        out = mailer.send("a@b.co", "Hello", "<p>h</p>", "t", idempotency_key="episode/s/1/7", headers={"List-Unsubscribe": "<u>"}, post=flaky, sleep=lambda s: None)
        self.assertEqual(out, {"ok": True, "id": "em_1"})
        payload, key, idem = calls[-1]
        self.assertEqual((key, idem, payload["to"], payload["reply_to"]), ("re_test", "episode/s/1/7", ["a@b.co"], "d@kurult.ai"))
        self.assertEqual(payload["headers"], {"List-Unsubscribe": "<u>"})
        self.assertTrue(payload["text"] and payload["html"])
        calls.clear()
        refused = mailer.send("a@b.co", "Hello", "h", "t", post=lambda *a: (calls.append(a) or (422, {"message": "bad address"})), sleep=lambda s: None)
        self.assertFalse(refused["ok"])
        self.assertEqual(len(calls), 1)

    def test_webhook_signature(self) -> None:
        self.mail_on()
        secret = mailer.config()["RESEND_WEBHOOK_SECRET"]
        raw = json.dumps({"type": "email.bounced", "data": {"to": ["gone@example.com"]}}).encode()
        stamp = str(int(time.time()))
        sig = base64.b64encode(hmac.new(base64.b64decode(secret.split("_", 1)[1]), f"msg_1.{stamp}.".encode() + raw, hashlib.sha256).digest()).decode()
        good = {"svix-id": "msg_1", "svix-timestamp": stamp, "svix-signature": f"v1,{sig}"}
        self.assertTrue(mailer.verify_webhook(raw, good))
        self.assertFalse(mailer.verify_webhook(raw + b" ", good))
        self.assertFalse(mailer.verify_webhook(raw, {**good, "svix-signature": "v1,AAAA"}))
        self.assertFalse(mailer.verify_webhook(raw, good, now=time.time() + 3600))
        self.assertFalse(mailer.verify_webhook(raw, {}))
        subscribers.subscribe("gone@example.com")
        out = asyncio.run(api.api_mail_webhook(request("POST", headers=good, body=raw)))
        self.assertEqual(out, {"ok": True})
        self.assertEqual(subscribers.by_email("gone@example.com")["status"], "bounced")
        self.assertEqual(asyncio.run(api.api_mail_webhook(request("POST", headers=good, body=raw))), {"ok": True, "repeat": True})
        with self.assertRaises(HTTPException):
            asyncio.run(api.api_mail_webhook(request("POST", headers={**good, "svix-signature": "v1,AAAA"}, body=raw)))


class AiringCase(StoreCase):
    def setUp(self) -> None:
        super().setUp()
        self.season_dir = copy_season(self.root)
        self.seasons = self.season_dir.parent
        self.sid = self.season_dir.name
        (self.season_dir / "scorecard.json").write_text(json.dumps({"finished": True, "roster": "cheap_recent_openrouter"}))
        for target, name, value in ((live_season, "SEASONS_DIR", self.seasons), (season_visibility, "PURGE_TOKEN_FILE", self.root / "no-token")):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.full = build_season_report(self.season_dir)
        self.rec = airing.plan(self.sid, start_date="2026-12-02", label="Season 1", cards=False)

    def release_all(self) -> None:
        for episode in self.rec["episodes"]:
            airing.release(self.sid, episode["episode"], purge=False)


class CompleteSeasonTest(AiringCase):
    """A season whose airing is complete: all of it, for anyone."""

    def setUp(self) -> None:
        super().setUp()
        self.release_all()
        self.assertEqual(airing.record(self.sid)["status"], "complete")
        intro = [{"type": "p", "spans": [{"text": "It kept its word.", "bold": True}]}]
        sections = [{"title": "The game it played", "blocks": [{"type": "p", "spans": [{"text": "It waited."}]}]}]
        story = {"writer": "anthropic/Writer One", "intro": intro, "sections": sections}
        self.winner = next(m for m in self.full["models"] if m["is_winner"])
        p = patch("backend.agent_stories.for_report", return_value={self.winner["agent_id"]: story})
        p.start()
        self.addCleanup(p.stop)

    def page(self, path: str) -> str:
        status, headers, body = visit(path)
        self.assertEqual(status, 200, path)
        self.assertEqual(headers["cache-control"], "no-cache", path)
        self.assertNotIn("vary", headers, path)
        self.assertNotIn("set-cookie", headers, path)
        self.assertIn("default-src 'none'", headers["content-security-policy"], path)
        html = body.decode()
        for words in ("Give your email", "free with your email", "read with an email", "need a password", 'type="password"'):
            self.assertNotIn(words, html, path)
        return html

    def test_the_report_page_is_the_whole_report(self) -> None:
        for path in (f"/report/{self.sid}", "/report"):
            html = self.page(path)
            self.assertIn('id="report-data"', html, path)
            data = json.loads(html.split('<script id="report-data" type="application/json">', 1)[1].split("</script>", 1)[0])
            self.assertEqual(data["season"]["winner"], self.full["season"]["winner"])
            self.assertEqual(len(data["rounds"]), len(self.full["rounds"]))

    def test_every_day_page_has_every_chapter(self) -> None:
        from backend import episode_story
        from backend.episode_text import days

        report = build_season_report(self.seasons / self.sid)
        released = days(report)
        self.assertEqual(len(released), len(self.rec["episodes"]))
        for item in released:
            story = episode_story.build(report, item["day"], self.seasons / self.sid / "season.db")
            for path in (f"/report/{self.sid}/day/{item['day']}", f"/report/{self.sid}/narrative/day/{item['day']}"):
                html = self.page(path)
                for chapter in story["chapters"]:
                    self.assertIn(f'id="{chapter["id"]}"', html, (path, chapter["id"]))
                # the sign-up is offered under the day, and nothing waits behind it
                self.assertEqual(html.count('action="/api/subscribe"'), 1, path)
                self.assertIn("Hear when the next season starts.", html, path)
                self.assertGreater(html.index('action="/api/subscribe"'), html.rindex('class="ch"'), path)

    def test_the_narrative_results_and_story_pages_are_open(self) -> None:
        self.assertIn(f'href="/report/{self.sid}/narrative/day/1"', self.page(f"/report/{self.sid}/narrative"))
        self.assertIn(f'href="/report/{self.sid}/narrative/day/1"', self.page("/results"))
        self.assertIn("It kept its word.", self.page(f"/report/{self.sid}/narrative/agents"))
        self.assertIn("It kept its word.", self.page(f"/report/{self.sid}/stories"))
        # one agent's own page, which takes a season's numbered agent ids (the test season names its agents)
        with patch("backend.season_report.cached_season_report", return_value=story_report()):
            self.assertIn("It kept its word.", self.page(f"/report/{self.sid}/stories/agent-02"))

    def test_the_data_the_pages_fetch_is_open(self) -> None:
        for path in ("/api/live-season/report", f"/api/live-season/report/{self.sid}"):
            status, _, body = visit(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(json.loads(body)["season"]["winner"], self.full["season"]["winner"])
        status, _, body = visit(f"/api/live-season/narrative/{self.sid}")
        self.assertEqual((status, json.loads(body)["ok"]), (200, True))
        status, _, body = visit("/api/live-season/feed", f"season={self.sid}")
        self.assertTrue(json.loads(body)["events"])
        status, headers, body = visit("/api/airing")
        self.assertEqual((status, headers["cache-control"], json.loads(body)["airing"]["complete"]), (200, "no-cache", True))
        self.assertNotIn("vary", headers)
        for name in ("report.json", "season.db"):
            if (self.seasons / self.sid / name).is_file():
                status, _, body = visit(f"/report/{self.sid}/data/{name}")
                self.assertEqual(status, 200, name)
                self.assertTrue(body)


class SeasonOnAirTest(AiringCase):
    def test_before_the_first_release_the_page_is_the_premiere(self) -> None:
        for page in (api.season_report_page(self.sid, request=request()), api.season_report_latest_page(request())):
            html = page.body.decode()
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.headers["cache-control"], "no-cache")
            self.assertEqual(page.headers["content-security-policy"], season_teaser.TEASER_CSP)
            self.assertIn("Season 1 starts Wednesday 2 December at 12:00 ET", html)
            self.assertIn('action="/api/subscribe"', html)
            self.assertNotIn("<script", html)
            # the site's words: follow the season, the roster; never a show or a cast (Danny, 2026-12-01)
            self.assertIn('<button type="submit">Follow Season 1</button>', html)
            self.assertIn("<h2>Follow Season 1</h2>", html)
            self.assertIn("<h2>The roster</h2>", html)
            text = re.sub(r"<[^>]+>", " ", html.split("<body>")[1])
            self.assertIsNone(re.search(r"\b(show|cast)\b", text, re.I))
            # the roster, and nothing about how anyone did
            for model in self.full["models"]:
                self.assertIn(model["model"], html)
            self.assertNotIn("voted out", html)
            self.assertNotIn("out on day", html)
        with self.assertRaises(HTTPException):
            api.api_live_season_report(self.sid, None)

    def test_the_released_rounds_are_open_and_the_rest_are_not_there(self) -> None:
        airing.release(self.sid, 2, purge=False)
        status, headers, body = visit(f"/report/{self.sid}")
        self.assertEqual((status, headers["cache-control"]), (200, "no-cache"))
        self.assertIn('id="report-data"', body.decode())
        self.assertIn("form-action 'none'", headers["content-security-policy"])  # the report's own policy is not loosened
        data = json.loads(visit(f"/api/live-season/report/{self.sid}")[2])
        self.assertEqual(data["airing"]["episode"], 2)
        self.assertEqual(len([r for r in data["rounds"] if r["eliminated_id"]]), 2)
        self.assertIsNone(data["season"]["winner"])
        self.assertTrue(json.loads(visit("/api/live-season/feed", f"season={self.sid}")[2])["ok"])
        self.assertEqual(visit(f"/api/live-season/narrative/{self.sid}")[0], 200)
        # what tells the ending stays shut until the finale: the whole-season pages and the stories
        for path in (f"/report/{self.sid}/narrative", f"/report/{self.sid}/narrative/day/3", f"/report/{self.sid}/stories"):
            self.assertEqual(visit(path)[0], 404, path)

    def test_each_released_day_has_its_own_page(self) -> None:
        airing.release(self.sid, 2, purge=False)
        public = api.season_report_day_page(self.sid, 1, request=request())
        day1 = public.body.decode()
        first = self.full["rounds"][0]
        self.assertIn(f"Day 1 of {len(self.rec['episodes'])}", day1)
        self.assertIn(self.full["names"][first["eliminated_id"]], day1)
        self.assertIn(f'href="{SITE}/report/{self.sid}/day/1"', day1)
        self.assertNotIn("<script", day1)
        self.assertEqual(public.headers["cache-control"], "no-cache")
        self.assertNotIn("vary", public.headers)
        again = api.season_report_day_page(self.sid, 1, request=request(headers={"if-none-match": public.headers["etag"]}))
        self.assertEqual(again.status_code, 304)
        # every chapter, the votes and their reasons; then the optional box
        self.assertIn('id="state"', day1)
        self.assertIn('class="ballots"', day1)
        reasons = [v["reason"] for v in first["votes"] if len(v.get("reason") or "") > 30]
        if reasons:
            self.assertIn(reasons[0][:40].replace("'", "&#x27;").replace('"', "&quot;"), day1)
        self.assertIn("Get each day by email.", day1)
        self.assertEqual(day1.count('action="/api/subscribe"'), 1)
        # the operator's key opens a day not yet released; nobody else can
        private = api.season_report_day_page(self.sid, 3, self.rec["key"], request())
        self.assertIn(f"Day 3 of {len(self.rec['episodes'])}", private.body.decode())
        self.assertEqual(private.headers["cache-control"], "private, no-store")
        ahead = api.season_report_day_page(self.sid, 3, request=request())
        self.assertEqual((ahead.status_code, ahead.headers["location"]), (303, f"/report/{self.sid}"))
        self.assertEqual(api.season_report_day_page("20990101-000000-none", 1, request=request()).status_code, 404)

    def test_the_key_opens_the_rounds_not_yet_released(self) -> None:
        airing.release(self.sid, 1, purge=False)
        key = self.rec["key"]
        whole = api.api_live_season_report(self.sid, key)
        self.assertTrue(whole["season"]["winner"])
        day2 = api.api_live_season_report(self.sid, key + "-ep02")
        self.assertIsNone(day2["season"]["winner"])
        self.assertEqual(day2["airing"]["episode"], 2)
        page = api.season_report_page(self.sid, key, request=request())
        self.assertIn("report-data", page.body.decode())
        self.assertEqual(page.headers.get("x-robots-tag"), "noindex")
        # a key that is not ours is as good as none
        self.assertIsNone(api.api_live_season_report(self.sid, "not-the-key-at-all")["season"]["winner"])

    def test_the_status_route_gives_no_hidden_result(self) -> None:
        import shutil

        # a scorecard names its season by start time; the folder name begins with it
        stamp = "20261126-101010"
        other = self.seasons / f"{stamp}-cheap_recent_openrouter"
        shutil.copytree(airing.vault_root() / self.sid / "full" / self.sid, other)
        (other / "airing.json").unlink(missing_ok=True)
        card = {"ok": True, "season_id": stamp, "game": {"winner": "Someone"}}
        (self.seasons / "runner_status.json").write_text(json.dumps({"status": "done", "report": card}))
        with patch.object(api, "_detached_runner_alive", return_value=False), patch.object(api, "_paused_season", return_value=None):
            self.assertEqual(api.api_live_season_status()["report"]["game"]["winner"], "Someone")  # a public season: as before
            season_visibility.set_state(other, "unlisted")
            key = season_visibility.ensure(other)["token"]
            self.assertIsNone(api.api_live_season_status()["report"])  # hidden from everyone else
            self.assertIsNone(api.api_live_season_status("some-other-key-0000")["report"])
            mine = api.api_live_season_status(key)["report"]  # the visitor who started it, with its key
            self.assertEqual((mine["game"]["winner"], mine["report_url"]), ("Someone", f"/report/{other.name}?k={key}"))
            self.assertEqual(api.api_live_season_feed(k=key, request=request())["season_id"], other.name)
            self.assertIsNone(api.api_live_season_feed(request=request())["season_id"])
            # a season on air never gives its result through the flag either
            aired = {"ok": True, "season_id": "-".join(self.sid.split("-")[:2]), "report_url": f"/report/{self.sid}", "game": {"winner": "X"}}
            (self.seasons / "runner_status.json").write_text(json.dumps({"status": "done", "report": aired}))
            airing.release(self.sid, 1, purge=False)
            self.assertIsNone(api.api_live_season_status()["report"])

    def test_a_season_started_from_the_button_is_private(self) -> None:
        folder = self.seasons / "20261127-090909-lab_mix_openrouter"
        folder.mkdir()
        with patch.dict(os.environ, {"SURVIVOR_SEASON_KEY": ""}):
            self.assertFalse(live_season.mark_private(folder))  # an operator's season: public as before
        self.assertEqual(season_visibility.ensure(folder)["state"], "public")
        with patch.dict(os.environ, {"SURVIVOR_SEASON_KEY": "k" * 24}):
            self.assertTrue(live_season.mark_private(folder))
        record = season_visibility.ensure(folder)
        self.assertEqual((record["state"], record["token"]), ("unlisted", "k" * 24))
        self.assertFalse(season_visibility.listed(folder))

    def test_the_airing_facts_for_the_home_page(self) -> None:
        body = json.loads(api.api_airing().body)
        self.assertEqual((body["airing"]["episode"], body["days"]), (0, []))
        self.assertNotIn("agent_id", json.dumps(body))
        airing.release(self.sid, 1, purge=False)
        body = json.loads(api.api_airing().body)
        self.assertEqual((body["airing"]["episode"], len(body["days"])), (1, 1))
        self.assertEqual(body["days"][0]["url"], f"/report/{self.sid}/day/1")
        self.assertEqual(len(body["airing"]["schedule"]), len(self.rec["episodes"]))
        gone = [c for c in body["airing"]["cast"] if c["out_day"]]
        self.assertEqual([(c["name"], c["out_day"]) for c in gone], [(self.full["names"][self.full["rounds"][0]["eliminated_id"]], 1)])
        self.assertTrue(all(c["tie"].startswith("#") for c in body["airing"]["cast"]))
        self.assertNotIn(str(self.full["season"]["winner"]) + " wins", json.dumps(body))

    def test_a_season_never_planned_is_open_too(self) -> None:
        other = self.root / "seasons" / "20261125-000000-cheap_recent_openrouter"
        import shutil

        shutil.copytree(airing.vault_root() / self.sid / "full" / self.sid, other)
        (other / "airing.json").unlink(missing_ok=True)
        page = api.season_report_page(other.name, request=request())
        self.assertIn("report-data", page.body.decode())
        self.assertEqual(page.headers["cache-control"], "no-cache")


class SignUpTest(AiringCase):
    """The optional sign-up: it gets each round by email and opens nothing."""

    def setUp(self) -> None:
        super().setUp()
        self.mail_on()  # the sign-up as it works once mail is on; the mail-off case turns it off itself

    def post(self, fields: dict[str, str], **kwargs):
        return asyncio.run(api.api_subscribe(form(fields, **kwargs)))

    def test_with_mail_off_a_sign_up_is_promised_no_email(self) -> None:
        self.mail_env.write_text("MAIL_ON=0\n")
        answer = self.post({"email": "early@example.com", "next": f"/report/{self.sid}", "website": ""})
        self.assertEqual((answer.status_code, answer.headers["location"]), (303, f"/report/{self.sid}?welcome=2"))
        self.assertNotIn("set-cookie", answer.headers)
        html = api.season_report_page(self.sid, request=request(query="welcome=2")).body.decode()
        self.assertIn("<h2>You are on the list.</h2>", html)
        self.assertNotIn('name="email"', html)
        self.assertNotIn("inbox", html)
        # a visitor who has not signed up still gets the form
        self.assertIn('name="email"', api.season_report_page(self.sid, request=request()).body.decode())

    def test_with_mail_on_the_page_says_to_confirm(self) -> None:
        self.post({"email": "later@example.com", "next": f"/report/{self.sid}", "website": ""})
        html = api.season_report_page(self.sid, request=request(query="welcome=1")).body.decode()
        self.assertIn("<h2>You are on the list.</h2>", html)
        self.assertIn("Check your inbox to confirm your address", html)

    def test_a_sign_up_is_stored_and_sets_no_cookie(self) -> None:
        answer = self.post({"email": "New.Reader@Example.com", "next": f"/report/{self.sid}", "website": ""})
        self.assertEqual((answer.status_code, answer.headers["location"]), (303, f"/report/{self.sid}?welcome=1"))
        self.assertNotIn("set-cookie", answer.headers)
        sub = subscribers.by_email("new.reader@example.com")
        self.assertEqual((sub["status"], sub["source"]), ("pending", f"/report/{self.sid}"))
        self.assertEqual(sub["consent"], subscribers.CONSENT_VERSION)

    def test_a_sign_up_on_a_day_page_comes_back_to_its_box(self) -> None:
        airing.release(self.sid, 1, purge=False)
        day = f"/report/{self.sid}/day/1"
        page = api.season_report_day_page(self.sid, 1, request=request()).body.decode()
        self.assertIn(f'name="next" value="{day}"', page)
        answer = self.post({"email": "day.reader@example.com", "next": day, "website": ""})
        self.assertEqual((answer.status_code, answer.headers["location"]), (303, f"{day}?welcome=1#follow"))
        html = api.season_report_day_page(self.sid, 1, request=request(query="welcome=1")).body.decode()
        self.assertIn('<section class="panel" id="follow" role="status">', html)
        self.assertIn("Check your inbox to confirm your address", html)
        self.assertNotIn('name="email"', html)
        # a refused address goes back to the form, which says why
        self.assertEqual(self.post({"email": "nope", "next": day}).headers["location"], f"{day}?e=email#follow")
        self.assertIn("does not look like an email", api.season_report_day_page(self.sid, 1, request=request(query="e=email")).body.decode())
        # the confirmation's button names the season on air
        mail = episode_mail.confirmation(subscribers.by_email("day.reader@example.com"))
        self.assertIn(f"Follow {airing.record(self.sid)['label']}", mail["html"])

    def test_the_box_of_a_finished_season_comes_back_to_the_page_it_was_on(self) -> None:
        for path in ("/results", f"/report/{self.sid}/narrative", f"/report/{self.sid}/narrative/day/3"):
            api._signup_hits.clear()
            self.assertEqual(self.post({"email": "w@example.com", "next": path}).headers["location"], f"{path}?welcome=1#follow")

    def test_what_is_refused(self) -> None:
        bad = self.post({"email": "not-an-address", "next": f"/report/{self.sid}"})
        self.assertEqual(bad.headers["location"], f"/report/{self.sid}?e=email")
        self.assertIn("does not look like an email", api.season_report_page(self.sid, request=request(query="e=email")).body.decode())
        # a program that fills the hidden field is told nothing and stored nowhere
        bot = self.post({"email": "bot@example.com", "website": "http://spam.example"})
        self.assertEqual(bot.status_code, 303)
        self.assertIsNone(subscribers.by_email("bot@example.com"))
        # a form posted from another site
        self.post({"email": "x@example.com"}, headers={"origin": "https://evil.example"})
        self.assertIsNone(subscribers.by_email("x@example.com"))
        # the way back is one of ours, whatever was asked for
        for target in ("https://evil.example/", "//evil.example", "/report/../../etc", "/api/entries"):
            away = self.post({"email": "y@example.com", "next": target})
            self.assertEqual(away.headers["location"], f"/report/{self.sid}?welcome=1")

    def test_json_sign_up_and_the_rate_limit(self) -> None:
        req = request("POST", headers={"content-type": "application/json", "origin": SITE}, body=json.dumps({"email": "j@example.com"}).encode())
        answer = asyncio.run(api.api_subscribe(req))
        self.assertEqual((answer.status_code, json.loads(answer.body)), (200, {"ok": True}))
        for _ in range(api.SIGNUPS_PER_10_MIN):
            last = self.post({"email": "again@example.com"})
        self.assertTrue(last.headers["location"].endswith("?e=busy"))

    def test_confirm_and_unsubscribe_act_only_on_the_button(self) -> None:
        sub = subscribers.subscribe("reader@example.com")
        page = api.subscribe_confirm_page(sub["access_token"])
        self.assertIn('action="/subscribe/confirm"', page.body.decode())
        self.assertNotIn("show", page.body.decode().split("<body>")[1])
        self.assertEqual(subscribers.get(sub["id"])["status"], "pending")  # opening the link confirms nothing
        done = asyncio.run(api.subscribe_confirm(form({"t": sub["access_token"]})))
        self.assertEqual(done.status_code, 303)
        self.assertEqual(subscribers.get(sub["id"])["status"], "confirmed")
        self.assertEqual(api.subscribe_confirm_page("no-such-token-no-such-token").status_code, 404)
        # the confirmation token does not unsubscribe, and opening the link does not either
        self.assertEqual(api.unsubscribe_page(sub["access_token"]).status_code, 404)
        self.assertIn("Stop the emails?", api.unsubscribe_page(sub["unsub_token"]).body.decode())
        self.assertEqual(subscribers.get(sub["id"])["status"], "confirmed")
        # a mail program's one-click post carries the token in the address
        gone = asyncio.run(api.unsubscribe(request("POST", headers={"content-type": "application/x-www-form-urlencoded"},
                                                   body=b"List-Unsubscribe=One-Click", query=f"t={sub['unsub_token']}")))
        self.assertIn("You are unsubscribed", gone.body.decode())
        self.assertEqual(subscribers.get(sub["id"])["status"], "unsubscribed")

    def test_a_link_in_an_email_already_sent_drops_its_token(self) -> None:
        airing.release(self.sid, 1, purge=False)
        token = subscribers.subscribe("reader@example.com")["access_token"]
        for hop, to in ((api.season_report_page(self.sid, None, token, request()), f"/report/{self.sid}"),
                        (api.season_report_day_page(self.sid, 1, s=token, request=request()), f"/report/{self.sid}/day/1")):
            self.assertEqual((hop.status_code, hop.headers["location"]), (303, to))
            self.assertNotIn("set-cookie", hop.headers)


class EpisodeMailTest(AiringCase):
    def test_the_daily_email_teases_the_released_round_and_does_not_say_who_left(self) -> None:
        self.mail_on()
        airing.release(self.sid, 1, purge=False)
        folder = self.seasons / self.sid
        report = build_season_report(folder)
        sub = subscribers.subscribe("reader@example.com")
        mail = episode_mail.episode(report, sub, db=folder / "season.db")
        first = self.full["rounds"][0]
        gone = next(m for m in self.full["models"] if m["agent_id"] == first["eliminated_id"])
        self.assertTrue(mail["subject"].startswith("Season 1, Day 1: "))
        for part in (mail["subject"], mail["text"], mail["html"]):  # the result is on the page, not in the inbox
            self.assertNotIn(gone["model"], part)
            self.assertNotIn(self.full["rounds"][0].get("tally_text") or "no tally text", part)
        self.assertIn("Who goes home?", mail["text"])
        self.assertIn("See who goes home", mail["text"])
        # the button opens that day's page, and carries nothing about who got the email
        self.assertIn(f"{SITE}/report/{self.sid}/day/1\n", mail["text"])
        self.assertIn(f'href="{SITE}/report/{self.sid}/day/1"', mail["html"])
        self.assertNotIn(sub["access_token"], mail["text"] + mail["html"])
        self.assertNotIn("<img", mail["html"])  # a round's picture shows who left
        self.assertIn(f"{SITE}/unsubscribe?t={sub['unsub_token']}", mail["text"])
        self.assertIn("PO Box 1, Raleigh NC", mail["text"])
        self.assertIn("PO Box 1, Raleigh NC", mail["html"])
        self.assertEqual(mail["headers"]["List-Unsubscribe"], f"<{SITE}/unsubscribe?t={sub['unsub_token']}>")
        self.assertEqual(mail["headers"]["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        self.assertIn("Day 2 is out on Thursday 3 December at 12:00 ET", mail["text"])
        self.assertNotIn(str(self.full["season"]["winner"]) + " wins", mail["text"] + mail["html"])
        self.assertNotIn("Missed a day?", mail["text"])
        # a later day links back to the days before it
        airing.release(self.sid, 2, purge=False)
        second = episode_mail.episode(build_season_report(folder), sub, db=folder / "season.db")
        self.assertTrue(second["subject"].startswith("Season 1, Day 2: "))
        self.assertIn(f"Missed a day? Day 1: {SITE}/report/{self.sid}/day/1\n", second["text"])

    def test_text_a_model_wrote_is_escaped(self) -> None:
        self.mail_on()
        airing.release(self.sid, 1, purge=False)
        folder = self.seasons / self.sid
        tease = {"subject": "<b>Bold</b> & more", "preview": '<img src=x onerror=alert(1)> "quoted"', "hook": ["<script>alert(1)</script>"],
                 "quote": {"who": "<i>Name</i>", "said": '<img src=x onerror=alert(2)> "quoted" & more ' + "long " * 200, "meant": "<u>why</u>", "kind": "lie"},
                 "source": "rule", "status": None, "problems": []}
        with patch("backend.day_teaser.teaser", return_value=tease):
            mail = episode_mail.episode(build_season_report(folder), subscribers.subscribe("reader@example.com"), db=folder / "season.db")
        for raw in ("<img", "<b>Bold", "<script", "<i>Name", "<u>why"):
            self.assertNotIn(raw, mail["html"])
        self.assertIn("&lt;img src=x", mail["html"])
        self.assertLess(mail["html"].count("long "), 80)  # a long line is cut short

    def test_each_subscriber_gets_a_day_once_and_only_when_confirmed(self) -> None:
        self.mail_on()
        airing.release(self.sid, 1, purge=False)
        report = build_season_report(self.seasons / self.sid)
        yes = subscribers.subscribe("yes@example.com")
        subscribers.confirm(yes["id"])
        subscribers.subscribe("pending@example.com")
        sent: list[tuple] = []

        def fake(to, subject, html, text, **kwargs):
            sent.append((to, kwargs["idempotency_key"]))
            return {"ok": True, "id": "em"}

        self.assertEqual(episode_mail.send_episode(report, send=fake, sleep=lambda s: None), {"sent": 1, "skipped": 0, "failed": 0})
        self.assertEqual(sent, [("yes@example.com", f"episode/{self.sid}/1/{yes['id']}")])
        self.assertEqual(episode_mail.send_episode(report, send=fake, sleep=lambda s: None), {"sent": 0, "skipped": 1, "failed": 0})
        self.assertEqual(len(sent), 1)

    def test_with_mail_off_nothing_is_sent_and_confirmations_wait(self) -> None:
        airing.release(self.sid, 1, purge=False)
        report = build_season_report(self.seasons / self.sid)
        sub = subscribers.subscribe("reader@example.com")
        self.assertEqual(episode_mail.send_confirmation(sub), {"ok": False, "off": True})
        self.assertEqual(episode_mail.send_episode(report)["off"], 1)
        self.assertEqual([s["email"] for s in subscribers.owed_confirmation()], ["reader@example.com"])
        self.mail_on()
        got: list[str] = []
        self.assertEqual(episode_mail.send_owed(send=lambda to, *a, **k: (got.append(to) or {"ok": True}), sleep=lambda s: None), 1)
        self.assertEqual(got, ["reader@example.com"])
        self.assertEqual(subscribers.owed_confirmation(), [])
        self.assertIn(f"{SITE}/subscribe/confirm?t={sub['access_token']}", episode_mail.confirmation(sub)["text"])


if __name__ == "__main__":
    unittest.main()
