"""Rebuild the prompt each strategy judge was given, for a season whose judges'
calls were not logged (the first published season: Danny, 2026-12-01).

    python3 scripts/rebuild_judge_prompts.py --season <folder> [--seasons-dir DIR]

The judges read only what backend/strategy_judging.py builds from the season
database (each player's game plans, strategies and round plans), so running the
same code on the same database gives the same prompt. Writes judge-prompts.json
in the season folder, labelled as rebuilt. Makes no model call. Refuses a season
whose prompt log already holds the judges' calls, or whose database gained plan
rows after the judges scored it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from backend import live_season, report_facts, strategy_judging
    from backend.season_report import JUDGE_PROMPTS_NAME

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--season", required=True)
    parser.add_argument("--seasons-dir", default=None)
    args = parser.parse_args(argv)
    season_dir = Path(args.seasons_dir or live_season.SEASONS_DIR) / args.season
    if any(e.get("step") == "strategy_judge" for e in report_facts.read_prompt_log(season_dir)):
        print("the prompt log already holds the judges' calls; nothing to rebuild")
        return 1
    with closing(sqlite3.connect(f"file:{season_dir / 'season.db'}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rated = conn.execute("SELECT judge_model, MIN(created_at) AS at FROM StrategyRatings GROUP BY judge_model ORDER BY at").fetchall()
        if not rated:
            print("no strategy ratings in this season")
            return 1
        first = min(r["at"] for r in rated)
        for table in ("GamePlans", "Strategies", "PrivatePlans"):
            later = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE created_at >= ?", (first,)).fetchone()[0]
            if later:
                print(f"{table} has {later} rows written after the judges scored; the rebuilt prompt would not be theirs")
                return 1
        dossiers, _order = strategy_judging.strategy_dossiers(conn)
    prompt = strategy_judging.judge_prompt(dossiers)
    code = (ROOT / "backend" / "strategy_judging.py").read_bytes()
    out = {
        "rebuilt": True,
        "note": ("The judges' calls were not logged in this season. This is the prompt rebuilt from the season database "
                 "by the code that sent it (backend/strategy_judging.py); the judges' raw replies were not kept. Their "
                 "scores and reasons are in the StrategyRatings table."),
        "rebuilt_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()) + " UTC",
        "code_sha256": hashlib.sha256(code).hexdigest(),
        "judges": [
            {"model": r["judge_model"], "scored_at": r["at"],
             "messages": [{"role": "system", "content": strategy_judging.JUDGE_SYSTEM},
                          {"role": "user", "content": prompt}],
             "temperature": strategy_judging.JUDGE_TEMPERATURE, "max_tokens": strategy_judging.JUDGE_MAX_TOKENS}
            for r in rated
        ],
    }
    (season_dir / JUDGE_PROMPTS_NAME).write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(f"wrote {JUDGE_PROMPTS_NAME}: {len(rated)} judges, prompt {len(prompt)} characters")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
