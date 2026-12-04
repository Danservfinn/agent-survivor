"""Airing: a finished season released one round a day from cut copies (backend/airing.py)."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from backend import airing, live_season, season_run, season_visibility
from backend.season_report import build_season_report
from backend.tests.report_fixtures import copy_season

NY = ZoneInfo("America/New_York")


class AiringCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.season_dir = copy_season(root)
        self.seasons = self.season_dir.parent
        self.sid = self.season_dir.name
        (self.season_dir / "scorecard.json").write_text(json.dumps({"finished": True, "roster": "cheap_recent_openrouter", "season_seed": 7, "rules_version": 47}))
        env = patch.dict(os.environ, {"SURVIVOR_AIRING_DIR": str(root / "vault"), "SURVIVOR_AIRING": "1"})
        env.start()
        self.addCleanup(env.stop)
        for target, name, value in ((live_season, "SEASONS_DIR", self.seasons), (season_visibility, "PURGE_TOKEN_FILE", root / "no-token")):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.episodes = airing.episodes_of(self.season_dir / "season.db")

    def plan(self, start: str = "2026-12-02") -> dict:
        return airing.plan(self.sid, start_date=start, label="Season 1", cards=False)


class CutTest(AiringCase):
    def test_a_season_ends_on_its_finale(self) -> None:
        self.assertGreaterEqual(len(self.episodes), 3)
        self.assertEqual(self.episodes[-1]["kind"], "finale")
        self.assertEqual([e["episode"] for e in self.episodes], list(range(1, len(self.episodes) + 1)))

    def test_every_cut_holds_nothing_later(self) -> None:
        full = build_season_report(self.season_dir)
        for episode in self.episodes[:-1]:
            out = Path(self.tmp.name) / "cuts" / f"ep-{episode['episode']}" / self.sid
            airing.build_episode(self.season_dir, out, episode, total=len(self.episodes), label="Season 1", full_sha="x", cards=False)
            rn = episode["round"]
            self.assertEqual(airing.check_cut(out / "season.db", rn), [])
            report = build_season_report(out)
            self.assertIsNone(report["season"]["winner"])
            self.assertFalse(report["season"]["finished"])
            self.assertIsNone(report["finale"])
            self.assertEqual(report["alliances"], [])
            self.assertTrue(all(r["round"] <= rn for r in report["rounds"]))
            self.assertEqual(report["airing"]["episode"], episode["episode"])
            # nobody is out who left later, and no model has a place it had not earned yet
            for model in report["models"]:
                self.assertTrue(model["eliminated_round"] is None or model["eliminated_round"] <= rn)
                self.assertFalse(model["is_winner"])
            # no words from a later round: vote reasons and parting words of the rounds cut away
            blob = json.dumps(report)
            # (the scripted season repeats its stock sentences, so only words first said later count)
            said_by_then = json.dumps([r for r in full["rounds"] if r["round"] <= rn])
            for later in (r for r in full["rounds"] if r["round"] > rn):
                for text in [later.get("exit_words") or ""] + [v.get("reason") or "" for v in later.get("votes") or []]:
                    if len(text) > 40 and json.dumps(text[:80])[1:-1] not in said_by_then:
                        self.assertNotIn(json.dumps(text[:80])[1:-1], blob)
            if full["finale"]:
                for vote in full["finale"]["jury"]:
                    if len(vote.get("reason") or "") > 40:
                        self.assertNotIn(vote["reason"][:80], blob)

    def test_a_cut_names_no_leader_and_places_nobody_still_in(self) -> None:
        episode = self.episodes[0]
        out = Path(self.tmp.name) / "cuts" / "one" / self.sid
        airing.build_episode(self.season_dir, out, episode, total=len(self.episodes), label="Season 1", full_sha="x", cards=False)
        report = build_season_report(out)
        self.assertFalse(any("highest Survivor Index" in (t.get("text") or "") for t in report["takeaways"]))
        for model in report["models"]:
            execution = ((model.get("character") or {}).get("strategy") or {}).get("execution") or {}
            if model["eliminated_round"] is None:
                self.assertIsNone(execution.get("place"))

    def test_the_folder_says_what_it_is_and_cannot_be_resumed(self) -> None:
        out = Path(self.tmp.name) / "cuts" / "one" / self.sid
        airing.build_episode(self.season_dir, out, self.episodes[0], total=len(self.episodes), label="Season 1", full_sha="abc", cards=False)
        derived = json.loads((out / "derived.json").read_text())
        self.assertEqual(derived["full_sha256"], "abc")
        self.assertFalse(json.loads((out / "scorecard.json").read_text())["finished"])
        self.assertFalse((out / "report.json").exists())
        self.assertFalse((out / "share" / "thread.md").exists())
        run = season_run.read(out)
        self.assertIn(run["status"], season_run.FINAL)
        self.assertIs(run["resumable"], False)
        self.assertNotIn("launch", run)
        # the supervisor acts only on seasons whose status is running, waiting or held
        self.assertEqual(season_run.active(out.parent), [])
        self.assertEqual(season_run.supervise(base=out.parent, launch=self.fail, finalize=self.fail), [])

    def test_an_unknown_table_stops_the_cut(self) -> None:
        with closing(sqlite3.connect(self.season_dir / "season.db")) as conn:
            conn.execute("CREATE TABLE LaterSecrets (id INTEGER PRIMARY KEY, text TEXT)")
            conn.commit()
        with self.assertRaises(airing.AiringError):
            airing.cut_database(self.season_dir / "season.db", Path(self.tmp.name) / "x.db", 1)
        self.assertFalse((Path(self.tmp.name) / "x.db").exists() and airing.check_cut(Path(self.tmp.name) / "x.db", 1) == [])

    def test_the_viewer_position_never_survives_a_cut(self) -> None:
        # ViewerState has a round column; a position at or before the cut must go too
        with closing(sqlite3.connect(self.season_dir / "season.db")) as conn:
            conn.execute("DELETE FROM ViewerState")
            conn.execute("INSERT INTO ViewerState (season_id, round, phase) VALUES (1, 1, 'tribal')")
            conn.commit()
        out = Path(self.tmp.name) / "viewer.db"
        airing.cut_database(self.season_dir / "season.db", out, 1)
        self.assertEqual(airing.check_cut(out, 1), [])

    def test_the_original_is_not_changed_by_a_cut(self) -> None:
        with closing(sqlite3.connect(self.season_dir / "season.db")) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = airing.sha256_file(self.season_dir / "season.db")
        airing.cut_database(self.season_dir / "season.db", Path(self.tmp.name) / "y.db", 1)
        self.assertEqual(airing.sha256_file(self.season_dir / "season.db"), before)

    def test_the_prompt_log_is_cut_by_time(self) -> None:
        import gzip

        with closing(sqlite3.connect(f"file:{self.season_dir / 'season.db'}?mode=ro", uri=True)) as conn:
            stamps = dict(conn.execute("SELECT round, MAX(created_at) FROM StoryEvents GROUP BY round").fetchall())

        def local(stamp: str, plus: int = 0) -> str:
            moment = datetime.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() + plus
            return datetime.fromtimestamp(moment).strftime("%Y-%m-%dT%H:%M:%S")

        first, last = min(stamps), max(stamps)
        with gzip.open(self.season_dir / "prompts.jsonl.gz", "wt") as handle:
            handle.write(json.dumps({"at": local(stamps[first], -1), "player": "early"}) + "\n")
            handle.write(json.dumps({"at": local(stamps[last], 5), "player": "late"}) + "\n")
        out = Path(self.tmp.name) / "log"
        out.mkdir()
        self.assertEqual(airing.cut_prompt_log(self.season_dir, out, first), 1)
        with gzip.open(out / "prompts.jsonl.gz", "rt") as handle:
            self.assertEqual([json.loads(line)["player"] for line in handle], ["early"])


    def test_rows_and_calls_a_replay_voided_show_only_with_their_round(self) -> None:
        # an operator's replay (backend/fire_replay.py): round 2 was played again after a first
        # run that went on into round 3; the first run's calls sit in the log before the replay's
        import gzip

        from backend import fire_replay

        db = self.season_dir / "season.db"
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(fire_replay.AUDIT_SQL)
            rows = [
                (2, "fire_duel", {"created_at": "2026-01-01 10:00:00"}),
                (2, "memory_update", {"created_at": "2026-01-01 10:05:00"}),
                (3, "finale_pitch", {"created_at": "2026-01-01 10:06:00"}),
                (2, "before_replay", {"updated_at": "2026-01-01 10:09:00"}),
            ]
            for rnd, kind, row in rows:
                conn.execute(
                    "INSERT INTO VoidedRows (voided_at, ruling, by_who, table_name, row_round, row_kind, row_json) VALUES (?, '{}', 'danny', 'StoryEvents', ?, ?, ?)",
                    ("2026-01-01 11:00:00", rnd, kind, json.dumps(row)))
            conn.commit()
        for n, kept in ((1, 0), (2, 3), (3, 4)):
            out = Path(self.tmp.name) / f"v{n}.db"
            airing.cut_database(db, out, n)
            self.assertEqual(airing.check_cut(out, n), [])
            with closing(sqlite3.connect(out)) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM VoidedRows").fetchone()[0], kept)

        def local(stamp: str) -> str:
            return airing._utc_to_local(stamp)

        log = [("2026-01-01 10:00:00", "fire"), ("2026-01-01 10:05:00", "memory"), ("2026-01-01 10:06:00", "voided finale"),
               ("2026-01-01 10:59:00", "voided finale"), ("2026-01-01 11:30:00", "replayed fire")]
        with gzip.open(self.season_dir / "prompts.jsonl.gz", "wt") as handle:
            for stamp, name in log:
                handle.write(json.dumps({"at": local(stamp), "player": name}) + "\n")
        with patch.object(airing, "_last_event_local", return_value=local("2026-01-01 12:00:00")):
            out = Path(self.tmp.name) / "vlog"
            out.mkdir()
            airing.cut_prompt_log(self.season_dir, out, 2)
        with gzip.open(out / "prompts.jsonl.gz", "rt") as handle:
            self.assertEqual([json.loads(line)["player"] for line in handle], ["fire", "memory", "replayed fire"])


class ScheduleTest(unittest.TestCase):
    REC = {"start_date": "2027-03-12", "time": "12:00", "tz": "America/New_York", "every_days": 1,
           "episodes": [{"episode": i, "round": i, "kind": "round"} for i in range(1, 6)], "released": 0, "status": "airing"}

    def test_noon_stays_noon_across_a_clock_change(self) -> None:
        # clocks go forward on 14 March 2027: 12:00 is 17:00 UTC before and 16:00 UTC after
        self.assertEqual(airing.due_at(self.REC, 1).astimezone(timezone.utc).hour, 17)
        self.assertEqual(airing.due_at(self.REC, 3).astimezone(timezone.utc).hour, 16)
        self.assertEqual(airing.due_at(self.REC, 3).astimezone(NY).strftime("%Y-%m-%d %H:%M"), "2027-03-14 12:00")

    def test_what_is_due(self) -> None:
        self.assertEqual(airing.due_episode(self.REC, datetime(2027, 3, 12, 11, 59, tzinfo=NY)), 0)
        self.assertEqual(airing.due_episode(self.REC, datetime(2027, 3, 12, 12, 0, tzinfo=NY)), 1)
        self.assertEqual(airing.due_episode(self.REC, datetime(2027, 3, 14, 13, 0, tzinfo=NY)), 3)
        self.assertEqual(airing.due_episode(self.REC, datetime(2027, 4, 1, tzinfo=NY)), 5)


class ReleaseTest(AiringCase):
    def test_planning_takes_the_season_off_the_public_tree(self) -> None:
        rec = self.plan()
        self.assertEqual(rec["status"], "airing")
        self.assertFalse((self.seasons / self.sid).exists())
        vault = airing.vault_root() / self.sid
        self.assertTrue((vault / "full" / self.sid / "season.db").exists())
        self.assertTrue((vault / "full-copy" / self.sid / "season.db").exists())
        for episode in self.episodes[:-1]:
            self.assertTrue((vault / "episodes" / f"ep-{episode['episode']:02d}" / self.sid / "season.db").exists())
        facts = airing.public_facts(rec)
        self.assertEqual((facts["episode"], facts["through_round"], facts["episodes"]), (0, 0, len(self.episodes)))
        self.assertTrue(airing.gated(self.sid))

    def test_planning_stops_when_a_page_would_show_a_later_round(self) -> None:
        full = build_season_report(self.season_dir)
        self.assertTrue(airing._later_words(full, self.episodes[0]["round"]) or len(self.episodes) < 3)
        # a cut that kept everything would be caught by the scan of its pages
        out = Path(self.tmp.name) / "leaky" / self.sid
        out.mkdir(parents=True)
        import shutil

        shutil.copy2(self.season_dir / "season.db", out / "season.db")
        self.assertTrue(airing.leak_scan(full, out, self.episodes[0]["round"], total=len(self.episodes)))
        with patch.object(airing, "leak_scan", return_value=["the teaser names the winner"]):
            with self.assertRaises(airing.AiringError):
                self.plan()
        self.assertTrue((self.season_dir / "season.db").exists())  # nothing moved
        self.assertIsNone(airing.active())

    def test_an_unfinished_season_is_not_planned(self) -> None:
        (self.season_dir / "scorecard.json").write_text(json.dumps({"finished": False}))
        with self.assertRaises(airing.AiringError):
            self.plan()
        self.assertTrue((self.season_dir / "season.db").exists())

    def test_the_clock_releases_what_is_due_and_no_more(self) -> None:
        self.plan()
        before = datetime(2026, 12, 2, 11, 59, tzinfo=NY)
        self.assertIsNone(airing.tick(before, purge=False))
        self.assertFalse((self.seasons / self.sid).exists())
        self.assertEqual(airing.tick(datetime(2026, 12, 2, 12, 0, 5, tzinfo=NY), purge=False), {"season": self.sid, "episode": 1})
        public = self.seasons / self.sid
        self.assertEqual(airing.check_cut(public / "season.db", self.episodes[0]["round"]), [])
        facts = json.loads((public / "airing.json").read_text())
        self.assertEqual((facts["episode"], facts["complete"]), (1, False))
        self.assertTrue(facts["next_at"].startswith("2026-12-03T12:00"))
        self.assertTrue(season_visibility.listed(public))
        self.assertEqual(season_run.active(self.seasons), [])
        # the same moment again releases nothing
        self.assertIsNone(airing.tick(datetime(2026, 12, 2, 12, 0, 20, tzinfo=NY), purge=False))
        # after downtime: straight to the latest due day, one release
        self.assertEqual(airing.tick(datetime(2026, 12, 4, 15, 0, tzinfo=NY), purge=False), {"season": self.sid, "episode": 3})
        self.assertEqual(airing.check_cut(public / "season.db", self.episodes[2]["round"]), [])
        self.assertEqual(airing.record(self.sid)["released"], 3)

    def test_the_clock_is_off_without_its_switch_and_in_another_checkout(self) -> None:
        self.plan()
        noon = datetime(2026, 12, 2, 12, 1, tzinfo=NY)
        with patch.dict(os.environ, {"SURVIVOR_AIRING": "0"}):
            self.assertIsNone(airing.tick(noon, purge=False))
        other = Path(self.tmp.name) / "other-checkout" / "seasons"
        other.mkdir(parents=True)
        self.assertIsNone(airing.tick(noon, seasons_dir=other, purge=False))
        with self.assertRaises(airing.AiringError):
            airing.release(self.sid, 1, seasons_dir=other, purge=False)
        self.assertEqual(airing.record(self.sid)["released"], 0)

    def test_a_new_dhcp_hostname_does_not_stop_the_clock(self) -> None:
        # 2026-12-02: socket.gethostname() turned from "kublai-2.local" into "Mac.attlocal.net"
        # overnight; the Bonjour name stayed, and the clock must still release
        with patch.object(airing, "machine_name", return_value="kublai-2.local"):
            rec = self.plan()
        self.assertEqual(rec["host"], "kublai-2.local")
        noon = datetime(2026, 12, 2, 12, 0, 5, tzinfo=NY)
        with patch.object(airing, "machine_name", return_value="kublai-2.local"), patch.object(airing.socket, "gethostname", return_value="Mac.attlocal.net"):
            self.assertTrue(airing.owns_here(airing.record(self.sid)))
            self.assertEqual(airing.tick(noon, purge=False), {"season": self.sid, "episode": 1})

    def test_a_due_day_that_cannot_be_released_here_is_alerted_once(self) -> None:
        with patch.object(airing, "machine_name", return_value="other-mac.local"):
            self.plan()
        airing._warned.clear()
        noon = datetime(2026, 12, 2, 12, 0, 5, tzinfo=NY)
        with patch.object(season_run, "alert") as alert:
            self.assertIsNone(airing.tick(noon, purge=False))
            self.assertIsNone(airing.tick(noon, purge=False))
        self.assertEqual(alert.call_count, 1)
        self.assertIn("day 1 is due but this server does not own the airing", alert.call_args[0][0])
        self.assertEqual(airing.record(self.sid)["released"], 0)

    def test_the_finale_puts_the_whole_season_back(self) -> None:
        before = airing.sha256_file(self.season_dir / "season.db") if False else None
        rec = self.plan()
        last = len(self.episodes)
        airing.release(self.sid, last - 1, purge=False)
        airing.release(self.sid, last, purge=False)
        public = self.seasons / self.sid
        self.assertEqual(airing.sha256_file(public / "season.db"), rec["full_sha256"])
        report = build_season_report(public)
        self.assertTrue(report["season"]["winner"])
        self.assertTrue(report["airing"]["complete"])
        self.assertEqual(airing.record(self.sid)["status"], "complete")
        self.assertIsNone(airing.active())
        self.assertTrue(airing.gated(self.sid))  # still read with an email after it has aired
        self.assertIsNone(before)

    def test_a_changed_original_is_not_released(self) -> None:
        self.plan()
        full_db = airing.vault_root() / self.sid / "full" / self.sid / "season.db"
        with closing(sqlite3.connect(full_db)) as conn:
            conn.execute("UPDATE GameState SET updated_at = 'tampered'")
            conn.commit()
        with self.assertRaises(airing.AiringError):
            airing.release(self.sid, len(self.episodes), purge=False)

    def test_hold_and_resume_never_release_several_at_once(self) -> None:
        self.plan()
        airing.tick(datetime(2026, 12, 2, 12, 1, tzinfo=NY), purge=False)
        airing.hold(self.sid)
        self.assertIsNone(airing.tick(datetime(2026, 12, 6, 12, 1, tzinfo=NY), purge=False))
        rec = airing.resume(self.sid, datetime(2026, 12, 6, 15, 0, tzinfo=NY))
        self.assertEqual(airing.due_at(rec, 2).astimezone(NY).strftime("%Y-%m-%d %H:%M"), "2026-12-07 12:00")
        self.assertIsNone(airing.tick(datetime(2026, 12, 6, 15, 1, tzinfo=NY), purge=False))
        self.assertEqual(airing.tick(datetime(2026, 12, 7, 12, 1, tzinfo=NY), purge=False), {"season": self.sid, "episode": 2})

    def test_cancel_puts_the_season_back_as_it_was(self) -> None:
        season_visibility.set_state(self.season_dir, "unlisted")
        token = season_visibility.ensure(self.season_dir)["token"]
        rec = self.plan()
        airing.release(self.sid, 1, purge=False)
        airing.cancel(self.sid)
        public = self.seasons / self.sid
        self.assertEqual(airing.sha256_file(public / "season.db"), rec["full_sha256"])
        self.assertEqual(season_visibility.ensure(public)["state"], "unlisted")
        self.assertEqual(season_visibility.ensure(public)["token"], token)
        self.assertFalse(airing.gated(self.sid))

    def test_the_key_opens_the_whole_season_and_single_days(self) -> None:
        rec = self.plan()
        key = rec["key"]
        self.assertEqual(airing.private_dir(self.sid, key).parent.name, "full")
        self.assertEqual(airing.private_dir(self.sid, key + "-ep02").parent.name, "ep-02")
        self.assertIsNone(airing.private_dir(self.sid, "wrong-key-wrong-key"))
        self.assertIsNone(airing.private_dir(self.sid, None))
        self.assertIsNone(airing.private_dir(self.sid, key + "-ep99"))

    def test_the_runner_flag_gives_no_result_away(self) -> None:
        flag = self.seasons / "runner_status.json"
        flag.write_text(json.dumps({"status": "done", "report": {"ok": True, "game": {"winner": "X"}}}))
        self.plan()
        self.assertNotIn("report", json.loads(flag.read_text()))


if __name__ == "__main__":
    unittest.main()


class RedrawTest(AiringCase):
    def test_redraw_changes_only_the_pictures_of_released_days(self) -> None:
        self.plan()
        airing.release(self.sid, 1, purge=False)
        airing.release(self.sid, 2, purge=False)
        vault = airing.vault_root() / self.sid
        public = self.seasons / self.sid
        before = {p: airing.sha256_file(p) for p in [public / "season.db", vault / "full" / self.sid / "season.db",
                                                    *[vault / "episodes" / f"ep-{n:02d}" / self.sid / "season.db" for n in (1, 2, 3)]]}
        drawn: list[str] = []

        def draw(folder: Path) -> Path:
            # a stand-in picture that says which folder it was drawn from
            drawn.append(folder.parent.name if folder.parent.name.startswith("ep-") else "full")
            out = Path(self.tmp.name) / f"pic-{len(drawn)}" / folder.name / "share" / "season.png"
            out.parent.mkdir(parents=True)
            out.write_text(drawn[-1])
            return out

        result = airing.redraw(self.sid, purge=False, draw=draw)
        self.assertEqual(result["days"], [1, 2])
        self.assertEqual(drawn, ["ep-01", "ep-02", "full"])  # never a day not yet out
        self.assertEqual((public / "share" / "day-01.png").read_text(), "ep-01")
        self.assertEqual((public / "share" / "day-02.png").read_text(), "ep-02")
        self.assertEqual((public / "share" / "season.png").read_text(), "ep-02")
        self.assertFalse((public / "share" / "day-03.png").exists())
        self.assertEqual((vault / "episodes" / "ep-02" / self.sid / "share" / "day-01.png").read_text(), "ep-01")
        self.assertEqual((vault / "full" / self.sid / "share" / "season.png").read_text(), "full")
        self.assertEqual(before, {p: airing.sha256_file(p) for p in before})
        self.assertTrue(Path(self.tmp.name, "pic-1").exists())  # a caller's own files are never removed

    def test_redraw_stops_before_changing_anything_when_a_card_fails(self) -> None:
        self.plan()
        airing.release(self.sid, 1, purge=False)
        public = self.seasons / self.sid
        old = sorted(p.name for p in (public / "share").iterdir())
        with self.assertRaises(airing.AiringError):
            airing.redraw(self.sid, purge=False, draw=lambda folder: None)
        self.assertEqual(sorted(p.name for p in (public / "share").iterdir()), old)


class PurgeAddressTest(unittest.TestCase):
    """The purge must also clear the ?v= picture addresses the pages link."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.season = Path(self.tmp.name) / "20261130-000000-x"
        (self.season / "share").mkdir(parents=True)
        for name in ("day-01.png", "day-02.png", "season.png"):
            (self.season / "share" / name).write_bytes(b"png")

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, data):
        (self.season / name).write_text(json.dumps(data))

    def test_an_airing_season_purges_today_s_day_mark(self):
        self._write("airing.json", {"episode": 2})
        self._write("scorecard.json", {"index_version": None})
        urls = season_visibility.versioned_share_urls(self.season, ("a.example",))
        base = "https://a.example/report/20261130-000000-x/share/"
        self.assertEqual(sorted(urls), [base + "day-01.png?v=e2", base + "day-02.png?v=e2", base + "season.png?v=e2"])

    def test_a_scored_season_also_purges_the_report_page_mark(self):
        self._write("airing.json", {"episode": 10})
        self._write("scorecard.json", {"index_version": 6})
        urls = season_visibility.versioned_share_urls(self.season, ("a.example",))
        self.assertIn("https://a.example/report/20261130-000000-x/share/season.png?v=6e10", urls)
        self.assertIn("https://a.example/report/20261130-000000-x/share/season.png?v=e10", urls)
        self.assertEqual(len(urls), 6)

    def test_a_season_not_on_air_purges_the_index_version_mark_only(self):
        self._write("scorecard.json", {"index_version": 6})
        urls = season_visibility.versioned_share_urls(self.season, ("a.example",))
        self.assertEqual(len(urls), 3)
        self.assertTrue(all(u.endswith("?v=6") for u in urls))

    def test_no_marks_and_no_pictures_add_nothing(self):
        self.assertEqual(season_visibility.versioned_share_urls(self.season, ("a.example",)), [])
        self.assertEqual(season_visibility.versioned_share_urls(Path(self.tmp.name) / "missing", ("a.example",)), [])

    def test_the_purge_sends_the_versioned_addresses_in_batches_of_30(self):
        self._write("airing.json", {"episode": 3})
        sent = []

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"success": true}'

        def fake_urlopen(request, timeout):
            sent.append(json.loads(request.data)["files"])
            return Reply()

        token = Path(self.tmp.name) / "token"
        token.write_text("t")
        with patch.object(season_visibility, "PURGE_TOKEN_FILE", token), \
                patch.object(season_visibility.urllib.request, "urlopen", fake_urlopen):
            result = season_visibility.purge_edge_cache(self.season)
        files = [u for batch in sent for u in batch]
        self.assertTrue(result["ok"])
        self.assertEqual(result["purged"], len(files))
        self.assertTrue(all(len(batch) <= 30 for batch in sent))
        for host in season_visibility.SITE_HOSTS:
            self.assertIn(f"https://{host}/report/20261130-000000-x/share/day-02.png?v=e3", files)
            self.assertIn(f"https://{host}/report/20261130-000000-x/share/day-02.png", files)
