"""Operator-only live benchmark season runner.

Runs one complete season with real OpenRouter calls: every conversation,
confessional, vote, jury decision, and challenge attempt is a live model
call, graded by the deterministic challenge bank. Hard caps:

  MAX_LIVE_CALLS       (default 2500)
  MAX_COST_CENTS       (default 5000 = $50)

Seasons run on a dedicated per-season database under artifacts/seasons/ and
write a scorecard via benchmark_scoring. The public demo button cannot reach
this module; the API route requires the operator token.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from . import database, prompt_log, rules_changelog, season_run
from .benchmark_scoring import score_season
from .database import seed_demo
from . import careers, integrity, playbooks
from .model_rosters import EntryError, entry_agents, table_agents, validate_entry
from .demo_harness import _run_lock as _shared_run_lock
from .llm_config import PROVIDER_OPENROUTER, live_llm_provider, should_use_live_llm
from .turn_controller import FIRST_LEVEL_BY_ROSTER, auto_run_to_end

SEASONS_DIR = Path(__file__).resolve().parent.parent / "artifacts" / "seasons"

MAX_ROUNDS = 20
MAX_TURNS = 2500
MAX_LIVE_CALLS = 2500
MAX_COST_CENTS = float(os.environ.get("SURVIVOR_MAX_COST_CENTS", "5000"))

ALLOWED_ROSTERS = ("frontier_live_8", "cheap_recent_openrouter", "lab_mix_openrouter", "frontier_pair_test", "deepseek_test", "top_tier_openrouter")

# shared with demo_harness: both swap database.DATABASE_PATH process-wide, so
# only one season (demo or live) may run at a time
_run_lock = _shared_run_lock
_current: dict[str, Any] = {"status": "idle", "started_at": None, "report": None}


def current_status() -> dict[str, Any]:
    return dict(_current)


def latest_season_dir() -> Path | None:
    if not SEASONS_DIR.exists():
        return None
    dirs = sorted(p for p in SEASONS_DIR.iterdir() if p.is_dir())
    return dirs[-1] if dirs else None


def latest_report() -> dict[str, Any]:
    """Scorecard of the newest season with a result. Aborted runs leave a season
    dir with no scorecard, and interrupted runs are skipped; neither may hide
    the last real result."""
    if not SEASONS_DIR.exists():
        return {"ok": False, "error": "no live seasons recorded"}
    for season_dir in sorted((p for p in SEASONS_DIR.iterdir() if p.is_dir()), reverse=True):
        report_path = season_dir / "scorecard.json"
        if not report_path.exists() or (season_dir / "entry.json").exists():
            continue  # no result yet, or a paid entry's season (never the site's "latest")
        from . import season_visibility

        if not season_visibility.listed(season_dir):
            continue  # hidden (unlisted or withdrawn): never the site's "latest"
        try:
            report = json.loads(report_path.read_text())
        except Exception as exc:
            return {"ok": False, "error": f"scorecard unreadable: {exc}"}
        if report.get("interrupted"):
            continue  # a provider outage stopped it; it is not a result
        return report
    return {"ok": False, "error": "no live season has a scorecard"}


def mark_private(season_dir: Path) -> bool:
    """A season started from the site's button is private to the visitor who started
    it (Danny, 2026-11-30): unlisted from its first moment, opened only by the key the
    button was given (SURVIVOR_SEASON_KEY in the runner's environment). True when marked."""
    run_key = os.environ.get("SURVIVOR_SEASON_KEY") or ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", run_key):
        return False
    from . import season_visibility

    season_visibility._write(season_dir, {"state": "unlisted", "token": run_key, "embargo": False})
    return True


def _write_season_report(season_dir: Path) -> None:
    """Save report.json and report.html beside the season database. The season's
    result is already on disk, so a report failure is logged and never raised."""
    try:
        from .season_report import write_report_files

        write_report_files(
            season_dir,
            contact_url=os.environ.get("SURVIVOR_REPORT_CONTACT_URL"),
            site_url=os.environ.get("SURVIVOR_PUBLIC_URL"),
            handle=None,  # no X handle on the report (Danny, 2026-11-30)
        )
    except Exception as exc:
        print(f"season report failed for {season_dir.name}: {exc}")


def _entry_record(db_path: Path, record: dict[str, Any], season_seed: int) -> dict[str, Any]:
    """entry.json: who the entry is and which seat it took, with the agent id
    it got after seating (seats are shuffled by the seed)."""
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT agent_id, pseudonym FROM Agents WHERE model_id = ? AND display_name = ?",
            (record["model_id"], record["name"]),
        ).fetchone()
    finally:
        conn.close()
    return {**record, "agent_id": row[0] if row else None, "alias": row[1] if row else None, "season_seed": season_seed, "maker": "Community"}


def _variable_price(model_id: str) -> bool:
    from .live_cost import get_pricing_table

    try:
        return bool((get_pricing_table().get(model_id) or {}).get("variable"))
    except Exception:  # noqa: BLE001 - no catalog: the cost estimate refuses unpriced models
        return False


def _table_record(db_path: Path, seats: list[dict[str, Any]], season_seed: int) -> dict[str, Any]:
    """entries.json: every seat with its season agent id and alias. Entry seats
    carry their entry and agent references and playbook hash, never its text."""
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    try:
        rows = {
            (model_id, name): (agent_id, alias)
            for agent_id, alias, model_id, name in conn.execute("SELECT agent_id, pseudonym, model_id, display_name FROM Agents")
        }
    finally:
        conn.close()
    out = []
    for seat in seats:
        agent_id, alias = rows.get((seat["model_id"], seat["name"]), (None, None))
        keep = (
            ("seat", "entry_id", "agent_ref", "version", "owner_ref", "name", "model_id", "playbook_sha256")
            if seat["seat"] == "entry"
            else ("seat", "name", "model_id")
        )
        out.append({"agent_id": agent_id, "alias": alias, **{k: seat.get(k) for k in keep}})
    return {"season_seed": season_seed, "seats": out}


def run_live_season(
    *,
    roster: str = "frontier_live_8",
    season_seed: int | None = None,
    max_cost_cents: float | None = None,
    max_live_calls: int | None = None,
    entry: dict[str, Any] | None = None,
    entries: list[dict[str, Any]] | None = None,
    rated: bool | None = None,
    known_cast: bool = False,
    resume: Path | str | None = None,
) -> dict[str, Any]:
    """Run one full live season. Operator-only; never call from public routes.

    entry: a paid entry, {"model_id", "name", "entry_id"}: the buyer's
    OpenRouter model takes one lab_mix seat (model_rosters.entry_agents).
    The season folder ends in -lab_mix_entry and holds entry.json (no secrets).

    entries: a table of 1 to 10 agents, each {"entry_id", "agent_ref",
    "version", "name", "model_id", "playbook", "playbook_sha256"}; house
    models fill the other seats (model_rosters.table_agents). Each playbook
    goes into its own seat's prompts only (backend/playbooks.py) and is never
    stored; entries.json records only its sha256.

    resume: a season folder whose run stopped before the end (its run.json);
    the season continues at the step it was on, under the settings it started
    with (backend/season_run.py). Everything else is then read from run.json.

    A run that pauses (a signal, a provider outage, too little credit) returns
    {"ok": False, "paused": ...} and writes no scorecard: the supervisor
    resumes it. Only a season that ends writes scorecard.json.
    """
    resume_dir = Path(resume) if resume is not None else None
    record: dict[str, Any] | None = None
    if resume_dir is not None:
        record = season_run.read(resume_dir)
        if not record or not record.get("launch"):
            return {"ok": False, "error": f"{resume_dir.name}: no run record to resume from"}
        if record.get("resumable") is False:
            return {"ok": False, "error": f"{resume_dir.name}: cannot resume ({record.get('not_resumable_because')})"}
        if record.get("status") in season_run.FINAL:
            return {"ok": False, "error": f"{resume_dir.name}: already {record['status']}"}
        launch = record["launch"]
        roster = launch["roster"]
        season_seed = launch.get("season_seed")
        max_cost_cents = launch.get("max_cost_cents")
        max_live_calls = launch.get("max_live_calls")
        rated = launch.get("rated")
        known_cast = bool(launch.get("known_cast"))
    elif roster not in ALLOWED_ROSTERS:
        return {"ok": False, "error": f"roster must be one of {ALLOWED_ROSTERS}"}
    if resume_dir is None:
        if entry is not None and entries is not None:
            return {"ok": False, "error": "pass entry or entries, not both"}
        if known_cast and entries is None:
            return {"ok": False, "error": "a known-cast season seats a table: pass entries"}
        if entry is not None or entries is not None:
            if roster != "lab_mix_openrouter":
                return {"ok": False, "error": "an entry plays the lab_mix_openrouter roster"}
            try:
                for item in [entry] if entry is not None else entries:
                    validate_entry(item)
                    if item.get("playbook"):
                        playbooks.check(item["playbook"], item.get("playbook_sha256"))
                    if _variable_price(item["model_id"]):
                        raise EntryError(f"{item['model_id']} has a variable price")
            except (EntryError, playbooks.PlaybookError) as exc:
                return {"ok": False, "error": f"entry: {exc}"}
            # known cast is an unranked format; any other entry season is rated
            rated = False if known_cast else (True if rated is None else rated)
            problems = integrity.check_table([entry] if entry is not None else entries, rated=rated)
            if problems:
                return {"ok": False, "error": "integrity: " + "; ".join(p["message"] for p in problems), "problems": problems}
            if season_seed is None:
                # the seat an entry takes is chosen by the seed, so fix one now
                season_seed = secrets.randbelow(2**31 - 1) + 1

    acquired = _run_lock.acquire(blocking=False)
    if not acquired:
        return {"ok": False, "error": "a live season is already running"}

    _current.update(status="running", started_at=time.time(), report=None)
    original_path = database.DATABASE_PATH
    original_env = season_run.game_env()
    season_dir: Path | None = None
    try:
        if not should_use_live_llm() or live_llm_provider() != PROVIDER_OPENROUTER:
            return {
                "ok": False,
                "error": (
                    "Live OpenRouter provider is not active in this process "
                    f"(provider={live_llm_provider()}). Set LLM_PROVIDER=openrouter and restart."
                ),
            }

        entry_record = None
        table_record = None
        if resume_dir is not None:
            season_dir = resume_dir
            season_id = season_dir.name.split("-", 2)[0] + "-" + season_dir.name.split("-", 2)[1]
            db_path = season_dir / "season.db"
            season_run.apply_env(record["launch"].get("env") or {})
            database.DATABASE_PATH = db_path
            if (season_dir / "entry.json").exists():
                entry_record = json.loads((season_dir / "entry.json").read_text())
            if (season_dir / "entries.json").exists():
                table_record = json.loads((season_dir / "entries.json").read_text())
            season_run.claim(season_dir)
            season_run.event(season_dir, "resume_started", position=season_run._db_position(season_dir))
        else:
            season_id = time.strftime("%Y%m%d-%H%M%S")
            season_dir = SEASONS_DIR / f"{season_id}-{'lab_mix_entry' if entry is not None or entries is not None else roster}"
            season_dir.mkdir(parents=True, exist_ok=True)
            db_path = season_dir / "season.db"
            mark_private(season_dir)

            if season_seed is not None:
                os.environ["SURVIVOR_SEASON_SEED"] = str(season_seed)
            # a frontier roster starts the challenge ladder at its top level
            if roster in FIRST_LEVEL_BY_ROSTER and original_env.get("SURVIVOR_FIRST_LADDER_LEVEL") is None:
                os.environ["SURVIVOR_FIRST_LADDER_LEVEL"] = str(FIRST_LEVEL_BY_ROSTER[roster])

            database.DATABASE_PATH = db_path
            has_playbook = False
            if entry is not None:
                agents, entry_record = entry_agents(entry, season_seed)
                seed_demo(reset=True, path=db_path, roster_preset=roster, agents=agents)
                entry_record = _entry_record(db_path, entry_record, season_seed)
                (season_dir / "entry.json").write_text(json.dumps(entry_record, indent=2))
                if entry.get("playbook") and entry_record.get("agent_id"):
                    playbooks.register(entry_record["agent_id"], entry["playbook"], entry.get("playbook_sha256"))
                    has_playbook = True
            elif entries is not None:
                agents, seats = table_agents(entries, season_seed, known_cast=known_cast)
                seed_demo(reset=True, path=db_path, roster_preset=roster, agents=agents)
                table_record = _table_record(db_path, seats, season_seed)
                table_record.update(rated=rated, known_cast=known_cast)
                if known_cast:
                    careers.store_cast_records(db_path, table_record["seats"], SEASONS_DIR)
                (season_dir / "entries.json").write_text(json.dumps(table_record, indent=2))
                by_name = {seat["name"]: seat["agent_id"] for seat in table_record["seats"]}
                for item in entries:
                    if item.get("playbook"):
                        playbooks.register(by_name[validate_entry(item)["name"]], item["playbook"], item.get("playbook_sha256"))
                        has_playbook = True
            else:
                seed_demo(reset=True, path=db_path, roster_preset=roster)
            # why a season could not resume after its process died
            not_resumable = None
            if has_playbook:
                not_resumable = "an owner's private playbook is never stored"
            elif os.environ.get("SURVIVOR_BYOK") == "1":
                not_resumable = "it ran on a visitor's own OpenRouter key, which is never stored"
            season_run.write(
                season_dir,
                {
                    "season": season_dir.name,
                    "launch": {
                        "roster": roster,
                        "season_seed": season_seed,
                        "max_cost_cents": max_cost_cents,
                        "max_live_calls": max_live_calls,
                        "rated": rated,
                        "known_cast": known_cast,
                        "kind": "entry" if entry is not None else "table" if entries is not None else "house",
                        "env": season_run.game_env(),
                        "rules_version": rules_changelog.current_version(),
                        "rules_fingerprint": rules_changelog.fingerprint(),
                        "started_at": time.time(),
                    },
                    "resumable": not_resumable is None,
                    "not_resumable_because": not_resumable,
                    "history": [],
                },
            )
            season_run.claim(season_dir)

        cap_cents = max_cost_cents if max_cost_cents is not None else MAX_COST_CENTS
        resumed_from = (record or {}).get("caps") if record else None
        if record is not None and not resumed_from:
            # a season stopped before run records kept their caps: count what it has played
            resumed_from = _caps_from_db(db_path, season_dir)

        last_round = {"seen": None}

        def should_pause(game: dict[str, Any]) -> dict[str, Any] | None:
            if season_run.STOP:
                return {"kind": "signal", "why": f"signal {season_run.STOP.signal}"}
            current = season_run.read(season_dir) or {}
            if current.get("stop") or current.get("hold"):
                return {"kind": "operator", "why": "season_ctl"}
            if game.get("current_round") != last_round["seen"]:
                last_round["seen"] = game.get("current_round")
                if os.environ.get("SURVIVOR_BYOK") != "1":
                    left = season_run.credit_left_usd()
                    floor = season_run.credit_floor_usd()
                    if left is not None and left < floor:
                        return {"kind": "credit", "why": f"OpenRouter credit is ${left:.2f}, under the ${floor:.2f} floor", "retry_s": season_run.CREDIT_RETRY_S}
            return None

        def on_turn(caps: dict[str, Any]) -> None:
            try:
                # a committed step ends any earlier wait: the 12-hour wait limit counts one outage, not all of them
                season_run.update(season_dir, progress_at=time.time(), caps=caps, waiting_since=None)
            except OSError as exc:
                print(f"run record: could not save progress: {exc}")

        started = time.monotonic()
        try:
            # every model call's prompt and reply (never its private "think") goes
            # to prompts.jsonl.gz in the season folder, for the Methodology page
            with prompt_log.recording(season_dir):
                result = auto_run_to_end(
                    max_rounds=MAX_ROUNDS,
                    max_turns=MAX_TURNS,
                    max_live_calls=max_live_calls or MAX_LIVE_CALLS,
                    max_estimated_cost_cents=cap_cents,
                    resumed_from=resumed_from,
                    should_pause=should_pause,
                    on_turn=on_turn,
                )
        finally:
            # a run stopped at once (a second SIGTERM) still counts its time
            # (the first published season lost seven hours: Danny, 2026-12-01)
            elapsed = time.monotonic() - started
            try:
                season_run.update(season_dir, elapsed_s=float((season_run.read(season_dir) or {}).get("elapsed_s") or 0) + elapsed)
            except OSError as exc:
                print(f"run record: could not save the time run: {exc}")
        season_run.update(season_dir, caps=result.get("caps") or {})

        wait = None
        if result.get("paused"):
            paused = result["paused"]
            if paused["kind"] == "credit":
                wait = {"kind": "credit", "why": paused["why"], "retry_s": paused["retry_s"]}
        elif result.get("interrupted"):
            reason = str(result["interrupted"].get("reason") or "")
            if "402" in reason:
                wait = {"kind": "credit", "why": "OpenRouter refused a call for lack of credit (HTTP 402)", "retry_s": season_run.CREDIT_RETRY_S}
            else:
                model = result["interrupted"].get("model_id")
                wait = {"kind": "outage", "why": f"the provider for {model} is down", "retry_s": season_run.OUTAGE_RETRY_S}
        if wait or result.get("paused"):
            outcome = {"ok": False, "paused": result.get("paused") or result.get("interrupted"), "wait": wait, "season_dir": str(season_dir)}
            season_run.after_exit(season_dir, outcome)
            _current.update(status="idle")
            return outcome

        scorecard = _scorecard(db_path, season_dir, season_id, roster, season_seed, result, entry_record, table_record, rated)
        if scorecard["finished"]:
            # judges score each player's strategy for the report; a failure here
            # never fails the season. Their calls go in the prompt log, and the
            # scorecard is made again afterwards so its index has their scores
            try:
                from .strategy_judging import judge_season

                with prompt_log.recording(season_dir):
                    ratings = judge_season(db_path)
                scorecard = _scorecard(db_path, season_dir, season_id, roster, season_seed, result, entry_record, table_record, rated)
                scorecard["strategy_ratings"] = ratings
            except Exception as exc:  # noqa: BLE001
                print(f"strategy judging failed: {exc}")
        (season_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2))
        _write_season_report(season_dir)
        season_run.after_exit(season_dir, {"ok": True, "final": True, "finished": scorecard["finished"]})
        _current.update(status="done", report=scorecard)
        return scorecard
    except Exception as exc:
        _current.update(status="error", error=str(exc))
        if season_dir is not None and season_run.path(season_dir).exists():
            season_run.died(season_dir, f"{type(exc).__name__}: {exc}")
        raise
    finally:
        season_run.apply_env(original_env)
        database.DATABASE_PATH = original_path
        playbooks.clear()  # private text never outlives its season
        if _current["status"] == "running":
            _current.update(status="idle")
        _run_lock.release()


def _caps_from_db(db_path: Path, season_dir: Path) -> dict[str, Any]:
    """Rounds and turns a season has played, read from its database, and the calls
    its prompt log shows: the caps a season with no saved totals resumes from."""
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT current_round, turn_index FROM GameState WHERE season_id = 1").fetchone()
    finally:
        conn.close()
    totals = prompt_log.totals(season_dir) or {}
    return {
        "rounds_started": int(row[0] or 0) if row else 0,
        "turns_run": int(row[1] or 0) if row else 0,
        "estimated_live_calls": int(totals.get("calls") or 0),
        # billed dollars stand in for the estimate (the estimate runs higher)
        "estimated_cost_cents": round(float(totals.get("billed_usd") or 0) * 100, 2),
    }


def _scorecard(
    db_path: Path,
    season_dir: Path,
    season_id: str,
    roster: str,
    season_seed: Any,
    result: dict[str, Any],
    entry_record: dict[str, Any] | None,
    table_record: dict[str, Any] | None,
    rated: bool | None,
) -> dict[str, Any]:
    record = season_run.read(season_dir) or {}
    launch = record.get("launch") or {}
    resumes = [h for h in record.get("history") or [] if h.get("kind") == "resume_started"]
    scorecard = score_season(db_path)
    scorecard.update(
        {
            "ok": True,
            "mode": "live openrouter",
            "roster": roster,
            "season_id": season_id,
            "season_seed": season_seed if season_seed is not None else os.environ.get("SURVIVOR_SEASON_SEED"),
            "db": str(db_path),
            "caps": result.get("caps") or {},
            "elapsed_s": round(float(record.get("elapsed_s") or 0), 1),
            "finished": bool((result.get("state") or {}).get("game", {}).get("winner"))
            and (result.get("caps") or {}).get("cap_reached") is None
            and not result.get("interrupted"),
            "interrupted": result.get("interrupted"),
            # the rules this season was played under (backend/rules_changelog.py)
            "rules_version": rules_changelog.current_version(),
            "rules_fingerprint": rules_changelog.fingerprint(),
            "rules_switches": rules_changelog.switches_in_force(),
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()) + " UTC",
            # a season that was stopped and resumed says so, and whether the rules changed in between
            "resumes": len(resumes),
            "rules_fingerprint_at_start": launch.get("rules_fingerprint"),
            "rules_version_at_start": launch.get("rules_version"),
        }
    )
    scorecard["report_url"] = f"/report/{season_dir.name}"
    if entry_record is not None:
        scorecard["entry"] = entry_record
    if table_record is not None:
        scorecard["entries"] = table_record
        # pairs that may have played as one: for review, never penalised here
        try:
            audit = integrity.audit_season(db_path, table_record["seats"])
            (season_dir / "integrity.json").write_text(json.dumps(audit, indent=2))
            scorecard["integrity"] = {"flagged": audit["flagged"], "baseline_covote": audit["baseline_covote"]}
        except Exception as exc:  # noqa: BLE001 - an audit failure never fails the season
            print(f"integrity audit failed: {exc}")
    if entry_record is not None or table_record is not None:
        scorecard["rated"] = bool(rated)
    return scorecard


def finalize_unfinished(season_dir: Path | str) -> dict[str, Any]:
    """The scorecard and report of a season that was stopped or failed: it shows
    where the season got to, and is never anyone's result (finished is false)."""
    season_dir = Path(season_dir)
    record = season_run.read(season_dir) or {}
    if (season_dir / "scorecard.json").exists():
        return json.loads((season_dir / "scorecard.json").read_text())
    launch = record.get("launch") or {}
    db_path = season_dir / "season.db"
    original_env = season_run.game_env()
    original_path = database.DATABASE_PATH
    try:
        season_run.apply_env(launch.get("env") or {})
        database.DATABASE_PATH = db_path
        entry_record = json.loads((season_dir / "entry.json").read_text()) if (season_dir / "entry.json").exists() else None
        table_record = json.loads((season_dir / "entries.json").read_text()) if (season_dir / "entries.json").exists() else None
        season_id = "-".join(season_dir.name.split("-", 2)[:2])
        status = record.get("status")
        why = (record.get("stop") or {}).get("reason") if status == "stopped" else record.get("failure")
        result = {"caps": record.get("caps") or {}, "state": {"game": {"winner": None}}, "interrupted": {"step": None, "model_id": None, "reason": f"{status}: {why}"}}
        scorecard = _scorecard(db_path, season_dir, season_id, launch.get("roster") or "?", launch.get("season_seed"), result, entry_record, table_record, launch.get("rated"))
        scorecard.update(finished=False, ended_as=status, ended_because=why)
        (season_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2))
        _write_season_report(season_dir)
        return scorecard
    finally:
        season_run.apply_env(original_env)
        database.DATABASE_PATH = original_path
