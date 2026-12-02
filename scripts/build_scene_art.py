"""Paint a season's key scenes with an image model (backend/scene_art.py).

    python3 scripts/build_scene_art.py --season <folder> [--seasons-dir DIR] [--only idol,fire] [--dry-run]
    python3 scripts/build_scene_art.py --season <folder> --sheet agent.jpg [--sheet-player "GPT-6 Luna"]

Costs money (one image-model call per scene not already painted from the same
prompt), so it runs only when an operator asks. Reads the OpenRouter key from
~/.kublai/secrets/agent-survivor.env and never prints it. --dry-run prints the
scenes, captions and prompts without calling anything. Rebuild the report
afterwards (scripts/build_season_report.py) to show the pictures.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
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
    parser.add_argument("--only", default="", help="comma-separated scene ids to paint (others are kept as they are)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--moments", action="store_true", help="also paint each round's camp and exit pictures, for the daily pages (two more per round)")
    parser.add_argument("--sheet", default=None, help="paint a character model sheet to this file instead of the scenes")
    parser.add_argument("--sheet-player", default=None, help="model name of the player on the sheet (default: the winner)")
    parser.add_argument("--host-sheet", default=None, help="paint the host's model sheet to this file instead of the scenes")
    parser.add_argument("--teasers", action="store_true",
                        help="paint one teaser picture per day for its X post, from <teasers dir>/<season>.pictures, into --out-dir")
    parser.add_argument("--out-dir", default=None, help="with --teasers: the folder to paint into (default: <teasers dir>/<season>-art)")
    args = parser.parse_args(argv)

    from backend import live_season, scene_art, season_insights
    from backend.season_report import build_season_report

    seasons_dir = Path(args.seasons_dir or live_season.SEASONS_DIR)
    season_dir = seasons_dir / args.season
    report = build_season_report(season_dir, seasons_dir=seasons_dir)
    facts = season_insights.this_season(season_dir, report)
    only = [s.strip() for s in args.only.split(",") if s.strip()] or None
    wanted = None
    if args.teasers:
        from backend import day_teaser, episode_story

        lines = scene_art.picture_lines(day_teaser.store_dir() / f"{args.season}.pictures")
        wanted = []
        for day, spec in sorted(lines.items()):
            story = episode_story.build(report, day, season_dir / "season.db")
            if story is None:
                raise SystemExit(f"day {day} is not a day of this season")
            wanted.append(scene_art.tease_scene(report, day, spec, hidden=day_teaser.hidden_names(report, story)))
        season_dir = Path(args.out_dir) if args.out_dir else day_teaser.store_dir() / f"{args.season}-art"

    if args.dry_run:
        for scene in wanted if wanted is not None else (scene_art.episode_scenes if args.moments else scene_art.season_scenes)(report, facts):
            print(f"[{scene['id']}] {scene['title']}\n  caption: {scene['caption']}\n  prompt: {scene['prompt']}\n")
        return 0

    key = _load_key()

    def post(payload: dict) -> dict:
        request = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "X-Title": "Agent Survivor"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read().decode())

    if args.host_sheet:
        print(json.dumps(scene_art.paint_host_sheet(Path(args.host_sheet), post=post)))
        return 0
    if args.sheet:
        models = report.get("models") or []
        pick = next((m for m in models if args.sheet_player and m["model"] == args.sheet_player), None) or next((m for m in models if m.get("is_winner")), models[0])
        print(json.dumps(scene_art.paint_sheet(Path(args.sheet), report, pick["agent_id"], post=post)))
        return 0
    result = scene_art.paint(season_dir, report, facts, only=only, post=post, moments=args.moments, wanted=wanted)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
