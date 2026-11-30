"""Detached season runner. Survives API restarts.

Writes runner_status.json into the seasons dir: {"status": "running"} at
start, {"status": "done", "report": ...} at completion. The API status
endpoint prefers this flag file so status works across processes.

Every season also keeps run.json in its own folder (backend/season_run.py).
--resume <season folder> continues a season that stopped before its end, and
--finalize <season folder> writes the scorecard of one that was stopped or
failed. Both are started by the supervisor in the API's dispatcher.

A SIGTERM, SIGINT or SIGHUP stops the season after the step in flight (a
second one stops at once; that step is rolled back), and the supervisor
resumes it. Only scripts/season_ctl.py stop ends a season for good.
"""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_env_file() -> None:
    env_path = Path.home() / ".kublai" / "secrets" / "agent-survivor.env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()
os.environ.setdefault("LLM_PROVIDER", "openrouter")


def _entry_spec() -> dict | None:
    """--entry-spec <file>: a paid entry to seat (written 0600 by backend/entry_queue.py; deleted once read)."""
    if "--entry-spec" not in sys.argv:
        return None
    path = Path(sys.argv[sys.argv.index("--entry-spec") + 1])
    spec = json.loads(path.read_text())
    path.unlink(missing_ok=True)
    return spec


def _operator_run() -> dict | None:
    """--roster <preset> --cap-cents <n> [--seed <n>]: an operator test season on another
    cast (run from a shell, never from the site). It is not recorded on the
    public ledger."""
    if "--roster" not in sys.argv:
        return None
    roster = sys.argv[sys.argv.index("--roster") + 1]
    if "--cap-cents" not in sys.argv:
        raise SystemExit("--roster needs --cap-cents")
    run = {"roster": roster, "max_cost_cents": float(sys.argv[sys.argv.index("--cap-cents") + 1])}
    if "--seed" in sys.argv:
        # an operator test season may fix its seed, e.g. to get a schedule that plays given games
        run["season_seed"] = int(sys.argv[sys.argv.index("--seed") + 1])
    return run


def _path_arg(flag: str) -> Path | None:
    if flag not in sys.argv:
        return None
    return Path(sys.argv[sys.argv.index(flag) + 1]).resolve()


def _write_flag(flag: Path, payload: dict) -> None:
    try:
        flag.write_text(json.dumps(payload))
    except Exception:
        pass


def main() -> int:
    from backend import season_run
    from backend.live_season import run_live_season, finalize_unfinished, SEASONS_DIR
    from backend.public_gate import public_run_caps, record_public_run

    season_run.STOP.install()
    flag = SEASONS_DIR / "runner_status.json"
    finalize = _path_arg("--finalize")
    if finalize is not None:
        card = finalize_unfinished(finalize)
        print(f"finalized {finalize.name}: finished={card.get('finished')}")
        return 0
    resume = _path_arg("--resume")
    if resume is not None:
        record = season_run.read(resume) or {}
        started = time.time()
        _write_flag(flag, {"status": "running", "started_at": started, "entry": (record.get("launch") or {}).get("kind") == "entry", "season": resume.name, "resumed": True})
        report: dict = {"ok": False, "error": "runner crashed"}
        try:
            report = run_live_season(resume=resume)
            if report.get("ok") and record.get("public_ledger"):
                record_public_run(report)
        except BaseException as exc:  # noqa: BLE001 - a second signal or a crash: the record says what happens next
            if isinstance(exc, KeyboardInterrupt):
                season_run.after_exit(resume, {})
            report = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        _write_flag(flag, _flag_after(resume, report, started))
        return 0 if report.get("ok") else 1

    caps = public_run_caps()
    operator = _operator_run()
    if operator:
        caps = {**caps, **operator}
    entry = _entry_spec()
    started = time.time()
    _write_flag(flag, {"status": "running", "started_at": started, "entry": bool(entry)})
    report = {"ok": False, "error": "runner crashed"}
    # operator-keyed runs hit the public ledger; visitor-keyed runs
    # spend the visitor's own OpenRouter credits and stay off it.
    on_ledger = not entry and not operator and os.environ.get("SURVIVOR_BYOK") != "1"
    if on_ledger:
        # on the record from the first claim: a hard kill (reboot, OOM) must not lose it, or the
        # resumed season's cost would never reach the public ledger
        season_run.LAUNCH_FIELDS["public_ledger"] = True
    try:
        if entry:
            # a paid entry: its own cap, set from what was paid; the seat is chosen by the seed
            report = run_live_season(
                roster="lab_mix_openrouter",
                max_cost_cents=entry["cap_cents"],
                entry={"model_id": entry["model_id"], "name": entry["name"], "entry_id": entry["entry_id"]},
            )
        else:
            report = run_live_season(
                roster=caps["roster"],
                season_seed=caps["season_seed"],
                max_cost_cents=caps["max_cost_cents"],
            )
        if report.get("ok") and on_ledger:
            record_public_run(report)
    except BaseException as exc:  # noqa: BLE001 - a second signal or a crash: the record says what happens next
        current = season_run.CURRENT["dir"]
        if isinstance(exc, KeyboardInterrupt) and current is not None:
            season_run.after_exit(current, {})
        report = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    current = season_run.CURRENT["dir"]
    if on_ledger and not report.get("ok") and current is not None:
        season_run.update(current, public_ledger=True)  # recorded when a resume finishes it
    _write_flag(flag, _flag_after(current, report, started))
    return 0 if report.get("ok") else 1


def _flag_after(season_dir: Path | None, report: dict, started: float) -> dict:
    """runner_status.json once this process is done: "done" only when the season
    has ended; "waiting" while the supervisor will resume it."""
    from backend import season_run

    record = season_run.read(season_dir) if season_dir is not None else None
    if record and record.get("status") in season_run.ACTIVE:
        return {"status": "waiting", "season": season_dir.name, "run_status": record.get("status"), "resume_after": record.get("resume_after"), "why": record.get("wait_why")}
    return {"status": "done", "finished_at": time.time(), "elapsed_s": time.time() - started, "report": report}


if __name__ == "__main__":
    raise SystemExit(main())
