"""A season survives a kill, a crash, a signal, an outage and an empty account,
and resumes at the step it was on with the same result (backend/season_run.py).

Why (2026-11-29): season 20261129-043012 was killed by a bot during its jury
questions and nothing could finish it."""

from __future__ import annotations

import gzip
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from backend import live_season, prompt_log, season_run
from backend import turn_controller as tc


def _snapshot(db: Path) -> dict:
    conn = sqlite3.connect(db)
    try:
        return {
            "events": conn.execute("SELECT round, sequence, kind, title, dialogue FROM StoryEvents ORDER BY round, sequence").fetchall(),
            "agents": conn.execute("SELECT agent_id, status, elimination_round FROM Agents ORDER BY agent_id").fetchall(),
            "votes": conn.execute("SELECT round, voter_id, target_id FROM Votes ORDER BY round, voter_id, id").fetchall(),
            "winner": conn.execute("SELECT winner FROM GameState").fetchone(),
            "turns": conn.execute("SELECT turn_index, phase_step, output_summary FROM Turns ORDER BY turn_index").fetchall(),
        }
    finally:
        conn.close()


class _Seasons(unittest.TestCase):
    """Real runs of run_live_season with every model call stubbed (as test_known_cast)."""

    def setUp(self) -> None:
        from backend.tests.test_parallel_equivalence import _Stub

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stub = _Stub()
        self.calls = 0
        self.kill_at: int | None = None
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"OPENROUTER_API_KEY": "stub", "LLM_PROVIDER": "openrouter", "AGENT_SURVIVOR_FAST_BENCHMARK": "1"}))

        def agent(**kwargs):
            self.calls += 1
            if self.kill_at is not None and self.calls == self.kill_at:
                raise KeyboardInterrupt("killed mid-step")
            return self.stub.agent(**kwargs)

        for name, fake in (
            ("request_agent_action", agent), ("request_challenge_solution", self.stub.challenge),
            ("request_private_writing", self.stub.private), ("request_host_event_text", self.stub.host_text),
            ("request_host_narration", self.stub.host_narration), ("request_host_questions", self.stub.host_questions), ("request_host_fact_check", self.stub.host_fact_check),
        ):
            stack.enter_context(patch.object(tc, name, side_effect=fake))
        stack.enter_context(patch.object(tc, "get_pricing_table", return_value=None))
        stack.enter_context(patch.object(tc, "_assert_live_roster_compatible", return_value=None))
        stack.enter_context(patch.object(live_season, "_variable_price", return_value=False))
        stack.enter_context(patch.object(live_season, "_write_season_report", return_value=None))
        stack.enter_context(patch("backend.strategy_judging.judge_season", return_value=0))
        stack.enter_context(patch("builtins.print"))
        season_run.STOP.signal = None
        self.addCleanup(setattr, season_run.STOP, "signal", None)

    def seasons(self, name: str) -> Path:
        folder = self.root / name
        folder.mkdir()
        return folder

    def run_in(self, seasons: Path, **kwargs) -> dict:
        with patch.object(live_season, "SEASONS_DIR", seasons):
            return live_season.run_live_season(**kwargs)

    def only_season(self, seasons: Path) -> Path:
        folders = [p for p in seasons.iterdir() if p.is_dir()]
        self.assertEqual(len(folders), 1)
        return folders[0]


class ResumeGivesTheSameSeasonTest(_Seasons):
    def test_a_kill_mid_step_then_resume_plays_out_exactly_as_an_unbroken_run(self) -> None:
        straight = self.seasons("straight")
        card = self.run_in(straight, roster="cheap_recent_openrouter", season_seed=4242, max_cost_cents=1e9)
        self.assertTrue(card["finished"], card)
        total_calls = self.calls
        expected = _snapshot(self.only_season(straight) / "season.db")

        broken = self.seasons("broken")
        self.calls = 0
        self.kill_at = total_calls // 2  # a model call in the middle of the season
        with self.assertRaises(KeyboardInterrupt):
            self.run_in(broken, roster="cheap_recent_openrouter", season_seed=4242, max_cost_cents=1e9)
        folder = self.only_season(broken)
        self.assertEqual(season_run.read(folder)["status"], "running")  # the supervisor finds its runner gone
        self.assertFalse((folder / "scorecard.json").exists())
        self.kill_at = None
        os.environ.pop("SURVIVOR_SEASON_SEED", None)  # a new process: nothing carried in memory
        resumed = self.run_in(broken, resume=folder)
        self.assertTrue(resumed["finished"], resumed)
        self.assertEqual(resumed["resumes"], 1)
        self.assertEqual(_snapshot(folder / "season.db"), expected)
        self.assertEqual(season_run.read(folder)["status"], "finished")
        self.assertEqual(resumed["season_seed"], 4242)

    def test_a_signal_stops_between_steps_and_the_supervisor_resumes_it(self) -> None:
        straight = self.seasons("straight")
        self.run_in(straight, roster="cheap_recent_openrouter", season_seed=77, max_cost_cents=1e9)
        expected = _snapshot(self.only_season(straight) / "season.db")

        paused = self.seasons("paused")
        turns = {"n": 0}
        original = season_run.update

        def count(season_dir, **fields):
            if "progress_at" in fields:
                turns["n"] += 1
                if turns["n"] == 40:
                    season_run.STOP.signal = signal.SIGINT  # what Kublai sent on 11-29
            return original(season_dir, **fields)

        with patch.object(season_run, "update", side_effect=count):
            out = self.run_in(paused, roster="cheap_recent_openrouter", season_seed=77, max_cost_cents=1e9)
        self.assertFalse(out["ok"])
        folder = self.only_season(paused)
        record = season_run.read(folder)
        self.assertEqual(record["status"], "waiting")
        self.assertEqual(record["wait_kind"], "signal")
        season_run.STOP.signal = None

        launched: list[Path] = []
        later = time.time() + season_run.SIGNAL_RETRY_S + 1
        self.assertIn("resumed", " ".join(season_run.supervise(base=paused, launch=launched.append, finalize=lambda p: None, now=later)))
        self.assertEqual(launched, [folder])
        card = self.run_in(paused, resume=folder)
        self.assertTrue(card["finished"])
        self.assertEqual(_snapshot(folder / "season.db"), expected)

    def test_an_outage_waits_instead_of_ending_the_season(self) -> None:
        seasons = self.seasons("outage")
        original = tc.advance_turn
        state = {"n": 0}

        def flaky():
            state["n"] += 1
            if state["n"] == 25:
                raise tc.StepInterrupted("camp_talks", "org/model", "HTTP 503 for 10 minutes")
            return original()

        with patch.object(tc, "advance_turn", side_effect=flaky):
            out = self.run_in(seasons, roster="cheap_recent_openrouter", season_seed=5, max_cost_cents=1e9)
        folder = self.only_season(seasons)
        self.assertEqual(out["wait"]["kind"], "outage")
        record = season_run.read(folder)
        self.assertEqual(record["status"], "waiting")
        self.assertGreater(record["resume_after"], time.time() + season_run.OUTAGE_RETRY_S - 5)
        self.assertFalse((folder / "scorecard.json").exists())  # not a result, not a refund
        self.assertTrue(self.run_in(seasons, resume=folder)["finished"])

    def test_no_credit_pauses_at_a_round_and_resumes_when_there_is(self) -> None:
        seasons = self.seasons("credit")
        with patch.object(season_run, "credit_left_usd", return_value=0.5):
            out = self.run_in(seasons, roster="cheap_recent_openrouter", season_seed=6, max_cost_cents=1e9)
        self.assertEqual(out["wait"]["kind"], "credit")
        folder = self.only_season(seasons)
        self.assertEqual(season_run.read(folder)["status"], "waiting")
        with patch.object(season_run, "credit_left_usd", return_value=50.0):
            self.assertTrue(self.run_in(seasons, resume=folder)["finished"])

    def test_spending_carries_over_a_resume(self) -> None:
        seasons = self.seasons("caps")
        self.kill_at = 60
        with self.assertRaises(KeyboardInterrupt):
            self.run_in(seasons, roster="cheap_recent_openrouter", season_seed=9, max_cost_cents=1e9)
        folder = self.only_season(seasons)
        before = season_run.read(folder)["caps"]
        self.assertGreater(before["turns_run"], 0)
        self.kill_at = None
        card = self.run_in(seasons, resume=folder)
        self.assertGreater(card["caps"]["turns_run"], before["turns_run"])
        conn = sqlite3.connect(folder / "season.db")
        self.assertEqual(card["caps"]["turns_run"], conn.execute("SELECT COUNT(*) FROM Turns").fetchone()[0])
        conn.close()

    def test_a_season_with_a_private_playbook_is_not_resumed(self) -> None:
        seasons = self.seasons("playbook")
        from backend import playbooks

        text = "Play it straight. " * 5
        table = [{"name": "Night Owl", "model_id": "acme/owl", "agent_ref": "agent-owl", "version": 1, "owner_ref": "u1", "playbook": text, "playbook_sha256": playbooks.sha256(text) if hasattr(playbooks, "sha256") else None}]
        with patch.object(live_season.playbooks, "check", return_value=None), patch.object(live_season.integrity, "check_table", return_value=[]):
            self.kill_at = 30
            with self.assertRaises(KeyboardInterrupt):
                self.run_in(seasons, roster="lab_mix_openrouter", entries=table, season_seed=3, max_cost_cents=1e9)
        folder = self.only_season(seasons)
        record = season_run.read(folder)
        self.assertFalse(record["resumable"])
        self.assertIn("playbook", record["not_resumable_because"])
        self.assertFalse(self.run_in(seasons, resume=folder)["ok"])


class SupervisorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp())
        self.alerts = patch.object(season_run, "alert")
        self.alerts.start()
        self.addCleanup(self.alerts.stop)

    def season(self, name: str = "20261129-000000-deepseek_test", **record) -> Path:
        folder = self.base / name
        folder.mkdir()
        season_run.write(folder, {"launch": {"roster": "deepseek_test"}, "history": [], **record})
        return folder

    def dead_pid(self) -> int:
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        return child.pid

    def test_a_dead_runner_is_resumed_after_a_short_wait(self) -> None:
        folder = self.season(status="running", pid=self.dead_pid(), progress_at=time.time())
        launched: list[Path] = []
        season_run.supervise(base=self.base, launch=launched.append, finalize=lambda p: None)
        self.assertEqual(launched, [])  # back-off first
        record = season_run.read(folder)
        self.assertEqual(record["status"], "waiting")
        season_run.supervise(base=self.base, launch=launched.append, finalize=lambda p: None, now=record["resume_after"] + 1)
        self.assertEqual(launched, [folder])
        self.assertTrue(season_run.read(folder)["launching"])
        # the next pass, before the runner claims it, does not launch it again
        season_run.supervise(base=self.base, launch=launched.append, finalize=lambda p: None, now=record["resume_after"] + 2)
        self.assertEqual(len(launched), 1)

    def test_a_resume_that_never_starts_is_retried(self) -> None:
        folder = self.season(status="running", pid=None, launching=True, claimed_at=time.time() - season_run.LAUNCH_GRACE_S - 1)
        season_run.supervise(base=self.base, launch=lambda p: None, finalize=lambda p: None)
        self.assertEqual(season_run.read(folder)["status"], "waiting")

    def test_a_crash_loop_on_one_step_fails_the_season(self) -> None:
        folder = self.season(status="running", pid=self.dead_pid())
        finalized: list[Path] = []
        for _ in range(season_run.CRASH_LIMIT):
            season_run.update(folder, status="running", pid=self.dead_pid(), launching=False)
            season_run.supervise(base=self.base, launch=lambda p: None, finalize=finalized.append)
        self.assertEqual(season_run.read(folder)["status"], "failed")
        self.assertEqual(finalized, [folder])
        season_run.alert.assert_called()  # type: ignore[attr-defined]

    def test_held_and_future_waits_are_left_alone(self) -> None:
        self.season("20261129-000001-a", status="held")
        self.season("20261129-000002-b", status="waiting", resume_after=time.time() + 600)
        launched: list[Path] = []
        season_run.supervise(base=self.base, launch=launched.append, finalize=lambda p: None)
        self.assertEqual(launched, [])

    def test_one_season_resumes_at_a_time_and_none_while_a_runner_lives(self) -> None:
        a = self.season("20261129-000001-a", status="waiting", resume_after=0)
        self.season("20261129-000002-b", status="waiting", resume_after=0)
        launched: list[Path] = []
        season_run.supervise(base=self.base, launch=launched.append, finalize=lambda p: None)
        self.assertEqual(launched, [a])
        season_run.update(a, status="running", pid=os.getpid(), launching=False, progress_at=time.time())  # alive
        season_run.supervise(base=self.base, launch=launched.append, finalize=lambda p: None)
        self.assertEqual(launched, [a])

    def test_a_stalled_runner_is_stopped_and_resumed(self) -> None:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "run_public_season.py"])
        self.addCleanup(child.kill)
        folder = self.season(status="running", pid=child.pid, progress_at=time.time() - season_run.STALL_S - 1)
        with patch.object(season_run.time, "sleep"):
            season_run.supervise(base=self.base, launch=lambda p: None, finalize=lambda p: None)
        child.wait(timeout=10)
        self.assertEqual(season_run.read(folder)["status"], "waiting")

    def test_a_reused_pid_is_not_mistaken_for_the_runner(self) -> None:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertFalse(season_run.runner_alive({"pid": child.pid}, self.base))

    def test_a_live_runner_is_known_by_its_start_time_whatever_script_started_it(self) -> None:
        # a season run by run_comparison_season.py was once taken for dead and resumed under a second runner
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "run_comparison_season.py"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        started = season_run.pid_started(child.pid)
        self.assertTrue(started)
        self.assertTrue(season_run.runner_alive({"pid": child.pid, "pid_started": started}, self.base))
        # the same pid with another start time is a different process: a reused pid
        self.assertFalse(season_run.runner_alive({"pid": child.pid, "pid_started": "Thu Jan  1 00:00:00 1970"}, self.base))

    def test_a_long_step_that_is_still_making_calls_is_not_stalled(self) -> None:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        old = time.time() - season_run.STALL_S - 60
        folder = self.season(status="running", pid=child.pid, pid_started=season_run.pid_started(child.pid), progress_at=old, call_at=time.time() - 20)
        did = season_run.supervise(base=self.base, launch=lambda p: None, finalize=lambda p: None)
        self.assertEqual((did, season_run.read(folder)["status"]), ([], "running"))
        # but a step that commits nothing for STEP_LIMIT_S is restarted even while calls go on
        season_run.update(folder, progress_at=time.time() - season_run.STEP_LIMIT_S - 60, call_at=time.time() - 20)
        with patch.object(season_run.time, "sleep"):
            season_run.supervise(base=self.base, launch=lambda p: None, finalize=lambda p: None)
        child.wait(timeout=10)
        self.assertEqual(season_run.read(folder)["status"], "waiting")

    def test_a_season_that_cannot_resume_fails_and_is_finalized(self) -> None:
        folder = self.season(status="waiting", resume_after=0, resumable=False, not_resumable_because="byok")
        finalized: list[Path] = []
        season_run.supervise(base=self.base, launch=lambda p: self.fail("must not resume"), finalize=finalized.append)
        self.assertEqual(season_run.read(folder)["status"], "failed")
        self.assertEqual(finalized, [folder])


class AfterExitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        season_run.write(self.folder, {"status": "running", "history": []})
        patcher = patch.object(season_run, "alert")
        patcher.start()
        self.addCleanup(patcher.stop)
        season_run.STOP.signal = None
        self.addCleanup(setattr, season_run.STOP, "signal", None)

    def test_each_way_a_runner_can_return(self) -> None:
        cases = [
            ({"stop": {"by": "danny"}}, {}, "stopped"),
            ({"hold": {"by": "danny"}}, {}, "held"),
            ({}, {"ok": True, "final": True, "finished": True}, "finished"),
            ({}, {"ok": True, "final": True, "finished": False}, "ended"),
            ({}, {"wait": {"kind": "outage", "why": "down", "retry_s": 600}}, "waiting"),
            ({}, {"error": "boom"}, "waiting"),  # a crash: resumed after a back-off
        ]
        for fields, outcome, expected in cases:
            season_run.write(self.folder, {"status": "running", "history": [], **fields})
            self.assertEqual(season_run.after_exit(self.folder, outcome)["status"], expected, (fields, outcome))

    def test_a_signal_without_season_ctl_is_resumed(self) -> None:
        season_run.STOP.signal = signal.SIGTERM
        record = season_run.after_exit(self.folder, {})
        self.assertEqual((record["status"], record["wait_kind"]), ("waiting", "signal"))

    def test_a_wait_past_the_limit_fails(self) -> None:
        season_run.update(self.folder, waiting_since=time.time() - season_run.WAIT_LIMIT_S - 1)
        record = season_run.after_exit(self.folder, {"wait": {"kind": "credit", "why": "no credit", "retry_s": 900}})
        self.assertEqual(record["status"], "failed")

    def test_the_wait_limit_counts_one_outage_not_every_wait_of_the_season(self) -> None:
        # an earlier wait, then a committed step (live_season.on_turn clears waiting_since), then a short outage hours later
        season_run.update(self.folder, waiting_since=time.time() - season_run.WAIT_LIMIT_S - 1)
        season_run.update(self.folder, progress_at=time.time(), waiting_since=None)
        record = season_run.after_exit(self.folder, {"wait": {"kind": "outage", "why": "down", "retry_s": 600}})
        self.assertEqual(record["status"], "waiting")
        import inspect

        self.assertIn("waiting_since=None", inspect.getsource(live_season.run_live_season))

    def test_launch_fields_are_on_the_record_from_the_first_claim(self) -> None:
        with patch.dict(season_run.LAUNCH_FIELDS, {"public_ledger": True}), patch.dict(season_run.CURRENT, {"dir": None}):
            record = season_run.claim(self.folder)
        self.assertTrue(record["public_ledger"])
        self.assertEqual(record["pid_started"], season_run.pid_started(os.getpid()))

    def test_a_heartbeat_marks_a_call_without_a_step(self) -> None:
        with patch.dict(season_run.CURRENT, {"dir": self.folder}), patch.dict(season_run._last_beat, {"at": 0.0}):
            season_run.heartbeat()
        self.assertAlmostEqual(season_run.read(self.folder)["call_at"], time.time(), delta=5)

    def test_the_first_signal_waits_for_the_step_and_a_second_stops_at_once(self) -> None:
        stop = season_run.StopRequest()
        with patch.object(season_run.signal, "signal") as install:
            stop.install()
        handler = install.call_args_list[0].args[1]
        handler(signal.SIGTERM, None)
        self.assertTrue(stop)
        with self.assertRaises(KeyboardInterrupt):
            handler(signal.SIGTERM, None)


class GameEnvTest(unittest.TestCase):
    def test_the_switches_a_season_started_with_come_back_on_resume(self) -> None:
        with patch.dict(os.environ, {"AGENT_SURVIVOR_FAST_BENCHMARK": "1", "SURVIVOR_SEASON_SEED": "12"}):
            saved = season_run.game_env()
        with patch.dict(os.environ, {"SURVIVOR_TRIBES": "0"}):
            os.environ.pop("AGENT_SURVIVOR_FAST_BENCHMARK", None)
            season_run.apply_env(saved)
            self.assertEqual(os.environ["AGENT_SURVIVOR_FAST_BENCHMARK"], "1")
            self.assertEqual(os.environ["SURVIVOR_SEASON_SEED"], "12")
            self.assertNotIn("SURVIVOR_TRIBES", os.environ)  # not set at the start, so not set now
            os.environ.pop("SURVIVOR_SEASON_SEED", None)


class PromptLogResumeTest(unittest.TestCase):
    def test_a_resumed_log_keeps_every_call_in_order(self) -> None:
        folder = Path(tempfile.mkdtemp())
        with gzip.open(folder / prompt_log.GZ_NAME, "wt") as fh:
            fh.write('{"n": 1}\n{"n": 2}\n')
        (folder / prompt_log.LOG_NAME).write_text('{"n": 3}\n')  # a killed run's plain lines
        prompt_log.reopen(folder)
        self.assertFalse((folder / prompt_log.GZ_NAME).exists())
        self.assertEqual([json.loads(l)["n"] for l in (folder / prompt_log.LOG_NAME).read_text().splitlines()], [1, 2, 3])
        prompt_log.compress(folder)
        with gzip.open(folder / prompt_log.GZ_NAME, "rt") as fh:
            self.assertEqual(len(fh.read().splitlines()), 3)

    def test_compression_cut_short_loses_nothing(self) -> None:
        folder = Path(tempfile.mkdtemp())
        with gzip.open(folder / (prompt_log.GZ_NAME + ".partial"), "wt") as fh:
            fh.write('{"n": 1}\n')
        prompt_log.reopen(folder)  # the plain log was already removed: keep the partial
        self.assertEqual((folder / prompt_log.LOG_NAME).read_text(), '{"n": 1}\n')


class SeasonCtlTest(unittest.TestCase):
    def setUp(self) -> None:
        import importlib.util

        root = Path(__file__).resolve().parents[2]
        spec = importlib.util.spec_from_file_location("season_ctl_under_test", root / "scripts" / "season_ctl.py")
        self.ctl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.ctl)
        self.base = Path(tempfile.mkdtemp())
        patcher = patch.object(season_run, "seasons_dir", return_value=self.base)
        patcher.start()
        self.addCleanup(patcher.stop)

    def season(self, **record) -> Path:
        folder = self.base / "20261129-043012-deepseek_test"
        folder.mkdir()
        season_run.write(folder, {"launch": {}, "history": [], **record})
        return folder

    def test_stop_without_a_runner_ends_it_and_writes_the_scorecard(self) -> None:
        folder = self.season(status="waiting")
        with patch("backend.live_season.finalize_unfinished") as fin, patch("builtins.print"):
            self.assertEqual(self.ctl.stop(folder.name, "danny", "test"), 0)
        record = season_run.read(folder)
        self.assertEqual(record["status"], "stopped")
        self.assertEqual(record["stop"]["by"], "danny")
        fin.assert_called_once()

    def test_stop_with_a_runner_signals_it_once(self) -> None:
        folder = self.season(status="running", pid=12345)
        with patch.object(season_run, "runner_alive", return_value=True), patch.object(self.ctl.os, "kill") as kill, patch("builtins.print"):
            self.ctl.stop(folder.name, "danny", "test")
        kill.assert_called_once_with(12345, signal.SIGTERM)
        self.assertEqual(season_run.read(folder)["status"], "running")  # the runner settles it after its step

    def test_hold_then_resume(self) -> None:
        folder = self.season(status="waiting")
        with patch("builtins.print"):
            self.ctl.stop(folder.name, "danny", "credit", hold=True)
            self.assertEqual(season_run.read(folder)["status"], "held")
            self.ctl.resume(folder.name, "danny")
        record = season_run.read(folder)
        self.assertEqual(record["status"], "waiting")
        self.assertIsNone(record["hold"])

    def test_resume_never_sets_a_running_season_to_waiting(self) -> None:
        # a hold waits for the step in flight; a resume then must not let the supervisor start a second runner
        folder = self.season(status="running", pid=12345, hold={"by": "danny"})
        with patch.object(season_run, "runner_alive", return_value=True), patch("builtins.print"):
            self.assertEqual(self.ctl.resume(folder.name, "danny"), 0)
            record = season_run.read(folder)
            self.assertEqual((record["status"], record["hold"], record["pid"]), ("running", None, 12345))
            self.assertEqual(self.ctl.resume(folder.name, "danny"), 1)  # simply running: nothing to resume
        self.assertEqual(season_run.read(folder)["status"], "running")

    def test_adopt_gives_an_old_season_a_held_record(self) -> None:
        folder = self.base / "20261129-043012-deepseek_test"
        folder.mkdir()
        (folder / "season.db").write_bytes(b"")
        with patch("builtins.print"):
            self.ctl.adopt(folder.name, "claude-code", "deepseek_test", 82007, 1e6, ["AGENT_SURVIVOR_FAST_BENCHMARK=1", "LLM_PROVIDER=openrouter"])
        record = season_run.read(folder)
        self.assertEqual(record["status"], "held")  # nothing resumes until an operator says so
        self.assertEqual(record["launch"]["env"]["SURVIVOR_SEASON_SEED"], "82007")
        self.assertEqual(record["launch"]["env"]["AGENT_SURVIVOR_FAST_BENCHMARK"], "1")
        with self.assertRaises(SystemExit):
            self.ctl.adopt(folder.name, "x", "deepseek_test", 1, 1, [])  # never twice

    def test_names_outside_the_seasons_folder_are_refused(self) -> None:
        with self.assertRaises(SystemExit):
            self.ctl._folder("../x")


if __name__ == "__main__":
    unittest.main()
