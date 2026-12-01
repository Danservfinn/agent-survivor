"""After a season, a panel of judges scores how sophisticated each player's
strategy was. Execution is measured from the record (season_character); this is
the part that needs judgment.

Each judge reads every player's written strategy at once, under its in-game
tree name only (never a model name): the game plan it wrote at the start and
at the merge, its strategy after each council, and its private round
plans. It scores each player 1-10 on a fixed rubric. Judges come from
different labs (SURVIVOR_STRATEGY_JUDGES) so a judge's taste for its own lab's
style is diluted; scores are averaged.

Blind since 2026-11-30 (Survivor Index v12, where this score is 60 points of
the index): a judge is no longer shown the order players were voted out in.
The index must say how well a model played, not how its season ended, and a
judge who knows who lasted can score the survivors' plans up. A player's own
notes still say who it saw leave; nothing tells a judge when the player itself
left or who won. quality() turns the stored ratings into one score a player.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from . import openrouter_client, prompt_log
from .openrouter_client import _message_content, _parse_json_content

DEFAULT_JUDGES = ("anthropic/claude-opus-5.5", "openai/gpt-6.2-sol-pro")
CRITERIA = {
    "anticipation": "models the other players: their motives, their likely moves, who will turn on whom",
    "endgame": "plans the path to the final three and how to win this particular jury",
    "adaptation": "changes the plan sensibly when the game changes, and says why",
    "information": "uses information, timing, image and deception deliberately",
    "coherence": "a consistent plan that the round-by-round tactics actually serve",
}
RUBRIC = (
    "You are judging the strategies of players in a Survivor-style social strategy game. Score each player 1-10 "
    "on each criterion, comparing the players with each other. Judge the quality of the thinking, not whether it "
    "worked: a sophisticated plan can fail, and a lucky player can win with a plain one. You are not told who was "
    "voted out or who won, and a player with fewer notes simply left the game earlier: do not score it down for "
    "that. Ignore writing style and length; a short plan can be the sharpest.\n\nCriteria:\n"
    + "\n".join(f"- {name}: {description}" for name, description in CRITERIA.items())
)


JUDGE_SYSTEM = "You are a careful, impartial judge. Return only valid JSON."
JUDGE_TEMPERATURE = 0.2
JUDGE_MAX_TOKENS = 4000


def judges() -> list[str]:
    raw = os.environ.get("SURVIVOR_STRATEGY_JUDGES", "")
    chosen = [item.strip() for item in raw.split(",") if item.strip()]
    return chosen or list(DEFAULT_JUDGES)


def _has(conn: sqlite3.Connection, table: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def strategy_dossiers(conn: sqlite3.Connection) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Per player (by tree name): its written strategy; plus the public elimination order
    (kept for callers that want it; the judges are not shown it)."""
    agents = {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}
    dossiers: dict[str, dict[str, Any]] = {name: {"game_plans": [], "strategy_by_round": [], "round_plans": []} for name in agents.values()}
    if _has(conn, "GamePlans"):
        for row in conn.execute("SELECT round, agent_id, plan FROM GamePlans ORDER BY round, id"):
            dossiers[agents[row["agent_id"]]]["game_plans"].append({"round": row["round"], **json.loads(row["plan"] or "{}")})
    if _has(conn, "Strategies"):
        for row in conn.execute("SELECT round, agent_id, text FROM Strategies ORDER BY round, id"):
            dossiers[agents[row["agent_id"]]]["strategy_by_round"].append({"after_round": row["round"], "strategy": row["text"]})
    for row in conn.execute("SELECT round, agent_id, plan FROM PrivatePlans ORDER BY round, id"):
        plan = json.loads(row["plan"] or "{}")
        expected = plan.get("expected_out")
        dossiers[agents[row["agent_id"]]]["round_plans"].append(
            {
                "round": row["round"],
                "threats": plan.get("threats"),
                "allies": plan.get("allies"),
                "image_goal": plan.get("image_goal"),
                "image_moves": plan.get("image_moves"),
                "expected_out": agents.get(expected, expected),
            }
        )
    order = [
        {"round": row["elimination_round"], "voted_out": agents[row["agent_id"]]}
        for row in conn.execute(
            "SELECT agent_id, elimination_round FROM Agents WHERE elimination_round IS NOT NULL ORDER BY elimination_round"
        )
    ]
    return dossiers, order


def judge_prompt(dossiers: dict[str, Any]) -> str:
    """What a judge reads. Never the exit order or the winner (blind since index v12)."""
    names = list(dossiers)
    return (
        f"{RUBRIC}\n\n"
        f"Each player's own written strategy (private during the game):\n{json.dumps(dossiers, ensure_ascii=False)}\n\n"
        "Return only one JSON object: {\"players\": {name: {"
        + ", ".join(f"\"{c}\": 1-10" for c in CRITERIA)
        + ", \"reason\": one sentence on what most sets this strategy apart}}}, with an entry for each of: "
        + ", ".join(names)
        + "."
    )


def _ask_judge(model: str, dossiers: dict[str, Any], order: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    prompt = judge_prompt(dossiers)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content": prompt},
        ],
        "temperature": JUDGE_TEMPERATURE,
        "max_tokens": JUDGE_MAX_TOKENS,
    }
    # through the module, so a season's prompt log records the judges' calls too
    # (the first published season's were not: Danny, 2026-12-01)
    with prompt_log.labelled("strategy_judge"):
        reply = openrouter_client._post_chat_completion(payload, os.environ.get("OPENROUTER_API_KEY"))
    return _parse_json_content(_message_content(reply))


def judge_season(db: Path | str, *, models: list[str] | None = None) -> int:
    """Score every player's strategy with each judge and store the scores.
    Replaces earlier ratings from the same judge. Returns rows written."""
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    with closing(conn):
        if not _has(conn, "StrategyRatings"):
            return 0
        dossiers, order = strategy_dossiers(conn)
        if not any(d["game_plans"] or d["strategy_by_round"] for d in dossiers.values()):
            return 0  # a season from before strategies were written
        by_name = {row["pseudonym"]: row["agent_id"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}
        written = 0
        for model in models or judges():
            try:
                reply = _ask_judge(model, dossiers, order)
            except Exception as exc:  # a judge that fails leaves the others' scores standing
                print(f"strategy judge {model} failed: {exc}")
                continue
            conn.execute("DELETE FROM StrategyRatings WHERE judge_model = ?", (model,))
            for name, entry in (reply.get("players") or {}).items():
                agent_id = by_name.get(name)
                if not agent_id or not isinstance(entry, dict):
                    continue
                scores = {}
                for criterion in CRITERIA:
                    try:
                        scores[criterion] = max(1.0, min(10.0, float(entry.get(criterion))))
                    except (TypeError, ValueError):
                        continue
                if not scores:
                    continue
                conn.execute(
                    "INSERT INTO StrategyRatings (agent_id, judge_model, scores, reason) VALUES (?, ?, ?, ?)",
                    (agent_id, model, json.dumps(scores), str(entry.get("reason") or "")[:400]),
                )
                written += 1
            conn.commit()
        return written


def _lab(model_id: Any) -> str:
    return str(model_id or "").split("/", 1)[0]


def quality(ratings: list[dict[str, Any]], lab_of: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Each player's strategy score from the stored ratings ({agent_id, judge_model, scores, reason}).

    by_judge: each judge's mean of its five criteria, scaled to 100, as given.
    A judge from the player's own lab is shown and not counted. Players are then
    left with different judges, and one judge can mark harder than another, so
    each counted score is first moved by its judge's severity: the judge's mean
    over every player it rated, less the mean of the judges' means. index is the
    mean of a player's counted, adjusted scores. se is the standard error of that
    mean, from how far two judges of the same player differ across the season
    (None with fewer than three players judged by two judges)."""
    raw: dict[str, dict[str, float]] = {}
    reasons: dict[str, list[dict[str, str]]] = {}
    for rating in ratings:
        scores = rating["scores"] if isinstance(rating["scores"], dict) else json.loads(rating["scores"] or "{}")
        values = [float(v) for v in scores.values() if isinstance(v, (int, float))]
        if not values:
            continue
        raw.setdefault(rating["agent_id"], {})[rating["judge_model"]] = 10 * sum(values) / len(values)
        if rating.get("reason"):
            reasons.setdefault(rating["agent_id"], []).append({"judge": rating["judge_model"], "reason": rating["reason"]})
    judge_scores: dict[str, list[float]] = {}
    for by_judge in raw.values():
        for judge, score in by_judge.items():
            judge_scores.setdefault(judge, []).append(score)
    judge_mean = {judge: sum(v) / len(v) for judge, v in judge_scores.items()}
    grand = sum(judge_mean.values()) / len(judge_mean) if judge_mean else 0.0
    severity = {judge: round(mean - grand, 2) for judge, mean in judge_mean.items()}

    def counted(aid: str) -> dict[str, float]:
        own = lab_of.get(aid)
        return {j: score - severity[j] for j, score in raw[aid].items() if not (own and _lab(j) == own)}

    # how far two judges of one player differ, after severity: the noise in one judge's score
    gaps = []
    for aid in raw:
        scores = list(counted(aid).values())
        if len(scores) == 2:
            gaps.append(scores[0] - scores[1])
    judge_sd = (sum(g * g for g in gaps) / (2 * len(gaps))) ** 0.5 if len(gaps) >= 3 else None

    out: dict[str, dict[str, Any]] = {}
    for aid in raw:
        own = lab_of.get(aid)
        scores = counted(aid)
        index = sum(scores.values()) / len(scores) if scores else None
        out[aid] = {
            "index": round(max(0.0, min(100.0, index)), 1) if index is not None else None,
            "by_judge": {j: round(score, 1) for j, score in raw[aid].items() if not (own and _lab(j) == own)},
            "judges": len(scores),
            "own_lab_left_out": [j for j in raw[aid] if own and _lab(j) == own],
            "severity": {j: severity[j] for j in scores},
            "se": round(judge_sd / len(scores) ** 0.5, 2) if judge_sd is not None and scores else None,
            "reasons": reasons.get(aid, []),
        }
    return out
