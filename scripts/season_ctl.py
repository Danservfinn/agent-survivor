"""Operator control of running seasons: the only way to stop one for good.

    season_ctl.py status
    season_ctl.py stop   <season folder name> --by <who> --reason <why>
    season_ctl.py hold   <season folder name> --by <who> --reason <why>
    season_ctl.py resume <season folder name> --by <who>
    season_ctl.py replay-fire <season folder name> --by <who> --reason <why> [--dry-run]
    season_ctl.py adopt  <season folder name> --by <who> --roster <preset> --seed <n>
                         --cap-cents <n> [--env NAME=VALUE ...]

A season's runner can be killed, crash, or lose its machine; the supervisor in
the API (backend/season_run.py) resumes it at the step it was on. So killing
a runner does not end a season. "stop" does: it records who stopped it and
why, lets the step in flight finish, and writes the season's final scorecard.
A paid entry stopped this way is refunded. "hold" pauses a season until
"resume"; nothing resumes a held season on its own.

Stopping or holding someone's paid season, or any season Danny started,
needs Danny's own yes (shared rule, 2026-11-29).

"replay-fire" plays a held season's final-four fire again on the operator's
ruling (backend/fire_replay.py): everything after the final four's choice moves
to the audit table VoidedRows, and the season goes back to the fire step. It
needs Danny's own yes; resume the season afterwards.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _folder(name: str, *, adopting: bool = False) -> Path:
    from backend import season_run

    base = season_run.seasons_dir()
    folder = (base / name).resolve()
    if folder.parent != base.resolve() or not folder.is_dir():
        raise SystemExit(f"no season named {name!r} in {base}")
    if adopting:
        if season_run.path(folder).exists():
            raise SystemExit(f"{name} already has a run record")
        if not (folder / "season.db").exists():
            raise SystemExit(f"{name} has no season.db")
    elif not season_run.path(folder).exists():
        raise SystemExit(f"no supervised season named {name!r} in {base}")
    return folder


def adopt(name: str, by: str, roster: str, seed: int | None, cap_cents: float, env: list[str]) -> int:
    """Give a season that stopped before run records existed one, so it can resume.
    Its launch settings must be the ones it started with (seed, cast, switches)."""
    from backend import season_run

    folder = _folder(name, adopting=True)
    if (folder / "scorecard.json").exists():
        raise SystemExit(f"{name} already has a scorecard: it ended")
    saved: dict[str, str | None] = {k: None for k in season_run.GAME_ENV}
    for item in env:
        key, _, value = item.partition("=")
        if key not in season_run.GAME_ENV:
            raise SystemExit(f"{key} is not a game setting ({', '.join(season_run.GAME_ENV)})")
        saved[key] = value
    if seed is not None:
        saved["SURVIVOR_SEASON_SEED"] = str(seed)
    season_run.write(
        folder,
        {
            "season": folder.name,
            "launch": {"roster": roster, "season_seed": seed, "max_cost_cents": cap_cents, "max_live_calls": None, "rated": None, "known_cast": False, "kind": "house", "env": saved, "adopted_by": by},
            "resumable": True,
            "not_resumable_because": None,
            "status": "held",
            "hold": {"by": by, "reason": "adopted; resume with season_ctl resume", "at": time.time()},
            "history": [{"at": time.time(), "kind": "adopted", "by": by, "position": season_run._db_position(folder)}],
        },
    )
    print(f"{name}: adopted and held at {season_run._db_position(folder)}; run season_ctl resume to continue it")
    return 0


def status() -> int:
    from backend import season_run

    rows = []
    for folder in season_run.supervised():
        record = season_run.read(folder) or {}
        if record.get("status") in season_run.FINAL and time.time() - float(record.get("updated_at") or 0) > 7 * 86400:
            continue
        rows.append(
            {
                "season": folder.name,
                "status": record.get("status"),
                "pid": record.get("pid"),
                "alive": season_run.runner_alive(record, folder) if record.get("status") == "running" else None,
                "position": season_run._db_position(folder),
                "wait": record.get("wait_why") if record.get("status") == "waiting" else None,
                "resume_after": record.get("resume_after"),
                "stop": record.get("stop"),
                "hold": record.get("hold"),
            }
        )
    print(json.dumps(rows, indent=2))
    return 0


def _signal(record: dict) -> bool:
    pid = record.get("pid")
    if not pid:
        return False
    try:
        os.kill(int(pid), signal.SIGTERM)  # one signal: the step in flight finishes first
        return True
    except OSError:
        return False


def stop(name: str, by: str, reason: str, *, hold: bool = False) -> int:
    from backend import season_run

    folder = _folder(name)
    record = season_run.read(folder) or {}
    if record.get("status") in season_run.FINAL:
        print(f"{name} is already {record['status']}")
        return 1
    key = "hold" if hold else "stop"
    note = {"by": by, "reason": reason, "at": time.time()}
    season_run.update(folder, **{key: note})
    season_run.event(folder, f"{key}_requested", by=by, reason=reason)
    alive = record.get("status") == "running" and season_run.runner_alive(record, folder)
    if alive and _signal(record):
        print(f"{name}: {key} requested; the runner stops after the step in flight")
        return 0
    # no runner: settle it here
    if hold:
        season_run.update(folder, status="held", pid=None)
        print(f"{name}: held")
    else:
        season_run.update(folder, status="stopped", pid=None, ended_at=time.time())
        from backend.live_season import finalize_unfinished

        finalize_unfinished(folder)
        print(f"{name}: stopped, final scorecard written")
    return 0


def resume(name: str, by: str) -> int:
    from backend import season_run

    folder = _folder(name)
    record = season_run.read(folder) or {}
    if record.get("status") in season_run.FINAL:
        print(f"{name} is {record['status']}; a finished, stopped or failed season does not resume")
        return 1
    if record.get("status") == "running" and season_run.runner_alive(record, folder):
        # its runner is still working (a hold waits for the step in flight): never set it to
        # waiting, or the supervisor would start a second runner on the same season
        if record.get("hold"):
            season_run.event(folder, "hold_cancelled", by=by)
            season_run.update(folder, hold=None)
            print(f"{name}: hold cancelled; its runner keeps going")
            return 0
        print(f"{name} is running; nothing to resume")
        return 1
    season_run.event(folder, "resume_requested", by=by)
    season_run.update(folder, hold=None, status="waiting", resume_after=time.time(), wait_kind="operator", wait_why=f"resumed by {by}")
    print(f"{name}: the supervisor resumes it within a minute")
    return 0


def replay_fire(name: str, by: str, reason: str, *, dry_run: bool) -> int:
    from backend import fire_replay, season_run

    folder = _folder(name)
    record = season_run.read(folder) or {}
    if record.get("status") != "held" or season_run.runner_alive(record, folder):
        print(f"{name} must be held with its runner stopped first (season_ctl hold); it is {record.get('status')}")
        return 1
    p = fire_replay.plan(folder)
    summary = {k: p[k] for k in ("round", "voided", "back_in", "immunity", "state_after", "notebooks_matching", "viewer_after", "problems")}
    summary["notebooks"] = {aid: {"now": (v["now"] or "")[:120], "restore": (v["restore"] or "")[:120]} for aid, v in p["notebooks"].items()}
    summary["first_fire"] = p["first_fire"]["dialogue"]
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    if dry_run:
        return 0
    result = fire_replay.replay(folder, by=by, reason=reason)
    season_run.event(folder, "fire_replayed", by=by, reason=reason, voided=result["voided"], back_in=result["back_in"])
    print(f"{name}: the fire will be made again; resume it with season_ctl resume. Backup: {result['backup']}")
    return 0


def main() -> int:
    os.environ.setdefault("LLM_PROVIDER", "openrouter")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    for command in ("stop", "hold"):
        p = sub.add_parser(command)
        p.add_argument("season")
        p.add_argument("--by", required=True)
        p.add_argument("--reason", required=True)
    p = sub.add_parser("resume")
    p.add_argument("season")
    p.add_argument("--by", required=True)
    p = sub.add_parser("replay-fire")
    p.add_argument("season")
    p.add_argument("--by", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("adopt")
    p.add_argument("season")
    p.add_argument("--by", required=True)
    p.add_argument("--roster", required=True)
    p.add_argument("--seed", type=int)
    p.add_argument("--cap-cents", type=float, required=True)
    p.add_argument("--env", action="append", default=[])
    args = parser.parse_args()
    if args.command == "adopt":
        return adopt(args.season, args.by, args.roster, args.seed, args.cap_cents, args.env)
    if args.command == "status":
        return status()
    if args.command == "replay-fire":
        return replay_fire(args.season, args.by, args.reason, dry_run=args.dry_run)
    if args.command in ("stop", "hold"):
        return stop(args.season, args.by, args.reason, hold=args.command == "hold")
    return resume(args.season, args.by)


if __name__ == "__main__":
    raise SystemExit(main())
