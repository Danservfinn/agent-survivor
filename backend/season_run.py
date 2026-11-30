"""Keep every season running to its end, whatever stops its process.

Each season folder holds run.json: how the season was started (cast, seed,
caps, entry, the game switches in force) and where its run stands. The game
itself is already safe to stop: season.db commits one whole step at a time
and a step cut short leaves nothing behind (turn_controller.advance_turn), so
a season resumes at the step it was on, with the same seed and switches.

Why (2026-11-29): a bot had season 20261129-043012 killed during its jury
questions, and nothing could finish it. A paid season must survive a kill, a
crash, a restart, a reboot, an outage and an empty account.

Statuses in run.json:
  running   a runner process owns it (pid, progress_at)
  waiting   off until resume_after: a provider outage, no credit, or its
            runner stopped without being told to by season_ctl
  held      an operator paused it (scripts/season_ctl.py hold); it resumes
            only on season_ctl resume
  finished  the season has a winner (scorecard.json)
  ended     a scorecard but no winner: the spending cap or the round limit
  stopped   an operator ended it (season_ctl stop)
  failed    it could not finish: a crash loop, or an outage or empty account
            that lasted past WAIT_LIMIT_S

The supervisor (supervise(), called by the API's dispatcher every
entry_queue.TICK_S seconds; the API is a launchd KeepAlive service) resumes
any season whose runner died or whose wait is over, and stops a runner that
has made no progress for STALL_S. A raw kill is therefore not a way to end a
season: only season_ctl stop is, and it records who and why.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

RUN_NAME = "run.json"
FINAL = ("finished", "ended", "stopped", "failed")
ACTIVE = ("running", "waiting", "held")

STALL_S = float(os.environ.get("SURVIVOR_STALL_SECONDS", str(45 * 60)))  # no model call finished for this long: restart the runner
STEP_LIMIT_S = float(os.environ.get("SURVIVOR_STEP_LIMIT_SECONDS", str(3 * 3600)))  # no step committed for this long, calls or not: restart
WAIT_LIMIT_S = float(os.environ.get("SURVIVOR_WAIT_LIMIT_SECONDS", str(12 * 3600)))  # outage or empty account: give up after this
CRASH_LIMIT = 3  # resumes that die on the same step before the season fails
OUTAGE_RETRY_S = 600  # a provider outage: try again in 10 minutes
CREDIT_RETRY_S = 900  # not enough OpenRouter credit: look again in 15 minutes
SIGNAL_RETRY_S = 30  # the runner was signalled by something other than season_ctl
CRASH_BACKOFF_S = (30, 120, 600)

# settings that change how a game plays; a resumed season runs under the ones it started with
GAME_ENV = (
    "LLM_PROVIDER",
    "AGENT_SURVIVOR_FAST_BENCHMARK",
    "SURVIVOR_SEASON_SEED",
    "SURVIVOR_FIRST_LADDER_LEVEL",
    "SURVIVOR_STRATEGY_CHALLENGES",
    "SURVIVOR_TRIBES",
    "SURVIVOR_SECRET_BALLOT",
    "SURVIVOR_PUZZLES",
    "SURVIVOR_PROMPT_PROFILE",
    "SURVIVOR_PARALLEL_CALLS",
    "SURVIVOR_JURY_RULE",
    "SURVIVOR_INNER_LIFE",
    "SURVIVOR_HOST_QUESTIONS",
    "SURVIVOR_FEELINGS",
    "SURVIVOR_ADVANTAGES",
    "SURVIVOR_STRATEGY_JUDGES",
    "OPENROUTER_TIMEOUT_SECONDS",
)


# --- the record ---------------------------------------------------------

def path(season_dir: Path) -> Path:
    return Path(season_dir) / RUN_NAME


def read(season_dir: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path(season_dir).read_text())
    except (OSError, ValueError):
        return None


def write(season_dir: Path, record: dict[str, Any]) -> dict[str, Any]:
    """Write atomically: a reader never sees half a record."""
    record = {**record, "updated_at": time.time()}
    target = path(season_dir)
    tmp = target.with_name(f".{RUN_NAME}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(record, indent=2))
    os.replace(tmp, target)
    return record


def update(season_dir: Path, **fields: Any) -> dict[str, Any]:
    return write(season_dir, {**(read(season_dir) or {}), **fields})


def event(season_dir: Path, kind: str, **fields: Any) -> dict[str, Any]:
    """Append to the run's history (kept in run.json; the report shows resumes)."""
    record = read(season_dir) or {}
    history = list(record.get("history") or [])
    history.append({"at": time.time(), "kind": kind, **fields})
    return write(season_dir, {**record, "history": history[-200:]})


def game_env() -> dict[str, str | None]:
    return {name: os.environ.get(name) for name in GAME_ENV}


def apply_env(saved: dict[str, str | None]) -> None:
    for name in GAME_ENV:
        value = (saved or {}).get(name)
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def seasons_dir() -> Path:
    from .live_season import SEASONS_DIR

    return Path(SEASONS_DIR)


def supervised(base: Path | None = None) -> list[Path]:
    """Season folders with a run record, oldest first."""
    base = base or seasons_dir()
    if not base.exists():
        return []
    return sorted(p for p in base.iterdir() if p.is_dir() and path(p).exists())


def active(base: Path | None = None) -> list[tuple[Path, dict[str, Any]]]:
    """Seasons that have not reached an end: no other season may start while one exists."""
    out = []
    for folder in supervised(base):
        record = read(folder) or {}
        if record.get("status") in ACTIVE:
            out.append((folder, record))
    return out


# --- alerts ---------------------------------------------------------------

def alert(text: str, season_dir: Path | None = None) -> None:
    """Tell the operator. Always logged to seasons/alerts.log; also sent through
    SURVIVOR_ALERT_CMD (it gets the text on stdin) when that is set. Never raises."""
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {season_dir.name + ': ' if season_dir else ''}{text}"
    try:
        base = seasons_dir()
        base.mkdir(parents=True, exist_ok=True)
        with (base / "alerts.log").open("a") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    command = os.environ.get("SURVIVOR_ALERT_CMD")
    if command:
        try:
            subprocess.run([command], input=("Agent Survivor: " + line).encode(), timeout=30, capture_output=True)
        except Exception as exc:  # noqa: BLE001 - an alert must never break a season
            print(f"alert command failed: {type(exc).__name__}")


# --- credit -------------------------------------------------------------

def credit_left_usd() -> float | None:
    """OpenRouter credit left on the season's key (a free call); None when it cannot be read."""
    import urllib.request

    key = os.environ.get("OPENROUTER_API_KEY") or ""
    if not key.startswith("sk-or-"):
        return None  # no real key (tests use a stub): nothing to ask
    try:
        request = urllib.request.Request("https://openrouter.ai/api/v1/credits", headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8")).get("data") or {}
        return float(data["total_credits"]) - float(data["total_usage"])
    except Exception:  # noqa: BLE001 - cannot tell; the caller decides
        return None


def credit_floor_usd() -> float:
    """Below this a season waits rather than spend: other products share the key (Parse)."""
    try:
        return float(os.environ.get("SURVIVOR_CREDIT_FLOOR_USD", "2"))
    except ValueError:
        return 2.0


# --- the runner side --------------------------------------------------------

class StopRequest:
    """Set by a signal handler; checked between steps. A second signal stops at once."""

    def __init__(self) -> None:
        self.signal: int | None = None

    def __bool__(self) -> bool:
        return self.signal is not None

    def install(self) -> None:
        def handler(signum, _frame):  # noqa: ANN001
            if self.signal is not None:
                raise KeyboardInterrupt(f"second signal {signum}")  # the step in flight is rolled back
            self.signal = signum
            print(f"runner: signal {signum}; stopping after the current step", flush=True)

        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(signum, handler)


STOP = StopRequest()
CURRENT: dict[str, Path | None] = {"dir": None}  # the season this process is running


# fields the launching script wants on the record from the first claim (e.g. public_ledger), so a
# hard kill before the script's own bookkeeping cannot lose them
LAUNCH_FIELDS: dict[str, Any] = {}
HEARTBEAT_EVERY_S = 30.0
_last_beat = {"at": 0.0}


def pid_started(pid: int) -> str | None:
    """When the process started, as `ps` prints it: with the pid, the identity of one process."""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001
        return None
    return out or None


def claim(season_dir: Path, **fields: Any) -> dict[str, Any]:
    """The runner owns the season now."""
    now = time.time()
    CURRENT["dir"] = Path(season_dir)
    return update(season_dir, status="running", pid=os.getpid(), pid_started=pid_started(os.getpid()), host=os.uname().nodename,
                  claimed_at=now, progress_at=now, call_at=now, resume_after=None, launching=False, **LAUNCH_FIELDS, **fields)


def heartbeat() -> None:
    """Called after every model call: the runner is alive and working, even inside one long step
    (a council of twelve speakers is one step). At most one write every HEARTBEAT_EVERY_S."""
    season_dir = CURRENT["dir"]
    now = time.time()
    if season_dir is None or now - _last_beat["at"] < HEARTBEAT_EVERY_S:
        return
    _last_beat["at"] = now
    try:
        update(season_dir, call_at=now)
    except OSError:
        pass


def after_exit(season_dir: Path, outcome: dict[str, Any]) -> dict[str, Any]:
    """What the runner leaves in run.json when it returns. outcome is run_live_season's result."""
    record = read(season_dir) or {}
    now = time.time()
    if record.get("stop"):
        return update(season_dir, status="stopped", pid=None, ended_at=now)
    if record.get("hold"):
        event(season_dir, "held", by=record["hold"].get("by"), reason=record["hold"].get("reason"))
        return update(season_dir, status="held", pid=None)
    if outcome.get("ok") and outcome.get("final"):
        status = "finished" if outcome.get("finished") else "ended"
        return update(season_dir, status=status, pid=None, ended_at=now)
    wait = outcome.get("wait")
    if wait:
        first = record.get("waiting_since") or now
        if now - first > WAIT_LIMIT_S:
            event(season_dir, "failed", reason=f"{wait['why']} lasted past {WAIT_LIMIT_S / 3600:.0f} hours")
            alert(f"season failed: {wait['why']} lasted past {WAIT_LIMIT_S / 3600:.0f} hours", season_dir)
            return update(season_dir, status="failed", pid=None, failure=wait["why"], ended_at=now)
        if not record.get("waiting_since"):
            alert(f"season paused: {wait['why']}; it resumes on its own", season_dir)
        event(season_dir, "waiting", why=wait["why"], kind_of_wait=wait["kind"])
        return update(season_dir, status="waiting", pid=None, resume_after=now + wait["retry_s"], waiting_since=first, wait_kind=wait["kind"], wait_why=wait["why"])
    if STOP:
        event(season_dir, "signalled", signal=STOP.signal)
        return update(season_dir, status="waiting", pid=None, resume_after=now + SIGNAL_RETRY_S, wait_kind="signal", wait_why=f"runner got signal {STOP.signal} without a season_ctl stop")
    return died(season_dir, outcome.get("error") or "the runner stopped unexpectedly")


def died(season_dir: Path, why: str) -> dict[str, Any]:
    """The runner crashed or vanished: resume after a back-off, or fail after CRASH_LIMIT on one step."""
    record = read(season_dir) or {}
    now = time.time()
    step = _db_position(season_dir)
    crashes = [h for h in record.get("history") or [] if h.get("kind") == "died" and h.get("position") == step]
    event(season_dir, "died", why=why[:300], position=step)
    if len(crashes) + 1 >= CRASH_LIMIT:
        alert(f"season failed: its runner died {CRASH_LIMIT} times at the same step ({why[:120]})", season_dir)
        return update(season_dir, status="failed", pid=None, failure=f"crashed {CRASH_LIMIT} times at one step", ended_at=now)
    delay = CRASH_BACKOFF_S[min(len(crashes), len(CRASH_BACKOFF_S) - 1)]
    return update(season_dir, status="waiting", pid=None, resume_after=now + delay, wait_kind="crash", wait_why=why[:300])


def _db_position(season_dir: Path) -> str | None:
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{Path(season_dir) / 'season.db'}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute("SELECT current_round, phase_step, turn_index FROM GameState WHERE season_id = 1").fetchone()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return None
    return f"{row[0]}:{row[1]}:{row[2]}" if row else None


# --- the supervisor -----------------------------------------------------------

def runner_alive(record: dict[str, Any], season_dir: Path) -> bool:
    """The recorded pid is a live runner for this season (not a reused pid)."""
    pid = record.get("pid")
    if not pid:
        return False
    if record.get("host") and record["host"] != os.uname().nodename:
        return True  # another machine's runner: never judge it from here
    if int(pid) == os.getpid():
        return True  # a season run inside this process (the operator API route)
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    if record.get("pid_started"):
        # the same process that claimed the season, whatever script started it (a season run by
        # run_comparison_season.py was once taken for dead and resumed under a second runner)
        started = pid_started(int(pid))
        return started is None or started == record["pid_started"]
    try:
        command = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
    except Exception:  # noqa: BLE001 - cannot tell: assume it is ours
        return True
    return "run_public_season.py" in command


LAUNCH_GRACE_S = 180  # a resumed runner has this long to claim its season


def runner_path() -> str:
    return str(Path(__file__).resolve().parent.parent / "scripts" / "run_public_season.py")


def launch_resume(season_dir: Path) -> None:
    base = Path(season_dir).parent
    with open(base / "runner.log", "ab") as log:
        subprocess.Popen(
            [sys.executable, runner_path(), "--resume", str(season_dir)],
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=dict(os.environ),
        )


def launch_finalize(season_dir: Path) -> None:
    base = Path(season_dir).parent
    with open(base / "runner.log", "ab") as log:
        subprocess.Popen(
            [sys.executable, runner_path(), "--finalize", str(season_dir)],
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=dict(os.environ),
        )


def supervise(
    *,
    base: Path | None = None,
    launch: Callable[[Path], None] | None = None,
    finalize: Callable[[Path], None] | None = None,
    now: float | None = None,
) -> list[str]:
    """One pass: keep every unfinished season moving. Returns what it did."""
    launch = launch or launch_resume
    finalize = finalize or launch_finalize
    now = time.time() if now is None else now
    did: list[str] = []
    live_runner = False
    for folder, record in active(base):
        status = record.get("status")
        if status == "running":
            if record.get("launching") and not record.get("pid"):
                if now - float(record.get("claimed_at") or now) < LAUNCH_GRACE_S:
                    live_runner = True  # starting up
                    continue
                died(folder, "the resumed runner never started")
                did.append(f"{folder.name}: resume never started, retry scheduled")
                continue
            if runner_alive(record, folder):
                live_runner = True
                stepped = float(record.get("progress_at") or record.get("claimed_at") or now)
                called = max(stepped, float(record.get("call_at") or 0))
                if now - called > STALL_S or now - stepped > STEP_LIMIT_S:
                    why = (f"no model call finished for {STALL_S / 60:.0f} minutes" if now - called > STALL_S
                           else f"no step finished for {STEP_LIMIT_S / 3600:.0f} hours")
                    did.append(f"{folder.name}: stalled, stopping its runner")
                    _terminate(int(record["pid"]))
                    died(folder, why)
                continue
            died(folder, "the runner process is gone")
            did.append(f"{folder.name}: runner gone, resume scheduled")
            continue
    if live_runner:
        return did
    for folder, record in active(base):
        if record.get("status") != "waiting":
            continue
        if record.get("resumable") is False:
            update(folder, status="failed", failure=record.get("not_resumable_because") or "cannot resume", ended_at=now, finalizing=True)
            alert(f"season failed: it stopped and cannot resume ({record.get('not_resumable_because')})", folder)
            finalize(folder)
            did.append(f"{folder.name}: not resumable, failed")
            continue
        if float(record.get("resume_after") or 0) > now:
            continue
        # claimed here so the next tick never launches it twice; the runner claims it again
        update(folder, status="running", pid=None, claimed_at=now, progress_at=now, resume_after=None, launching=True)
        event(folder, "resumed", after=record.get("wait_kind"))
        launch(folder)
        did.append(f"{folder.name}: resumed after {record.get('wait_kind')}")
        break  # one season at a time
    for folder in supervised(base):
        record = read(folder) or {}
        if record.get("status") in ("stopped", "failed") and not (folder / "scorecard.json").exists() and not record.get("finalizing"):
            update(folder, finalizing=True)
            finalize(folder)
            did.append(f"{folder.name}: writing its final scorecard")
    return did


def _terminate(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
        time.sleep(1)
        os.kill(pid, signal.SIGTERM)  # the second signal stops at once; the step in flight rolls back
        time.sleep(5)
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
