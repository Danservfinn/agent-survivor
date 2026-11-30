"""Write each agent's story for a finished season (backend/agent_stories.py).

    python3 scripts/write_agent_stories.py --season <folder> [--seasons-dir DIR] [--only agent-09,agent-01] [--force] [--dry-run]

Costs money (one writer-model call per agent, about $0.20 each), so it runs
only when an operator asks. Reads the OpenRouter key from
~/.kublai/secrets/agent-survivor.env and never prints it. Skips agents that
already have a story unless --force. --dry-run prints each dossier's size and
the writer it would use, without calling anything. Each story is checked as it
is written; read them, then rebuild the report (scripts/build_season_report.py).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_key() -> str:
    for line in (Path.home() / ".kublai" / "secrets" / "agent-survivor.env").read_text().splitlines():
        line = line.strip()
        if line.startswith("OPENROUTER_API_KEY="):
            return line.partition("=")[2].strip().strip('"').strip("'")
    raise SystemExit("no OPENROUTER_API_KEY in the operator env file")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--season", required=True)
    parser.add_argument("--seasons-dir", default=None)
    parser.add_argument("--only", default="", help="comma-separated agent ids")
    parser.add_argument("--force", action="store_true", help="rewrite stories already on file")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    from backend import agent_stories, live_season
    from backend.season_report import build_season_report

    seasons_dir = Path(args.seasons_dir or live_season.SEASONS_DIR)
    season_dir = seasons_dir / args.season
    report = build_season_report(season_dir, seasons_dir=seasons_dir)
    if not report["season"].get("finished") and not args.dry_run:
        raise SystemExit("the season has not finished; stories are written from the whole record")
    with closing(sqlite3.connect(f"file:{season_dir / 'season.db'}?mode=ro", uri=True)) as conn:
        agents = [(r[0], r[1]) for r in conn.execute("SELECT agent_id, model_id FROM Agents ORDER BY agent_id")]
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    todo = [(a, m) for a, m in agents if (not only or a in only) and (args.force or not agent_stories.path_for(season_dir, a).exists())]

    if args.dry_run:
        for agent_id, model_id in todo:
            d = agent_stories.dossier(season_dir, agent_id, report)
            print(f"{agent_id} {d['agent']['model']}: dossier {len(json.dumps(d, ensure_ascii=False)):,} chars, writer {agent_stories.writer_for(model_id)}")
        return 0

    key = _load_key()

    def post(payload: dict) -> dict:
        request = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "X-Title": "Agent Survivor"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=600) as response:
            return json.loads(response.read().decode())

    def one(agent_id: str) -> dict:
        try:
            return agent_stories.draft(season_dir, agent_id, report, post)
        except Exception as exc:  # noqa: BLE001 - one failed story never stops the others
            return {"agent_id": agent_id, "error": f"{type(exc).__name__}: {exc}"}

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(one, [a for a, _ in todo]))
    total = 0.0
    for r in results:
        total += r.get("cost_usd") or 0
        print(json.dumps(r, ensure_ascii=False))
    print(json.dumps({"stories": len(results), "failed": sum(1 for r in results if r.get("error") or r.get("problems")), "cost_usd": round(total, 4)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
