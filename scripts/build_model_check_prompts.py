"""Build backend/fixtures/model_check_prompts.json.gz: one real prompt for each
kind of call the game makes, taken from a finished season's prompt log, with
what its reply schema needs (allowed ids, voters, names, puzzle ids).

    python3 scripts/build_model_check_prompts.py artifacts/seasons/<season>

The entry check (backend/model_check.py) sends these same prompts to every
model it checks, so models are compared on the same text."""
from __future__ import annotations

import gzip
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import openrouter_client as oc  # noqa: E402

OUT = ROOT / "backend" / "fixtures" / "model_check_prompts.json.gz"
ACTION_KINDS = {"vote": "vote", "talk_choice": "talk_choice", "talk_line": "group_conversation", "followup": "followup", "huddle": "dialogue"}


def _user(row: dict) -> str:
    return next(m["content"] for m in row["messages"] if m["role"] == "user")


def _allowed(row: dict) -> list[dict]:
    text = _user(row)
    at = text.rfind("Allowed targets:")
    if at < 0:
        return []
    return [{"agent_id": a, "immune": "immune" in rest} for a, rest in re.findall(r"- (agent-\d+):([^\n]*)", text[at : at + 800])]


def _names(row: dict) -> list[str]:
    text = _user(row)
    me = re.search(r'"agent_id": "(agent-\d+)"', text)
    start = text.find("{", text.find("Game record visible to you:"))
    try:
        agents = json.JSONDecoder().raw_decode(text[start:])[0]["visible_game_state"]["agents"]
    except (ValueError, KeyError, IndexError):
        return []
    return [a["name"] for a in agents if a.get("status") == "active" and (not me or a.get("agent_id") != me.group(1))]


def _puzzle_count(row: dict) -> int:
    return len(re.findall(r'"puzzle_id":"([^"]+)"', _user(row)))


def kind_of(row: dict) -> str | None:
    system = row["messages"][0]["content"]
    text = _user(row)
    step = row.get("step") or ""
    if system.startswith("Return only valid JSON with keys answers"):
        return "puzzle"
    if step.startswith("vote_booth"):
        return "vote"
    if step == "camp_talks":
        return "talk_choice"
    if step.startswith("camp_talk_"):
        return "talk_line"
    if step == "camp_followup":
        return "followup"
    if step == "tribe_huddle":
        return "huddle"
    tail = text[-3000:]
    if '"pick": "your number, a whole number from 0 to' in tail:
        return "guess"  # guess two thirds of the average (rules v35); lowest unique is "pick"
    for kind, marker in (("notebook", '"players"'), ("game_plan", '"identity"'), ("round_plan", '"threats"'), ("pick", '"pick"'),
                         ("relay", '"take"'), ("battle", '"split"'), ("side", '"side"'), ("auction", '"bid_'), ("auction", '"bids"')):
        if marker in tail:
            return kind
    return None


def build(season_dir: Path) -> list[dict]:
    path = season_dir / "prompts.jsonl.gz"
    rows = [json.loads(line) for line in (gzip.open(path, "rt") if path.exists() else open(season_dir / "prompts.jsonl"))]
    picked: dict[str, dict] = {}
    for row in rows:
        if len(row["messages"]) != 2 or not row.get("reply"):
            continue
        kind = kind_of(row)
        if not kind:
            continue
        if kind in picked and not (kind == "puzzle" and _puzzle_count(row) > len(picked[kind]["hints"]["puzzles"])):
            continue  # the first of each kind, except the puzzle call with the most puzzles (a full ladder)
        case = {"kind": kind, "messages": row["messages"][:2], "max_tokens": row.get("max_tokens") or 800}
        if kind == "puzzle":
            ids = re.findall(r'"puzzle_id":"([^"]+)"', _user(row))
            case.update(max_tokens=1500, reasoning_room=oc.CHALLENGE_REASONING_TOKEN_HEADROOM,
                        reply_keys=["answers", "thrown", "explanation"], hints={"puzzles": ids})
        elif kind in ACTION_KINDS:
            case["hints"] = oc._action_hints(ACTION_KINDS[kind], _allowed(row))
        elif kind == "notebook":
            case["hints"] = {"names": _names(row)}
        picked[kind] = case
    return [picked[k] for k in sorted(picked)]


if __name__ == "__main__":
    cases = build(Path(sys.argv[1]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT, "wt") as fh:
        json.dump({"source": Path(sys.argv[1]).name, "cases": cases}, fh)
    print(f"{len(cases)} kinds: {', '.join(c['kind'] for c in cases)} -> {OUT} ({OUT.stat().st_size // 1024} KB)")
