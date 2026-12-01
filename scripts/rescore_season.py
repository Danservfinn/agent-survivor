"""Score a finished season again from its database and update scorecard.json.

    python3 scripts/rescore_season.py --season <folder> [--seasons-dir DIR] [--dry-run]

For a scorecard written before the strategy judges' scores were in (the first
published season's was written 13 seconds early: Danny, 2026-12-01). Recomputes
only what backend/benchmark_scoring.score_season derives from the database, and
fills in what the run record holds but the scorecard missed: the rules version
the season started under, and the time it ran (from its own calls, when a run
stopped at once never recorded its time). Makes no model call. Keeps the old
values in scorecard["rescored"] so the change is visible.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from backend import live_season, report_facts
    from backend.benchmark_scoring import score_season

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--season", required=True)
    parser.add_argument("--seasons-dir", default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    season_dir = Path(args.seasons_dir or live_season.SEASONS_DIR) / args.season
    path = season_dir / "scorecard.json"
    card = json.loads(path.read_text())
    if not card.get("finished"):
        print("the season is not finished")
        return 1
    fresh = score_season(season_dir / "season.db")
    launch = (json.loads((season_dir / "run.json").read_text()).get("launch") or {}) if (season_dir / "run.json").exists() else {}
    ran = report_facts.ran_s(report_facts.read_prompt_log(season_dir))
    updates = {k: fresh[k] for k in fresh if json.dumps(fresh[k], sort_keys=True, default=str) != json.dumps(card.get(k), sort_keys=True, default=str)}
    if card.get("rules_version_at_start") is None and launch.get("rules_version") is not None:
        updates["rules_version_at_start"] = launch["rules_version"]
    if ran > float(card.get("elapsed_s") or 0) + 60:
        updates["elapsed_s"] = ran
    if not updates:
        print("the scorecard is up to date")
        return 0
    print("changes:", ", ".join(sorted(updates)))
    for row in updates.get("rows") or []:
        old = next((r for r in card.get("rows") or [] if r.get("agent_id") == row.get("agent_id")), {})
        print(f"  {row['agent_id']}: index {old.get('survivor_index')} -> {row.get('survivor_index')} (scored {old.get('index_scored')} -> {row.get('index_scored')})")
    if args.dry_run:
        return 0
    card.setdefault("rescored", []).append({
        "at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()) + " UTC",
        "why": "rescored from the season database after the strategy judges' scores were stored; time run and starting rules filled in from the run record and prompt log",
        "before": {k: card.get(k) for k in updates},
    })
    card.update(updates)
    path.write_text(json.dumps(card, indent=2))
    print("scorecard.json updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
