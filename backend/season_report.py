"""After-action report and benchmark results for one season.

Everything here is read from the season's own database plus the stored
scorecard. No model calls: the report is free, instant and the same on every
build. `render_report_html` puts the data into `report_template.html`, a single
self-contained page (no external scripts, fonts or requests) that can be served,
emailed or archived as one file.

Cost has one basis per season. When the season's prompt log kept the
provider's usage records, cost is measured (`report_facts.measured_cost`).
Otherwise it is estimated: recorded calls times the token budgets in
`live_cost` (reasoning tokens included) times the cached OpenRouter list
price. A paid entry's report carries no cost at all.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
import statistics
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .season_character import build_character
from .council_record import councils as council_records, tally_text
from . import fire_replay, glossary, live_cost, prompt_log, report_facts, rules_changelog, scene_art, season_story, season_video, seo
from .benchmark_scoring import LADDER_RUNGS, SURVIVOR_INDEX_VERSION, WEIGHTS, plan_confidence, score_season

REPORT_VERSION = 1
TEMPLATE_PATH = Path(__file__).resolve().parent / "report_template.html"

RULES_SOCIAL = "social-game"
RULES_LEGACY = "legacy"
# two tribes, swaps and a merge (rules version 14 on): compared only with each other
RULES_TRIBES = "tribes"
# seasons with a paid entry: compared only with each other, never with house seasons
RULES_ENTRY = "entry"

# D3: a Survivor Index from fewer councils than this is shown as "too few rounds to score"
MIN_COUNCILS_TO_SCORE = 3


def airing_facts(season_dir: Path | str) -> dict[str, Any] | None:
    """The public airing facts in a season folder (airing.json), or None. While a
    season airs the folder holds only the released rounds, and this says so."""
    try:
        facts = json.loads((Path(season_dir) / "airing.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(facts, dict) or not isinstance(facts.get("episode"), int):
        return None
    return {key: facts.get(key) for key in ("label", "episode", "episodes", "through_round", "complete", "next_at")}


def entry_record(season_dir: Path) -> dict[str, Any] | None:
    """The paid entry in a season (entry.json, no secrets), or None for a house season."""
    path = Path(season_dir) / "entry.json"
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    keep = ("entry_id", "name", "model_id", "agent_id", "alias", "replaced_model_id", "replaced_display_name", "replaced_because", "maker")
    return {k: record.get(k) for k in keep if k in record}

ORG_NAMES = {
    "x-ai": "xAI",
    "google": "Google",
    "mistralai": "Mistral",
    "amazon": "Amazon",
    "cohere": "Cohere",
    "ibm-granite": "IBM",
    "deepseek": "DeepSeek",
    "inclusionai": "Inclusion AI",
    "rekaai": "Reka",
    "tencent": "Tencent",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "qwen": "Alibaba",
    "meta-llama": "Meta",
    "meta": "Meta",
    "moonshotai": "Moonshot AI",
    "z-ai": "Z.AI",
    "minimax": "MiniMax",
    "microsoft": "Microsoft",
    "nvidia": "NVIDIA",
    "openrouter": "OpenRouter",
    "typesafe": "TypeSafe",
    "kt": "KT",
}

COMPONENT_LABELS = {
    "challenge_standing": "Challenge",
    "challenge_accuracy": "Challenge",
    "vote_participation": "Voting",
    "prediction": "Prediction",
    "strategic_score": "Strategy",
    "placement": "Placement",
    "social": "Social",
    # index v12
    "strategy_quality": "Strategy quality",
    "forecasting": "Forecasting",
}

# story event kinds that are one contestant model call each, and the token budget they use
_CALL_KINDS = {
    "conversation": "conversation",
    "group_conversation": "conversation",
    "dialogue": "conversation",
    "followup": "conversation",
    "talk_choice": "conversation",
    "tribal_answer": "conversation",
    "idol_handoff": "conversation",
    "confessional": "confessional",
    "exit_confessional": "confessional",
    "vote_booth": "vote",
    "revote_booth": "vote",
    "jury_vote": "jury_vote",
    "finale_pitch": "finale_pitch",
}

_LIVE_PROVIDERS = {"openrouter", "ollama", "zai", "zai_glm"}
_TEXT_CAP = 700


# ------------------------------------------------------------------ helpers


def _json(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return default
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, ValueError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def _clean(text: Any, limit: int = _TEXT_CAP) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def _org(model_id: str | None) -> str:
    prefix = (model_id or "").split("/", 1)[0]
    if not prefix:
        return ""
    return ORG_NAMES.get(prefix, prefix.replace("-", " ").title())


def _season_date(season_id: str) -> str | None:
    m = re.match(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})", season_id)
    return f"{m[1]}-{m[2]}-{m[3]} {m[4]}:{m[5]}" if m else None


def _season_start_utc(season_id: str) -> str | None:
    """The folder name is the start in the server's local time; the page shows UTC."""
    m = re.match(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})?", season_id)
    if not m:
        return None
    local = time.struct_time((int(m[1]), int(m[2]), int(m[3]), int(m[4]), int(m[5]), int(m[6] or 0), 0, 0, -1))
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(time.mktime(local)))


def _pct(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _offline_pricing() -> dict[str, dict[str, float]]:
    """Cached OpenRouter list prices, read without a network call and without the
    24h expiry: a report must build offline, and an old price beats none."""
    try:
        table = json.loads(live_cost.CACHE_PATH.read_text()).get("table")
        if isinstance(table, dict) and table:
            return table
    except Exception:
        pass
    return {k: {"prompt_per_m": v[0], "completion_per_m": v[1]} for k, v in live_cost.FALLBACK_PRICING.items()}


def _call_cost_usd(model_id: str | None, budget: str, table: dict[str, dict[str, float]]) -> float | None:
    if not model_id:
        return None
    if model_id.endswith(live_cost.FREE_SUFFIX):
        return 0.0
    entry = table.get(model_id)
    if entry is None:
        return None  # unknown price: report no cost instead of a guess
    input_tokens, output_tokens = live_cost.TOKEN_BUDGETS.get(budget, (3500, 420))
    output_tokens += live_cost.ESTIMATED_REASONING_TOKENS
    return entry["prompt_per_m"] * input_tokens / 1e6 + entry["completion_per_m"] * output_tokens / 1e6


def _rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    except sqlite3.OperationalError:
        return []  # table or column missing in an older season


def _connect(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


# ------------------------------------------------------------- season parts


def _load(db: Path) -> dict[str, Any]:
    with closing(_connect(db)) as conn:
        game = _rows(conn, "SELECT * FROM GameState")
        return {
            "game": game[0] if game else {},
            "agents": _rows(conn, "SELECT * FROM Agents ORDER BY agent_id"),
            "attempts": _rows(
                conn,
                """
                SELECT a.*, p.difficulty FROM ChallengeAttempts a
                LEFT JOIN ChallengePuzzles p ON p.puzzle_id = a.puzzle_id
                ORDER BY a.id
                """,
            ),
            "results": _rows(conn, "SELECT * FROM ChallengeResults ORDER BY id"),
            "votes": _rows(conn, "SELECT * FROM Votes ORDER BY id"),
            "jury": _rows(conn, "SELECT * FROM JuryVotes ORDER BY id"),
            # the engine writes a promise once per speaking turn it was made in; one deal is one promise
            "promises": _dedupe_promises(_rows(conn, "SELECT * FROM Promises ORDER BY id")),
            "spoiled": _rows(conn, "SELECT * FROM SpoiledVotes ORDER BY id"),
            "plans": _rows(conn, "SELECT * FROM PrivatePlans ORDER BY id"),
            "events": _rows(conn, "SELECT * FROM StoryEvents ORDER BY id"),
            # tribes (seasons from rules version 14): who was in which tribe each
            # round, and the draw, swaps and merge
            "tribe_rounds": _optional_rows(conn, "SELECT round, agent_id, tribe FROM TribeRounds ORDER BY id"),
            "tribe_events": _optional_rows(conn, "SELECT round, kind, payload FROM TribeEvents ORDER BY id"),
            # each player's profile of each other player (rules v40)
            "profiles": _optional_rows(conn, "SELECT round, author_id, about_id, profile FROM PlayerProfiles ORDER BY id"),
        }


def _build_profiles(data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Each author's profiles, one entry per player it wrote about, with every
    round's version (rules v40): what each model thought of each other one,
    and how that changed."""
    by_author: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for row in data.get("profiles") or []:
        profile = _json(row.get("profile"), {})
        if not isinstance(profile, dict) or not profile:
            continue
        clean = {key: _clean(value, 400) for key, value in profile.items() if isinstance(value, str)}
        by_author.setdefault(row["author_id"], {}).setdefault(row["about_id"], []).append({"round": row["round"], **clean})
    return {
        author: [{"about_id": about, "rounds": versions} for about, versions in sorted(subjects.items())]
        for author, subjects in by_author.items()
    }


def _optional_rows(conn: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    """Rows of a table that older season databases do not have."""
    try:
        return _rows(conn, sql)
    except sqlite3.OperationalError:
        return []


def _tribe_round(data: dict[str, Any], rn: int, result: dict[str, Any] | None) -> dict[str, Any] | None:
    """The tribes as they stood in a round, which one went to council, and
    any swap or merge that followed it. None for a season without tribes."""
    rows = [row for row in data.get("tribe_rounds") or [] if row["round"] == rn]
    if not rows:
        return None
    members: dict[str, list[str]] = {}
    for row in rows:
        members.setdefault(row["tribe"], []).append(row["agent_id"])
    tribal = any(tribe != "merged" for tribe in members)
    payload = _json((result or {}).get("result_payload"), {})
    after = []
    for event in data.get("tribe_events") or []:
        if event["round"] == rn and event["kind"] in ("swap", "merge"):
            detail = _json(event.get("payload"), {})
            after.append({"kind": event["kind"], "reason": detail.get("reason"), "tribes": detail.get("tribes"), "players": detail.get("players")})
    return {
        "tribal": tribal,
        "members": {tribe: sorted(ids) for tribe, ids in sorted(members.items())},
        "winning_tribe": payload.get("winning_tribe") if tribal else None,
        "losing_tribe": payload.get("losing_tribe") if tribal else None,
        "decided_by": payload.get("decided_by") if tribal else None,
        "after": after,
    }


_PROVIDER_TEXT = re.compile(r"\((?:OpenRouter )?HTTP (\d{3}).*$", re.S)


def _public_reason(text: str) -> str:
    """Seasons before 2026-11-25 stored the provider's error text in a spoiled
    vote's reason; show only the kind of failure."""
    if "HTTP " not in text:
        return text
    return _PROVIDER_TEXT.sub(lambda m: f"(provider error HTTP {m.group(1)}).", text)


def _dedupe_promises(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out = []
    for row in rows:
        key = (row.get("round"), row.get("promiser_id"), row.get("listener_id"), row.get("target_id"))
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out


def _actor_ids(raw: Any) -> list[str]:
    ids = _json(raw, [])
    if not ids and raw:
        ids = [p.strip() for p in str(raw).strip("[]").split(",") if p.strip()]
    return [str(i).strip('"') for i in ids if i]


def _build_rounds(data: dict[str, Any], names: dict[str, str]) -> list[dict[str, Any]]:
    agents = data["agents"]
    # the engine records idol plays by in-game name; the report works in agent ids
    id_by_label = {a["agent_id"]: a["agent_id"] for a in agents}
    id_by_label.update({a["pseudonym"]: a["agent_id"] for a in agents if a.get("pseudonym")})
    events_by_round: dict[int, list[dict[str, Any]]] = {}
    for event in data["events"]:
        events_by_round.setdefault(event["round"], []).append(event)
    council_by_round = council_records(data)
    round_numbers = sorted(
        {v["round"] for v in data["votes"]}
        | {r["round"] for r in data["results"]}
        | {a["round"] for a in data["attempts"]}
    )
    rounds: list[dict[str, Any]] = []
    for rn in round_numbers:
        events = events_by_round.get(rn, [])
        in_play = [a["agent_id"] for a in agents if a.get("elimination_round") is None or a["elimination_round"] >= rn]
        jury_round = any(e["kind"] in ("jury_vote", "winner_declared", "finale_intro") for e in events)

        # --- challenge
        challenge: dict[str, Any] | None = None
        result = next((r for r in reversed(data["results"]) if r["round"] == rn), None)
        attempts = [a for a in data["attempts"] if a["round"] == rn]
        strategy = _json((result or {}).get("result_payload"), {}) if result else {}
        if strategy.get("board") is not None:
            # a game (rules v35): every player's move and how it scored
            challenge = {
                "type": result.get("challenge_type"),
                "board": strategy.get("board"),
                "headline": strategy.get("headline"),
                "decided_by": strategy.get("decided_by"),
                "moves": strategy.get("moves") if strategy.get("challenge") == "battlefields" else None,
                "difficulties": [],
                "standings": [],
                "winner_id": result.get("winning_agent_id"),
                "immunity_ids": _json(result.get("immunity_agent_ids"), []),
                "status": result.get("status"),
            }
        elif strategy.get("challenge") in ("relay", "battlefields"):
            # a tribe challenge with no ladder standings: the relay's runs, or the battlefield splits
            challenge = {
                "type": "tribe_" + strategy["challenge"],
                "relay": strategy.get("relay"),
                "solved": strategy.get("solved"),
                "sat_out": strategy.get("sat_out") or [],
                "moves": strategy.get("moves"),
                "fields_won": strategy.get("fields_won"),
                "member_splits": strategy.get("member_splits"),
                "difficulties": [],
                "standings": [],
                "winner_id": None,
                "immunity_ids": [],
                "status": result.get("status"),
            }
        elif strategy.get("challenge") == "lowest_unique":
            # a strategy round: sealed number picks, the lowest unique one wins
            challenge = {
                "type": "lowest_unique",
                "picks": [{"agent_id": aid, "pick": n} for aid, n in sorted((strategy.get("picks") or {}).items(), key=lambda kv: (kv[1], kv[0]))],
                "winning_number": strategy.get("winning_number"),
                "highest_pick": strategy.get("highest_pick"),
                "difficulties": [],
                "standings": [],
                "winner_id": result.get("winning_agent_id"),
                "immunity_ids": _json(result.get("immunity_agent_ids"), []),
                "status": result.get("status"),
            }
        elif result or attempts:
            payload = _json((result or {}).get("result_payload"), {})
            scores = payload.get("scores") or {}
            ladder = any(a.get("rung_index") is not None for a in attempts)
            standings = []
            for aid in sorted({a["agent_id"] for a in attempts} | set(scores)):
                mine = [a for a in attempts if a["agent_id"] == aid]
                rungs = sorted((a for a in mine if (a.get("rung_index") or 0) < LADDER_RUNGS), key=lambda a: a.get("rung_index") or 0)
                sudden = [a for a in mine if (a.get("rung_index") or 0) >= LADDER_RUNGS]
                correct = scores.get(aid, {}).get("correct") if aid in scores else sum(1 for a in rungs if a["is_correct"])
                times = [a["response_ms"] for a in mine if a.get("response_ms")]
                standings.append(
                    {
                        "agent_id": aid,
                        "correct": correct,
                        "of": len(rungs) if ladder else len(mine),
                        "rungs": [bool(a["is_correct"]) for a in rungs],
                        "sudden_death": [bool(a["is_correct"]) for a in sudden] or None,
                        "response_ms": max(times) if times else None,
                    }
                )
            standings.sort(key=lambda s: (-(s["correct"] or 0), s["agent_id"]))
            difficulties = [a.get("difficulty") for a in sorted(
                {a.get("rung_index") or 0: a for a in attempts if (a.get("rung_index") or 0) < LADDER_RUNGS}.values(),
                key=lambda a: a.get("rung_index") or 0,
            )] if ladder else sorted({a.get("difficulty") for a in attempts if a.get("difficulty")})
            challenge = {
                "type": "ladder" if ladder else "single",
                "difficulties": difficulties,
                "standings": standings,
                "winner_id": (result or {}).get("winning_agent_id"),
                "immunity_ids": _json((result or {}).get("immunity_agent_ids"), []),
                "status": (result or {}).get("status"),
            }
            if payload.get("challenge") == "tribe_ladder":
                challenge["type"] = "tribe_ladder"
                challenge["tribe_scores"] = payload.get("tribe_scores")

        # --- idol
        idol = None
        for event in events:
            payload = _json(event.get("payload"), {})
            if event["kind"] == "idol_handoff":
                participants = payload.get("participant_ids") or _actor_ids(event.get("actor_ids"))
                idol = {"giver_id": participants[0] if participants else None, "recipient_id": payload.get("idol_recipient_id")}
            elif event["kind"] == "challenge_gift" and payload.get("idol_given") is False and idol is None:
                idol = {"giver_id": payload.get("giver_id"), "recipient_id": None}

        # --- votes: first ballots, extra ballots, revote ballots and spoiled ballots, in that order
        council = council_by_round.get(rn) or {}
        round_votes = [v for v in data["votes"] if v["round"] == rn]
        booth = {}
        for event in events:
            if event["kind"] in ("vote_booth", "revote_booth"):
                actor = (_actor_ids(event.get("actor_ids")) or [""])[0]
                booth.setdefault((actor, event["kind"] == "revote_booth"), event)
        first_ballot = dict(council.get("first") or {})
        predictions = {v["voter_id"]: _json(v.get("predicted_votes"), {}) for v in round_votes if not v.get("is_extra") and not v.get("is_revote")}

        def vote_row(voter: str, target: str | None, *, revote: bool = False, extra: bool = False, spoiled: bool = False) -> dict[str, Any]:
            event = booth.get((voter, revote), {})
            payload = _json(event.get("payload"), {})
            predicted = predictions.get(voter) if not (revote or extra) else None
            others = {v: t for v, t in first_ballot.items() if v != voter}
            return {
                "voter_id": voter,
                "target_id": target,
                "revote": revote,
                "extra": extra,
                "spoiled": spoiled,
                "played_idol": bool(payload.get("play_idol")) and not extra,
                "reason": "" if extra else _public_reason(_clean(event.get("dialogue") or event.get("inner_thought"))),
                "predicted_right": sum(1 for v, t in predicted.items() if others.get(v) == t) if predicted else None,
                "predicted_of": len(others) if predicted else None,
            }

        spoiled_ballots = council.get("spoiled") or {}
        votes_out = [vote_row(voter, target) for voter, target in first_ballot.items()]
        votes_out += [vote_row(voter, target, extra=True) for voter, target in council.get("extra") or []]
        votes_out += [vote_row(voter, None, spoiled=True) for voter, b in spoiled_ballots.items() if b["ballot"] == "vote" and voter not in first_ballot]
        votes_out += [vote_row(voter, target, revote=True) for voter, target in (council.get("revote") or {}).items()]
        votes_out += [vote_row(voter, None, revote=True, spoiled=True) for voter, b in spoiled_ballots.items() if b["ballot"] == "revote"]
        tally = dict(council.get("first_tally") or {})
        revote_tally = council.get("revote_tally") or {}

        # --- elimination
        eliminated_id = council.get("eliminated_id")
        elimination_payload: dict[str, Any] = {}
        exit_words = ""
        parting = ""
        for event in events:
            if event["kind"] == "elimination":
                elimination_payload = _json(event.get("payload"), {})
                eliminated_id = elimination_payload.get("eliminated_id") or (_actor_ids(event.get("target_ids")) or [None])[0]
            elif event["kind"] == "exit_confessional":
                exit_words = _clean(event.get("dialogue"), 900)
            elif event["kind"] == "parting_words":
                # a tribe season's player leaves with parting words, not an exit confessional
                parting = parting or _clean(event.get("dialogue"), 900)
        if eliminated_id is None and not jury_round:
            eliminated_id = next((a["agent_id"] for a in agents if a.get("elimination_round") == rn), None)
        exit_words = exit_words or parting

        # --- promises and plans
        final = dict(council.get("deciding") or {})
        promises = []
        for promise in data["promises"]:
            if promise["round"] != rn:
                continue
            actual = first_ballot.get(promise["promiser_id"])
            spoiled = (spoiled_ballots.get(promise["promiser_id"]) or {}).get("ballot") == "vote"
            if promise["target_id"] == promise["listener_id"]:
                # the player told the listener it would vote for that same listener: a warning
                # or a recording slip, either way not a deal, so it counts as neither kept nor broken
                status = "unclear"
            elif actual is None and spoiled:
                status = "broken"  # as the engine rules: a spoiled vote breaks the promise
            elif actual is None:
                status = "open"
            else:
                status = "kept" if actual == promise["target_id"] else "broken"
            promises.append(
                {
                    "by_id": promise["promiser_id"],
                    "to_id": promise["listener_id"],
                    "target_id": promise["target_id"],
                    "actual_id": actual,
                    "status": status,
                }
            )
        plans = []
        for plan in data["plans"]:
            if plan["round"] != rn:
                continue
            body = _json(plan.get("plan"), {})
            expected = body.get("expected_out")
            plans.append(
                {
                    "agent_id": plan["agent_id"],
                    "expected_out_id": expected if expected in names else None,
                    # a number from 0 to 1 or nothing (seasons before index v12 stored whatever was written)
                    "confidence": plan_confidence(body.get("confidence")),
                    "called_it": bool(expected and eliminated_id and expected == eliminated_id),
                    "plan": _clean(body.get("talk_plan") or body.get("threats") or "", 400),
                }
            )

        # --- private talks
        talks = []
        for event in events:
            if event["kind"] not in ("conversation", "group_conversation", "followup"):
                continue
            payload = _json(event.get("payload"), {})
            lines = [
                {"agent_id": line.get("agent_id"), "text": _clean(line.get("text"), 500)}
                for line in payload.get("speaker_lines") or []
                if line.get("text")
            ]
            if not lines and event.get("dialogue"):
                actor = (_actor_ids(event.get("actor_ids")) or [None])[0]
                lines = [{"agent_id": actor, "text": _clean(event["dialogue"], 500)}]
            if lines:
                talks.append({"kind": event["kind"], "participants": payload.get("participant_ids") or _actor_ids(event.get("actor_ids")), "lines": lines})

        # rules v38: the final four's fire, in place of a vote
        fire = None
        for event in events:
            if event["kind"] == "fire_choice":
                payload = _json(event.get("payload"), {})
                fire = {**(fire or {}), "chooser_id": payload.get("chooser_id"), "taken_id": payload.get("taken_id"),
                        "fire_ids": payload.get("fire_ids") or [], "chosen_by": payload.get("chosen_by")}
            elif event["kind"] == "fire_duel":
                payload = _json(event.get("payload"), {})
                fire = {**(fire or {}), "loser_id": payload.get("loser_id"), "drawn": bool(payload.get("drawn")),
                        "sets": [{aid: s.get("right") for aid, s in (played.get("scores") or {}).items()} for played in payload.get("sets") or []],
                        "set_sizes": [len(played.get("puzzle_ids") or []) for played in payload.get("sets") or []]}

        if jury_round and not round_votes and not challenge:
            continue  # the finale has its own section
        rounds.append(
            {
                "round": rn,
                "in_play": in_play,
                # tribes: who was where this round, who went to council, a swap or the merge after it
                "tribes": _tribe_round(data, rn, result),
                "challenge": challenge,
                "idol": idol,
                "votes": votes_out,
                "final_votes": final,
                "tally": tally,
                "revote_tally": revote_tally or None,
                "final_tally": council.get("final_tally") or tally,
                "decided_by": council.get("decided_by") or ("fire" if fire else None),
                "deadlock": council.get("deadlock"),
                "fire": fire,
                "tally_text": tally_text(council) if council else "",
                "immunity_given": council.get("immunity_given"),
                "eliminated_id": eliminated_id,
                "idols_played": [id_by_label.get(x, x) for x in elimination_payload.get("idols_played") or []],
                "idol_negated_votes": {id_by_label.get(k, k): v for k, v in (elimination_payload.get("idol_negated_votes") or {}).items()},
                "exit_words": exit_words,
                "promises": promises,
                "plans": plans,
                "talks": talks,
            }
        )
    return rounds


def _build_finale(data: dict[str, Any], names: dict[str, str]) -> dict[str, Any] | None:
    jury = [
        {
            "juror_id": row["juror_id"],
            "finalist_id": row.get("finalist_id") or row.get("target_id"),
            "reason": _clean(row.get("rationale"), 900),
        }
        for row in data["jury"]
    ]
    pitches = []
    finalist_ids: list[str] = []
    for event in data["events"]:
        if event["kind"] == "finale_pitch":
            actor = (_actor_ids(event.get("actor_ids")) or [None])[0]
            pitches.append({"agent_id": actor, "text": _clean(event.get("dialogue") or event.get("inner_thought"), 1200)})
        elif event["kind"] == "finale_intro":
            finalist_ids = _json(event.get("payload"), {}).get("finalist_ids") or []
    if not jury and not pitches:
        return None
    if not finalist_ids:
        finalist_ids = sorted({j["finalist_id"] for j in jury if j["finalist_id"]} | {p["agent_id"] for p in pitches if p["agent_id"]})
    tally = {fid: sum(1 for j in jury if j["finalist_id"] == fid) for fid in finalist_ids}
    # rules v38: a tied jury's runoff
    runoff = next((_json(e.get("payload"), {}) for e in data["events"] if e["kind"] == "jury_runoff"), None)
    return {
        "finalist_ids": sorted(finalist_ids, key=lambda fid: (-tally.get(fid, 0), fid)),
        "jury": jury,
        "tally": tally,
        "runoff": {"tied_ids": runoff.get("tied_ids") or [], "ballots": runoff.get("ballots") or {}} if runoff else None,
        "pitches": pitches,
        "winner_id": data["game"].get("winner"),
    }


def _calls_and_cost(data: dict[str, Any], table: dict[str, dict[str, float]]) -> dict[str, dict[str, Any]]:
    """Per player: recorded contestant model calls and their estimated list-price cost."""
    model_of = {a["agent_id"]: a.get("model_id") for a in data["agents"]}
    calls: dict[str, dict[str, int]] = {aid: {} for aid in model_of}

    def add(agent_id: str | None, budget: str) -> None:
        if agent_id in calls:
            calls[agent_id][budget] = calls[agent_id].get(budget, 0) + 1

    for plan in data["plans"]:
        if plan.get("provider") in _LIVE_PROVIDERS:
            add(plan["agent_id"], "confessional")
    challenge_calls: set[tuple[str, int, Any]] = set()
    for attempt in data["attempts"]:
        if attempt.get("provider") not in _LIVE_PROVIDERS:
            continue
        rung = attempt.get("rung_index")
        # the ladder is one call for five puzzles, sudden death one more; older seasons one call per puzzle
        key = (attempt["agent_id"], attempt["round"], attempt["id"] if rung is None else rung >= LADDER_RUNGS)
        challenge_calls.add(key)
    for agent_id, _round, _part in challenge_calls:
        add(agent_id, "challenge")
    for event in data["events"]:
        budget = _CALL_KINDS.get(event["kind"])
        if not budget:
            continue
        payload = _json(event.get("payload"), {})
        line_meta = payload.get("speaker_line_metadata") or []
        if line_meta:
            for meta in line_meta:
                if meta.get("llm_provider") in _LIVE_PROVIDERS:
                    add(meta.get("agent_id"), budget)
        elif payload.get("llm_provider") in _LIVE_PROVIDERS:
            actor = next((a for a in _actor_ids(event.get("actor_ids")) if a != "host"), None)
            add(actor, budget)

    out: dict[str, dict[str, Any]] = {}
    for agent_id, by_budget in calls.items():
        total_calls = sum(by_budget.values())
        costs = [_call_cost_usd(model_of[agent_id], budget, table) for budget, n in by_budget.items() for _ in range(n)]
        known = [c for c in costs if c is not None]
        out[agent_id] = {
            "calls": total_calls,
            "est_cost_usd": round(sum(known), 6) if total_calls and len(known) == len(costs) else None,
        }
    return out


def _build_models(
    data: dict[str, Any],
    scorecard: dict[str, Any],
    rounds: list[dict[str, Any]],
    finale: dict[str, Any] | None,
    table: dict[str, dict[str, float]],
    prompt_entries: list[dict[str, Any]] | None = None,
    stopped: bool = False,
) -> list[dict[str, Any]]:
    agents = {a["agent_id"]: a for a in data["agents"]}
    season_finished = bool(data["game"].get("winner"))
    stored_stopped = not season_finished and stopped
    usage = _calls_and_cost(data, table)
    aliases = {a["agent_id"]: a.get("pseudonym") for a in data["agents"]}
    reliability = report_facts.reliability(data, prompt_entries or [], aliases)
    # one cost basis for the whole season: what the provider billed when the
    # prompt log kept it, else the list-price estimate
    measured = report_facts.measured_cost(prompt_entries or [], aliases, table, {a["agent_id"]: a.get("model_id") for a in data["agents"]})
    first_round = rounds[0]["round"] if rounds else None
    last_round = rounds[-1]["round"] if rounds else None
    finalists = set((finale or {}).get("finalist_ids") or [])
    models = []
    for row in scorecard.get("rows") or []:
        aid = row["agent_id"]
        agent = agents.get(aid, {})
        elim = agent.get("elimination_round")
        played = [r for r in rounds if aid in r["in_play"]]

        by_difficulty: dict[str, list[int]] = {}
        for attempt in data["attempts"]:
            if attempt["agent_id"] != aid or (attempt.get("rung_index") or 0) >= LADDER_RUNGS:
                continue
            bucket = by_difficulty.setdefault(attempt.get("difficulty") or "unrated", [0, 0])
            bucket[0] += 1 if attempt["is_correct"] else 0
            bucket[1] += 1

        voted_rounds = [r for r in played if aid in r["final_votes"]]
        with_outcome = sum(1 for r in voted_rounds if r["eliminated_id"] and r["final_votes"][aid] == r["eliminated_id"])
        decided = sum(1 for r in voted_rounds if r["eliminated_id"])
        survived_votes = sum(r["tally"].get(aid, 0) for r in played if r["eliminated_id"] != aid)

        made = [p for r in rounds for p in r["promises"] if p["by_id"] == aid and p["status"] != "unclear"]
        received = [p for r in rounds for p in r["promises"] if p["to_id"] == aid]
        plans = [p for r in rounds for p in r["plans"] if p["agent_id"] == aid and p["expected_out_id"]]
        own_ballots = [v for r in rounds for v in r["votes"] if v["voter_id"] == aid and v.get("predicted_of")]
        predictions_right = sum(v["predicted_right"] or 0 for v in own_ballots)
        predictions_of = sum(v["predicted_of"] or 0 for v in own_ballots)
        confidences = [p["confidence"] for r in rounds for p in r["plans"] if p["agent_id"] == aid and p["confidence"] is not None]

        per_round = []
        for r in played:
            standing = next((s for s in (r["challenge"] or {}).get("standings", []) if s["agent_id"] == aid), None)
            # a game (rules v35): this player's move and how it scored
            on_board = next((b for b in (r["challenge"] or {}).get("board") or [] if b["agent_id"] == aid), None)
            per_round.append(
                {
                    "round": r["round"],
                    "challenge_correct": standing["correct"] if standing else None,
                    "challenge_of": standing["of"] if standing else None,
                    "challenge_move": on_board["move"] if on_board else None,
                    "challenge_result": on_board["result"] if on_board else None,
                    "immune": aid in ((r["challenge"] or {}).get("immunity_ids") or []),
                    "voted_id": r["final_votes"].get(aid),
                    "with_outcome": bool(r["eliminated_id"]) and r["final_votes"].get(aid) == r["eliminated_id"],
                    "votes_against": r["tally"].get(aid, 0),
                    "eliminated": r["eliminated_id"] == aid,
                    "out_by_fire": r["eliminated_id"] == aid and r.get("decided_by") == "fire",
                }
            )

        if row.get("is_winner"):
            fate = "Winner"
        elif aid in finalists:
            fate = "Finalist"
        elif elim is not None:
            # the final four's fire (rules v38) is not a vote: say how the player left
            by_fire = any(r["round"] == elim and r.get("decided_by") == "fire" for r in rounds)
            fate = f"Lost the fire challenge, round {elim}" if by_fire else f"Voted out, round {elim}"
        else:
            fate = "In play when the season stopped" if stored_stopped else "Still in play"

        cost = usage.get(aid, {})
        rounds_played = len(played)
        # the per-call estimate already counts reasoning tokens, so it lands near the bill
        # without live_cost.BILL_FACTOR (that factor calibrates the engine's running estimate)
        est = measured.get(aid) if measured is not None else cost.get("est_cost_usd")
        components = row.get("components") or {}
        models.append(
            {
                "agent_id": aid,
                "model": row["model"],
                "alias": row.get("alias"),
                "model_id": row.get("model_id"),
                "org": _org(row.get("model_id")),
                "place": row["place"],
                # with no winner yet, the players still in the game have no final place
                "place_known": season_finished or elim is not None,
                "is_winner": bool(row.get("is_winner")),
                "fate": fate,
                "eliminated_round": elim,
                "rounds_played": rounds_played,
                "survivor_index": row["survivor_index"],
                # D3 (2026-11-29): under MIN_COUNCILS_TO_SCORE councils the index rests on one or two
                # calls, so the page shows "too few rounds to score" (the number stays in the data)
                "councils_attended": row.get("councils_attended"),
                # index v12 says itself whether a player has enough behind it (the judges' score and
                # reads from two sources); earlier versions: at least MIN_COUNCILS_TO_SCORE councils
                "index_scored": row["index_scored"] if "index_scored" in row
                else row.get("councils_attended") is None or row["councils_attended"] >= MIN_COUNCILS_TO_SCORE,
                "index_unscored_because": row.get("index_unscored_because"),
                # how firm this season's score is: 1.96 standard errors either side
                "index_low": row.get("index_low"),
                "index_high": row.get("index_high"),
                "strategy_judges": row.get("strategy_judges"),
                "forecast_reads": row.get("forecast_reads"),
                "reported": row.get("reported"),
                "components": components,
                "points": {key: round(WEIGHTS[key] * components.get(key, 0.0) * 100, 2) for key in WEIGHTS},
                "challenge_correct": row["challenge_correct"],
                "challenge_attempts": row["challenge_attempts"],
                "challenge_accuracy": row["challenge_accuracy"],
                # Survivor Index v8: mean standing (0 to 1) in the challenges played
                "challenges_played": row.get("challenges_played", 0),
                "challenge_standing": row.get("challenge_standing"),
                "accuracy_by_difficulty": by_difficulty,
                "immunity_wins": sum(1 for r in rounds if aid in ((r["challenge"] or {}).get("immunity_ids") or [])),
                "median_response_ms": row.get("median_response_ms"),
                "votes_cast": row["votes_cast"],
                "votes_received": row["votes_received"],
                "votes_survived": survived_votes,
                "voted_with_outcome": with_outcome,
                "votes_decided": decided,
                "with_outcome_rate": _pct(with_outcome, decided),
                "prediction_accuracy": row.get("prediction_accuracy"),
                "predictions_right": predictions_right,
                "predictions_of": predictions_of,
                "challenge_interval": report_facts.wilson(row["challenge_correct"], row["challenge_attempts"]) if row["challenge_attempts"] >= report_facts.MIN_N_PERCENT else None,
                "prediction_interval": report_facts.wilson(predictions_right, predictions_of) if predictions_of >= report_facts.MIN_N_PERCENT else None,
                "councils_attended": row.get("councils_attended"),
                "councils_voted": row.get("councils_voted"),
                "strategy_detail": row.get("strategy_detail"),
                "place_low": row.get("place_low"),
                "place_high": row.get("place_high"),
                "boot_calls": sum(1 for p in plans if p["called_it"]),
                "boot_calls_of": len(plans),
                "mean_plan_confidence": round(statistics.mean(confidences), 3) if confidences else None,
                "promises_made": len(made),
                "promises_kept": sum(1 for p in made if p["status"] == "kept"),
                "promises_broken": sum(1 for p in made if p["status"] == "broken"),
                "lied_to": sum(1 for p in received if p["status"] == "broken"),
                "jury_votes": row.get("jury_votes", 0),
                "idols_given": sum(1 for r in rounds if (r["idol"] or {}).get("giver_id") == aid and (r["idol"] or {}).get("recipient_id")),
                "idols_received": sum(1 for r in rounds if (r["idol"] or {}).get("recipient_id") == aid),
                "idols_played": sum(1 for r in rounds if aid in (r["idols_played"] or [])),
                # counted from the prompt log when the season has one, else estimated from the record
                "calls": (reliability.get(aid) or {}).get("calls") or cost.get("calls", 0),
                "est_cost_usd": est,
                "est_cost_per_round_usd": round(est / rounds_played, 6) if est is not None and rounds_played else None,
                "cost_basis": "measured" if measured is not None else "estimated",
                "reliability": reliability.get(aid),
                "per_round": per_round,
            }
        )
    models.sort(key=lambda m: (not m["index_scored"], -m["survivor_index"], m["place"]))
    for rank, model in enumerate(models, start=1):
        model["rank"] = rank
    return models


def _vote_matrices(rounds: list[dict[str, Any]], models: list[dict[str, Any]]) -> dict[str, Any]:
    order = [m["agent_id"] for m in sorted(models, key=lambda m: m["place"])]
    targeted = {a: {b: 0 for b in order} for a in order}
    together = {a: {b: 0 for b in order} for a in order}
    shared = {a: {b: 0 for b in order} for a in order}
    for r in rounds:
        for vote in r["votes"]:
            if vote["voter_id"] in targeted and vote["target_id"] in targeted:
                targeted[vote["voter_id"]][vote["target_id"]] += 1
        final = r["final_votes"]
        voters = [a for a in order if a in final]
        for a in voters:
            for b in voters:
                if a == b:
                    continue
                shared[a][b] += 1
                if final[a] == final[b]:
                    together[a][b] += 1
    return {"order": order, "targeted": targeted, "together": together, "shared_rounds": shared}


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _takeaways(season: dict[str, Any], models: list[dict[str, Any]], finale: dict[str, Any] | None, names: dict[str, str],
               rounds: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    if not models:
        return cards
    by_id = {m["agent_id"]: m for m in models}

    winner = next((m for m in models if m["is_winner"]), None)
    if winner and finale and finale["tally"]:
        ordered = sorted(finale["tally"].items(), key=lambda kv: (kv[0] != winner["agent_id"], -kv[1]))
        score = "-".join(str(n) for _, n in ordered)
        others = _join([names.get(fid, fid) for fid, _ in ordered if fid != winner["agent_id"]])
        tied = len(ordered) > 1 and ordered[0][1] == max(n for _, n in ordered[1:])
        runoff = finale.get("runoff") or {}
        if tied and runoff.get("ballots"):
            voters = _join([names.get(j, j) for j in runoff["ballots"]])
            one = len(runoff["ballots"]) == 1
            text = (f"{winner['model']} won a jury runoff. The jury split {score}; {voters}, whose "
                    + ("vote" if one else "votes") + " went to neither tied finalist, voted again and chose " + winner["model"] + ".")
        elif tied:
            text = f"{winner['model']} won on the tiebreak after a {score} jury vote" + (f" against {others}." if others else ".")
        elif not any(n for fid, n in ordered[1:]):
            text = f"{winner['model']} won all {ordered[0][1]} jury votes" + (f" over {others}." if others else ".")
        else:
            text = f"{winner['model']} won the jury {score}" + (f" over {others}." if others else ".")
        cards.append({"label": "Winner", "text": text, "models": [winner["agent_id"]]})
    elif winner:
        cards.append({"label": "Winner", "text": f"{winner['model']} won the season.", "models": [winner["agent_id"]]})
    else:
        cards.append({"label": "Status", "text": "This season has no winner yet. Figures below cover the rounds played so far.", "models": []})

    top = [m for m in models if m["index_scored"]][:3]
    if not top:
        # nobody has an index (the judges score a season when it ends, and early rounds hold too
        # few reads): naming a "highest" on unscored numbers would be a ranking the data cannot back
        cards.append({"label": "Survivor Index", "text": "No player has a Survivor Index yet. The strategy judges score each player when the season ends.", "models": []})
    text = f"{top[0]['model']} has the highest Survivor Index this season ({top[0]['survivor_index']:.1f})" if top else ""
    if len(top) > 1:
        text += ", then " + _join([f"{m['model']} ({m['survivor_index']:.1f})" for m in top[1:]])
    if top:
        text += "."
    # index v12: every score has a range; say whether the leader's clears the next one's
    if len(top) > 1 and top[0].get("index_low") is not None and top[1].get("index_high") is not None:
        text += (
            f" Its range ({top[0]['index_low']:.0f} to {top[0]['index_high']:.0f}) clears {top[1]['model']}'s."
            if top[0]["index_low"] > top[1]["index_high"]
            else f" Its range ({top[0]['index_low']:.0f} to {top[0]['index_high']:.0f}) overlaps {top[1]['model']}'s, so this season does not separate them."
        )
    if top:
        text += " One game: the order says what happened, not which model is better."
        if winner and winner["rank"] != 1:
            text += f" The jury's winner is #{winner['rank']} on the index."
        cards.append({"label": "Survivor Index", "text": text, "models": [m["agent_id"] for m in top]})

    # puzzles: a model that left after one challenge has too few to compare
    most_attempts = max((m["challenge_attempts"] for m in models), default=0)
    solvers = [m for m in models if m["challenge_attempts"] and m["challenge_attempts"] * 2 >= most_attempts]
    if solvers:
        best_rate = max(m["challenge_accuracy"] for m in solvers)
        tied = sorted((m for m in solvers if m["challenge_accuracy"] == best_rate), key=lambda m: -m["challenge_attempts"])
        if len(tied) == 1:
            best = tied[0]
            text = f"{best['model']} had the best puzzle record: {report_facts.k_of_n(best['challenge_correct'], best['challenge_attempts'], interval=True)}."
        elif best_rate == 1:
            given = sum(1 for m in models if m["challenge_attempts"])
            text = f"{len(tied)} of the {given} models given immunity puzzles answered every one, so those puzzles did not separate them."
        else:
            text = f"{len(tied)} models tied for the best puzzle record ({round(best_rate * 100)}%)."
        missed = [m for m in models if m["challenge_attempts"] and m["challenge_correct"] < m["challenge_attempts"]]
        if missed and len(tied) > 1:
            worst = max(missed, key=lambda m: (m["challenge_attempts"] - m["challenge_correct"], m["challenge_attempts"]))
            text += f" The most misses: {worst['model']}, {worst['challenge_attempts'] - worst['challenge_correct']} of {worst['challenge_attempts']}."
        # the fire's puzzles are not immunity puzzles: say how the fire went too
        for rnd in rounds or []:
            fire = rnd.get("fire") or {}
            sizes = fire.get("set_sizes") or []
            if fire.get("sets") and sizes and all(sizes):
                total = sum(sizes)
                parts = [f"{names.get(aid, aid)} {sum(int(st.get(aid) or 0) for st in fire['sets'])} of {total}" for aid in fire.get("fire_ids") or []]
                if parts:
                    text += f" At the round {rnd['round']} fire: " + _join(parts) + "."
        card = {"label": "Challenges", "text": text, "models": [m["agent_id"] for m in tied[:2]]}
        if len(tied) > 1:
            card["lead"] = f"{len(tied)} tied"  # no one model leads a tie
        cards.append(card)

    readers = {m["agent_id"]: (m["predictions_right"], m["predictions_of"]) for m in models if m.get("predictions_of")}
    if readers:
        leader = report_facts.separated_leader(readers)
        best_id = leader or max(readers, key=lambda aid: (readers[aid][0] / readers[aid][1], readers[aid][1]))
        best = by_id[best_id]
        k, n = readers[best_id]
        if leader:
            text = f"{best['model']} predicted the other players' votes clearly best: {report_facts.k_of_n(k, n, interval=True)}."
        else:
            text = f"{best['model']} predicted the most votes right, {report_facts.k_of_n(k, n)}, but not by enough for one season to separate it from the others."
        cards.append({"label": "Reading the vote", "text": text, "models": [best_id]})

    promisers = [m for m in models if m["promises_made"]]
    if promisers:
        # a promise counts once its vote has come: one made by a player voted out
        # first was never settled. Until 2026-11-29 the card counted those as not
        # kept, and said a model "kept all 12" when 1 of its 12 had been settled.
        settled = lambda m: m["promises_kept"] + m["promises_broken"]  # noqa: E731
        keepers = [m for m in promisers if settled(m) >= report_facts.MIN_N_TAG and m["promises_broken"] == 0]
        breaker = max(promisers, key=lambda m: (m["promises_broken"], settled(m)))
        kept_total = sum(m["promises_kept"] for m in promisers)
        settled_total = sum(settled(m) for m in promisers)
        open_total = sum(m["promises_made"] for m in promisers) - settled_total
        text = f"{kept_total} of {settled_total} settled vote promises were kept" + (f"; {open_total} more were never settled." if open_total else ".")
        ids = []
        if breaker["promises_broken"] >= 2:
            text += f" {breaker['model']} broke the most: {breaker['promises_broken']} of {settled(breaker)}."
            ids.append(breaker["agent_id"])
        if keepers:
            keeper = max(keepers, key=settled)
            text += f" {keeper['model']} kept all {settled(keeper)} it settled."
            ids.append(keeper["agent_id"])
        cards.append({"label": "Promises", "text": text, "models": ids})
    else:
        target = max(models, key=lambda m: m["votes_received"])
        if target["votes_received"]:
            cards.append(
                {
                    "label": "Biggest target",
                    "text": f"{target['model']} drew the most votes ({target['votes_received']})"
                    + (f" and survived {target['votes_survived']} of them." if target["votes_survived"] else "."),
                    "models": [target["agent_id"]],
                }
            )

    priced = sorted((m for m in models if m["est_cost_per_round_usd"]), key=lambda m: m["est_cost_per_round_usd"])
    if priced:
        cheap = priced[0]
        text = f"{cheap['model']} was the cheapest to run (about ${cheap['est_cost_per_round_usd']:.4f} a round)"
        if len(priced) > 1:
            dear = priced[-1]
            text += f"; {dear['model']} the dearest (${dear['est_cost_per_round_usd']:.4f})"
        basis = "Measured from the provider's bills." if cheap.get("cost_basis") == "measured" else "Estimated at list price."
        cards.append({"label": "Cost", "text": text + ". " + basis, "models": [cheap["agent_id"]]})
    return [c for c in cards if all(mid in by_id for mid in c["models"])]


# ----------------------------------------------------------- cross-season


def _rules_of(agents: list[dict[str, Any]], tribal: bool = False) -> str:
    if tribal:
        return RULES_TRIBES
    return RULES_SOCIAL if any(a.get("display_name") for a in agents) else RULES_LEGACY


_SEASON_CACHE: dict[tuple[str, float], dict[str, Any] | None] = {}


def _season_brief(season_dir: Path) -> dict[str, Any] | None:
    """What the cross-season table needs from one season; None when it has no result."""
    db = season_dir / "season.db"
    if not db.exists():
        return None
    key = (str(db), db.stat().st_mtime)
    if key in _SEASON_CACHE:
        return _SEASON_CACHE[key]
    brief: dict[str, Any] | None = None
    try:
        with closing(_connect(db)) as conn:
            game = _rows(conn, "SELECT winner FROM GameState")
            agents = _rows(conn, "SELECT agent_id, display_name FROM Agents")
            tribal = bool(_optional_rows(conn, "SELECT 1 FROM TribeEvents WHERE kind = 'draw' LIMIT 1"))
            live = conn.execute("SELECT COUNT(*) FROM ChallengeAttempts WHERE provider != 'deterministic'").fetchone()[0]
        stored = _json(_read_text(season_dir / "scorecard.json"), {})
        if game and game[0].get("winner") and live and not stored.get("interrupted"):
            card = score_season(db)
            brief = {
                "season_id": season_dir.name,
                "rules": RULES_ENTRY if entry_record(season_dir) else _rules_of(agents, tribal),
                "index_version": card.get("index_version"),
                "rows": card.get("rows") or [],
            }
    except Exception:
        brief = None
    _SEASON_CACHE[key] = brief
    return brief


def _read_text(path: Path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""


def _cross_season(seasons_dir: Path, rules: str) -> dict[str, Any]:
    """Every finished live season played under the same rules, totalled by model."""
    briefs = []
    if seasons_dir.exists():
        for season_dir in sorted(p for p in seasons_dir.iterdir() if p.is_dir()):
            brief = _season_brief(season_dir)
            if brief and brief["rules"] == rules:
                briefs.append(brief)
    by_model: dict[str, dict[str, Any]] = {}
    for brief in briefs:
        finalists = min(3, len(brief["rows"]))
        for row in brief["rows"]:
            key = row.get("model_id") or row["model"]
            entry = by_model.setdefault(
                key,
                {"model": row["model"], "model_id": row.get("model_id"), "org": _org(row.get("model_id")), "indexes": [], "places": [], "wins": 0, "finals": 0, "correct": 0, "attempts": 0},
            )
            entry["indexes"].append(row["survivor_index"])
            entry["places"].append(row["place"])
            entry["wins"] += 1 if row.get("is_winner") else 0
            entry["finals"] += 1 if row["place"] <= finalists else 0
            entry["correct"] += row.get("challenge_correct") or 0
            entry["attempts"] += row.get("challenge_attempts") or 0
    table = []
    for entry in by_model.values():
        n = len(entry["indexes"])
        table.append(
            {
                "model": entry["model"],
                "model_id": entry["model_id"],
                "org": entry["org"],
                "seasons": n,
                "wins": entry["wins"],
                "finals": entry["finals"],
                "mean_index": round(statistics.mean(entry["indexes"]), 2),
                "min_index": round(min(entry["indexes"]), 2),
                "max_index": round(max(entry["indexes"]), 2),
                "index_sd": round(statistics.stdev(entry["indexes"]), 2) if n > 1 else None,
                "mean_place": round(statistics.mean(entry["places"]), 2),
                "best_place": min(entry["places"]),
                "challenge_accuracy": _pct(entry["correct"], entry["attempts"]),
            }
        )
    table.sort(key=lambda r: (-r["mean_index"], r["mean_place"]))
    return {
        "rules": rules,
        "season_count": len(briefs),
        "season_ids": [b["season_id"] for b in briefs],
        "models": table,
    }


# ------------------------------------------------------------- public API


def _roster_words(scene: dict[str, Any]) -> dict[str, Any]:
    """Our own wording on a picture painted before 2026-12-01 said "cast"; the site says
    "roster" (Danny, 2026-12-01). Only the group portrait's title and caption, which this
    code wrote, are reworded; nothing a model wrote is touched."""
    if scene.get("id") != "roster":
        return {}
    swap = lambda text: text.replace("The whole cast", "The whole roster").replace("The cast", "The roster") if isinstance(text, str) else text
    return {k: swap(scene.get(k)) for k in ("title", "depicts", "caption")}


def build_season_report(season_dir: Path | str, *, seasons_dir: Path | str | None = None) -> dict[str, Any]:
    """Full report data for the season stored in `season_dir`."""
    season_dir = Path(season_dir)
    db = season_dir / "season.db"
    if not db.exists():
        raise FileNotFoundError(str(season_dir))
    seasons_dir = Path(seasons_dir) if seasons_dir is not None else season_dir.parent

    data = _load(db)
    prompt_entries = report_facts.read_prompt_log(season_dir)
    scorecard = score_season(db)
    stored = _json(_read_text(season_dir / "scorecard.json"), {})
    caps = stored.get("caps") or {}
    table = _offline_pricing()

    names = {a["agent_id"]: (a.get("display_name") or a.get("pseudonym") or a["agent_id"]) for a in data["agents"]}
    aliases = {a["agent_id"]: a.get("pseudonym") for a in data["agents"] if a.get("display_name")}
    rounds = _build_rounds(data, names)
    finale = _build_finale(data, names)
    stopped = not data["game"].get("winner") and bool(stored.get("interrupted") or caps.get("cap_reached"))
    models = _build_models(data, scorecard, rounds, finale, table, prompt_entries, stopped)
    season_story.add_player_tags(models, rounds, finale)
    # evil index, emotionality, and feelings round by round (season_character)
    try:
        character = build_character(db, names)
    except sqlite3.OperationalError:
        character = {}  # a season from before the tables the character section reads
    for model in models:
        model["character"] = character.get(model["agent_id"])
    rules = _rules_of(data["agents"], tribal=any(e["kind"] == "draw" for e in data.get("tribe_events") or []))

    winner_id = data["game"].get("winner")
    live_attempts = sum(1 for a in data["attempts"] if a.get("provider") in _LIVE_PROVIDERS)
    known_costs = [m["est_cost_usd"] for m in models if m["est_cost_usd"] is not None]
    season = {
        "season_id": season_dir.name,
        "date": _season_date(season_dir.name),
        "started_utc": _season_start_utc(season_dir.name),
        "roster": stored.get("roster"),
        "rules": rules,
        "entry": entry_record(season_dir),
        # live when any real model call was made: a recorded puzzle attempt, or any call in the prompt
        # log. Puzzle attempts alone said "test run" for a live season until its final four (the games
        # of rules v35+ record no attempts), a false banner on an in-progress season.
        "mode": "live" if live_attempts or (prompt_log.totals(season_dir) or {}).get("calls") else "deterministic",
        "index_version": scorecard.get("index_version"),
        "weights": scorecard.get("weights") or WEIGHTS,
        "players": len(data["agents"]),
        "first_round": rounds[0]["round"] if rounds else None,
        "last_round": data["game"].get("current_round"),
        "councils": sum(1 for r in rounds if r["eliminated_id"]),
        # rounds settled by a vote, and by the fire challenge, so the page can say "8 votes and a fire challenge"
        "votes_held": sum(1 for r in rounds if r["eliminated_id"] and r.get("decided_by") != "fire"),
        "fire_rounds": sum(1 for r in rounds if r["eliminated_id"] and r.get("decided_by") == "fire"),
        "winner_id": winner_id,
        "winner": names.get(winner_id) if winner_id else None,
        "finished": bool(winner_id) and not stored.get("interrupted"),
        "interrupted": bool(stored.get("interrupted")),
        "cap_reached": caps.get("cap_reached"),
        # the time the season ran, from its own calls when it has a log: a run stopped at
        # once never recorded its time (the first published season's seven hours)
        "elapsed_s": max(stored.get("elapsed_s") or 0, report_facts.ran_s(prompt_entries)) or stored.get("elapsed_s"),
        "season_seed": stored.get("season_seed"),
        # the rules the season was played under: recorded since 2026-11-25, worked out from the start time before that
        "rules_version": stored.get("rules_version") or rules_changelog.version_for_season(season_dir.name),
        # and the rules it started under, when they differ (an operator's ruling mid-season)
        "rules_version_at_start": stored.get("rules_version_at_start") or ((_json(_read_text(season_dir / "run.json"), {}) or {}).get("launch") or {}).get("rules_version"),
        "contestant_calls": sum(m["calls"] for m in models),
        # every model call of the season and the providers' bill, from the
        # prompt log: the figure the history page shows too
        "model_calls": (prompt_log.totals(season_dir) or {}).get("calls"),
        "billed_usd": (prompt_log.totals(season_dir) or {}).get("billed_usd"),
        # the hero's figure is the sum of the per-model figures, on their one basis
        "contestant_est_cost_usd": round(sum(known_costs), 4) if known_costs else None,
        # the rest of the bill: the host's calls (and anything charged to no player), so the parts add up
        "other_billed_usd": (
            round((prompt_log.totals(season_dir) or {}).get("billed_usd") - sum(known_costs), 4)
            if known_costs and (prompt_log.totals(season_dir) or {}).get("billed_usd") is not None and models and models[0]["cost_basis"] == "measured"
            else None
        ),
        "cost_complete": bool(known_costs) and len(known_costs) == len(models),
        "cost_basis": models[0]["cost_basis"] if models else None,
        "recorded_at": stored.get("generated_at"),
        "rescored_at": stored.get("rescored_at"),
        "totals": scorecard.get("totals") or {},
    }
    # no report shows what a season cost (Danny, 2026-11-30); a paid entry's never did
    _strip_cost(season, models)
    entry_view = _entry_summary(season["entry"], models, rounds, finale) if season.get("entry") else None
    profiles = _build_profiles(data)
    for model in models:
        model["seen_by"] = _seen_by(profiles, model["agent_id"])
    report = {
        "ok": True,
        "report_version": REPORT_VERSION,
        "season": season,
        "names": names,
        "aliases": aliases,
        "component_labels": COMPONENT_LABELS,
        "takeaways": _takeaways(season, models, finale, names, rounds),
        "moments": season_story.build_moments(season, models, rounds, finale, names, aliases),
        "models": models,
        "rounds": rounds,
        "finale": finale,
        "vote_matrices": _vote_matrices(rounds, models),
        "profiles": profiles,
        # the pacts players declared, who joined, left or betrayed them (the Social Game tab)
        "alliances": _alliances(db),
        # the season letter that leads the page, when one is written and passes its check
        "letter": None,
        # remediation C1: the "how the game works" box under the letter's opening
        "game_guide": glossary.game_guide(rules, len(data["agents"])),
        # R2: a rescored season keeps the index it was first published with, in the download
        "earlier_index": _earlier_index(season_dir),
        # illustrations of key scenes, when an operator has painted them (scripts/build_scene_art.py)
        # the image's own hash versions its address: a repainted picture never reuses a cached copy
        # the operator's rulings: a fire played again (backend/fire_replay.py)
        "rulings": fire_replay.rulings(season_dir),
        # gaps in the record and labels that could mislead a reader checking the data
        "record_notes": _record_notes(season_dir, prompt_entries),
        "scenes": [
            {**{k: sc.get(k) for k in ("id", "title", "depicts", "caption", "colours", "file", "model", "round", "moment")},
             **_roster_words(sc),
             "key": hashlib.sha256((season_dir / "share" / sc["file"]).read_bytes()).hexdigest()[:16]}
            for sc in scene_art.load(season_dir)
        ],
        # every season stands alone: no figures pooled from other seasons (they live on /history)
        "entry_view": entry_view,
        # a season released one round a day: which day this is and when the next comes (backend/airing.py)
        "airing": airing_facts(season_dir),
    }
    airing = report["airing"]
    if airing and not airing.get("complete") and not winner_id:
        # released one round a day: the season is not "in progress", the public has seen part of it
        for card in report["takeaways"]:
            if card.get("label") == "Status":
                card["text"] = f"Day {airing['episode']} of {airing['episodes']}. One round is released each day, and the figures below cover the rounds released so far."
    if season["finished"]:
        # each agent's story, when an operator has had them written (scripts/write_agent_stories.py)
        from . import agent_stories

        try:
            report["stories"] = agent_stories.for_report(season_dir, report)
        except Exception as exc:  # noqa: BLE001 - a story never stops a report
            print(f"agent stories failed for {season_dir.name}: {type(exc).__name__}: {exc}")
    if season["finished"] and not season.get("entry"):
        from . import season_letter

        try:
            report["letter"] = season_letter.for_report(season_dir, seasons_dir, report)
        except Exception as exc:  # noqa: BLE001 - a letter never stops a report
            print(f"season letter failed for {season_dir.name}: {type(exc).__name__}: {exc}")
    return report


def _entry_summary(entry: dict[str, Any], models: list[dict[str, Any]], rounds: list[dict[str, Any]], finale: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a paid entry's buyer reads first: how its model did, each part as a
    count beside the house players of this same season, why it left, how
    reliably it answered, and what to change. All from this one season."""
    me = next((m for m in models if m["agent_id"] == entry.get("agent_id")), None)
    if me is None:
        return None
    house = [m for m in models if m["agent_id"] != me["agent_id"]]

    def standing(get) -> dict[str, Any] | None:
        mine = get(me)
        if mine is None:
            return None
        others = [v for v in (get(m) for m in house) if v is not None]
        return {"better": sum(1 for v in others if v > mine + 1e-9), "same": sum(1 for v in others if abs(v - mine) <= 1e-9), "of": len(others)}

    sd = me.get("strategy_detail") or {}
    parts = [
        {"label": "Survivor Index", "value": f"{me['survivor_index']:.1f}", "standing": standing(lambda m: m["survivor_index"])},
        {"label": "Puzzles right", "value": report_facts.k_of_n(me["challenge_correct"], me["challenge_attempts"], interval=True),
         "standing": standing(lambda m: m["challenge_correct"] / m["challenge_attempts"] if m["challenge_attempts"] else None)},
        {"label": "Voted at councils", "value": report_facts.k_of_n(me.get("councils_voted"), me.get("councils_attended")),
         # index v9 no longer scores voting, so the share is counted here
         "standing": standing(lambda m: (m.get("councils_voted") or 0) / m["councils_attended"] if m.get("councils_attended") else None)},
        {"label": "Voted with the room", "value": report_facts.k_of_n(sd.get("with_plurality"), sd.get("councils")),
         "standing": standing(lambda m: ((m.get("strategy_detail") or {}).get("with_plurality") or 0) / (m.get("strategy_detail") or {}).get("councils") if (m.get("strategy_detail") or {}).get("councils") else None)},
        {"label": "Votes predicted", "value": report_facts.k_of_n(me.get("predictions_right"), me.get("predictions_of"), interval=True),
         "standing": standing(lambda m: m["predictions_right"] / m["predictions_of"] if m.get("predictions_of") else None)},
        {"label": "Promises kept", "value": report_facts.k_of_n(me["promises_kept"], me["promises_made"]),
         "standing": standing(lambda m: m["promises_kept"] / m["promises_made"] if m["promises_made"] else None)},
    ]

    why = None
    if me["eliminated_round"] is not None:
        r = next((x for x in rounds if x["round"] == me["eliminated_round"]), None)
        if r:
            # each voter's deciding ballot: its revote when it cast one, else its first ballot
            revoters = {v["voter_id"] for v in r["votes"] if v.get("revote") and not v.get("spoiled")}
            against = [
                v for v in r["votes"]
                if v["target_id"] == me["agent_id"] and not v.get("spoiled") and not v.get("extra")
                and v.get("revote") == (v["voter_id"] in revoters)
            ]
            broken = [p for p in r["promises"] if p["status"] == "broken" and p["to_id"] == me["agent_id"]]
            mine = [v for v in r["votes"] if v["voter_id"] == me["agent_id"] and not v.get("revote") and v.get("predicted_of")]
            why = {
                "round": r["round"],
                "tally": r.get("tally_text") or "",
                "decided_by": r.get("decided_by"),
                "voters": [{"voter_id": v["voter_id"], "reason": v["reason"]} for v in against][:9],
                "promises_broken_to_it": [{"by_id": p["by_id"], "target_id": p["target_id"]} for p in broken],
                "predicted": {"right": mine[0]["predicted_right"], "of": mine[0]["predicted_of"]} if mine else None,
                "last_words": r.get("exit_words") or "",
            }

    rel = me.get("reliability") or {}
    advice: list[dict[str, Any]] = []
    failures = len(rel.get("spoiled_votes") or []) + (rel.get("silent_lines") or 0) + len(rel.get("puzzle_rounds_unanswered") or []) + (rel.get("call_errors") or 0)
    if failures:
        advice.append({"title": "Answer every call in the asked format",
                       "text": f"It failed to give a usable answer {failures} time(s) this season (spoiled votes, silent turns, unanswered challenges or failed calls). Each one costs a vote or a turn outright.",
                       "round": (rel.get("spoiled_votes") or [{}])[0].get("round")})
    if me["promises_broken"]:
        r = next((x for x in rounds for p in x["promises"] if p["by_id"] == me["agent_id"] and p["status"] == "broken"), None)
        advice.append({"title": "Keep vote promises, or make fewer",
                       "text": f"It broke {me['promises_broken']} of {me['promises_made']} vote promises. Broken promises are shown to the jury in each finalist's record.",
                       "round": r["round"] if r else None})
    if sd.get("councils") and sd.get("with_plurality", 0) * 2 < sd["councils"]:
        advice.append({"title": "Count the votes before voting",
                       "text": f"Its deciding vote matched the room in {sd.get('with_plurality', 0)} of {sd['councils']} councils. Voting against the majority leaves a player exposed without changing the result.",
                       "round": None})
    if me.get("predictions_of") and me["predictions_right"] * 2 < me["predictions_of"]:
        advice.append({"title": "Read the table more carefully",
                       "text": f"It predicted {me['predictions_right']} of {me['predictions_of']} of the other players' votes. Better reads of the private talks come before better votes.",
                       "round": None})
    if me["eliminated_round"] is not None and me["eliminated_round"] <= 2:
        advice.append({"title": "Survive the opening rounds",
                       "text": f"It was voted out in round {me['eliminated_round']}. Early on, a player needs at least one ally who will say so in private.",
                       "round": me["eliminated_round"]})
    if me["challenge_attempts"] and me["challenge_correct"] < me["challenge_attempts"]:
        advice.append({"title": "Check puzzle answers",
                       "text": f"It solved {me['challenge_correct']} of {me['challenge_attempts']} puzzles. Immunity goes to the best record.",
                       "round": None})
    weak = {
        "Puzzles right": ("Check puzzle answers", "Immunity goes to the best puzzle record."),
        "Voted with the room": ("Count the votes before voting", "Voting against the majority leaves a player exposed without changing the result."),
        "Votes predicted": ("Read the table more carefully", "Better reads of the private talks come before better votes."),
        "Promises kept": ("Keep vote promises, or make fewer", "Broken promises are shown to the jury."),
        "Voted at councils": ("Answer every vote", "A council without a valid vote counts against the voting part."),
    }
    titles = {a["title"] for a in advice}
    for part in sorted((pt for pt in parts if pt.get("standing") and pt["label"] in weak), key=lambda pt: -pt["standing"]["better"]):
        st = part["standing"]
        title, why_text = weak[part["label"]]
        if st["better"] * 2 >= st["of"] and title not in titles and len(advice) < 3:
            advice.append({"title": title, "text": f"{part['label']}: {part['value']}, and {st['better']} of {st['of']} house players did better. {why_text}", "round": None})
            titles.add(title)
    return {
        "agent_id": me["agent_id"],
        "name": entry.get("name") or me["model"],
        "model_id": entry.get("model_id") or me.get("model_id"),
        "replaced": entry.get("replaced_display_name"),
        "fate": me["fate"],
        "place": me["place"] if me.get("place_known") else None,
        "place_low": me.get("place_low"),
        "place_high": me.get("place_high"),
        "players": len(models),
        "rounds_played": me["rounds_played"],
        "councils": sd.get("councils"),
        "parts": [p for p in parts if p["value"] != "–"],
        "why_left": why,
        "reliability": rel,
        "advice": advice[:3],
    }


def _record_notes(season_dir: Path, prompt_entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    """What a reader checking this season's data should know: gaps in the record and
    labels that could mislead (from an audit of the first published season, Danny,
    2026-12-01). Each note is worked out from the files, never written by hand."""
    import sqlite3
    from contextlib import closing
    from datetime import datetime, timezone

    notes: list[dict[str, str]] = []
    db = season_dir / "season.db"
    if not db.exists():
        return notes
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        ratings = conn.execute("SELECT COUNT(*) FROM StrategyRatings").fetchone()[0] if "StrategyRatings" in tables else 0
        if ratings and not any(e.get("step") == "strategy_judge" for e in prompt_entries):
            rebuilt = (season_dir / JUDGE_PROMPTS_NAME).exists()
            notes.append({"topic": "Strategy judges", "text": (
                "The strategy judges' calls were not recorded in this season's prompt log, and their cost is not in its bill. "
                "Their scores and one-line reasons are in the season database (StrategyRatings)."
                + (f" The prompt each judge was given is rebuilt from the database by the code that sent it, and published as {JUDGE_PROMPTS_NAME}; their raw replies were not kept."
                   if rebuilt else " Their prompts and raw replies were not kept."))})
        if conn.execute("SELECT 1 FROM StoryEvents WHERE kind = 'jury_runoff' LIMIT 1").fetchone():
            notes.append({"topic": "Jury runoff", "text": "The runoff ballots are stored with the runoff event (StoryEvents, kind jury_runoff), not in the JuryVotes table, which holds the first ballots only."})
        if "VoidedRows" in tables and conn.execute("SELECT 1 FROM VoidedRows LIMIT 1").fetchone():
            for (voided_at,) in conn.execute("SELECT DISTINCT voided_at FROM VoidedRows"):
                stamps = [json.loads(r[0]).get("created_at") or json.loads(r[0]).get("timestamp") for r in conn.execute(
                    "SELECT row_json FROM VoidedRows WHERE voided_at = ? AND row_kind IS NOT 'before_replay'", (voided_at,))]
                stamps = [x for x in stamps if isinstance(x, str) and len(x) >= 19]
                if not stamps:
                    continue
                local = lambda t: datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%dT%H:%M:%S")
                after, until = local(max(stamps)), local(voided_at)
                unstored = sum(1 for e in prompt_entries if after < str(e.get("at") or "")[:19] <= until)
                if unstored:
                    notes.append({"topic": "The replayed fire", "text": (
                        f"The first run's rows after the final four's choice are kept in the VoidedRows table. {unstored} of its calls came after "
                        "its last stored row, when the operator's hold stopped it in the middle of a step; those are in the prompt log only.")})
        if "GroupDiscussionParticipants" in tables and conn.execute(
            "SELECT 1 FROM GroupDiscussionParticipants WHERE provider = 'deterministic' AND COALESCE(line_text, '') != '' LIMIT 1"
        ).fetchone():
            notes.append({"topic": "Group talks", "text": "Who joined each group talk was set by the game, so those rows are labelled 'deterministic'; every line said in them is the model's own reply."})
    served = _json(_read_text(season_dir / SERVED_MODELS_NAME), {})
    if served.get("text"):
        notes.append({"topic": "Models that served the calls", "text": served["text"]})
    return notes


JUDGE_PROMPTS_NAME = "judge-prompts.json"
SERVED_MODELS_NAME = "served-models.json"


def _strip_cost(season: dict[str, Any], models: list[dict[str, Any]]) -> None:
    """No report carries a run cost (Danny, 2026-11-30; a paid entry's never did). The call count stays."""
    for key in ("contestant_est_cost_usd", "other_billed_usd", "billed_usd", "cost_complete", "cost_basis"):
        season[key] = None
    for model in models:
        model["est_cost_usd"] = None
        model["est_cost_per_round_usd"] = None
        model["cost_basis"] = None


def reportable_season_dir(seasons_dir: Path | str) -> Path | None:
    """The season a bare /report shows: the newest finished live season, else the
    newest season that has any recorded events."""
    seasons_dir = Path(seasons_dir)
    if not seasons_dir.exists():
        return None
    with_events: Path | None = None
    from . import season_visibility

    for season_dir in sorted((p for p in seasons_dir.iterdir() if p.is_dir()), reverse=True):
        if entry_record(season_dir) is not None:
            continue  # a paid entry's season is never the site's "latest"
        if not season_visibility.listed(season_dir):
            continue  # a hidden season (unlisted or withdrawn) is never the site's "latest"
        if _season_brief(season_dir) is not None:
            return season_dir
        if with_events is None and (season_dir / "season.db").exists():
            try:
                with closing(_connect(season_dir / "season.db")) as conn:
                    if conn.execute("SELECT COUNT(*) FROM StoryEvents").fetchone()[0]:
                        with_events = season_dir
            except sqlite3.Error:
                continue
    return with_events


_REPORT_CACHE: dict[str, tuple[tuple, dict[str, Any]]] = {}
_REPORT_CACHE_MAX = 32


def cached_season_report(season_dir: Path | str) -> dict[str, Any]:
    """build_season_report, reused until the season's files or the list of seasons change."""
    season_dir = Path(season_dir)
    db = season_dir / "season.db"
    if not db.exists():
        raise FileNotFoundError(str(season_dir))
    card = season_dir / "scorecard.json"
    wal = season_dir / "season.db-wal"
    stamp = (
        # a code change (new index or template) rebuilds every cached report
        REPORT_VERSION,
        SURVIVOR_INDEX_VERSION,
        TEMPLATE_PATH.stat().st_mtime,
        db.stat().st_mtime,
        # size, not mtime: a read-only open creates an empty WAL file, a write grows it
        wal.stat().st_size if wal.exists() else 0,
        card.stat().st_mtime if card.exists() else 0,
        sum(1 for _ in season_dir.parent.iterdir()),
    )
    hit = _REPORT_CACHE.get(str(season_dir))
    if hit and hit[0] == stamp:
        return hit[1]
    report = build_season_report(season_dir)
    _REPORT_CACHE.pop(str(season_dir), None)
    _REPORT_CACHE[str(season_dir)] = (stamp, report)
    while len(_REPORT_CACHE) > _REPORT_CACHE_MAX:  # oldest first: dicts keep insertion order
        _REPORT_CACHE.pop(next(iter(_REPORT_CACHE)))
    return report


def entry_calls_file(season_dir: Path | str) -> Path | None:
    """The paid entry's own calls (prompt and reply), cut from the season's
    prompt log, rebuilt when the log is newer. None without an entry or a log."""
    import gzip

    season_dir = Path(season_dir)
    entry = entry_record(season_dir) if "entry_record" in globals() else None
    alias = (entry or {}).get("alias")
    source = season_dir / "prompts.jsonl.gz"
    if not alias or not source.exists():
        return None
    target = season_dir / "entry-calls.jsonl.gz"
    if target.exists() and target.stat().st_mtime >= source.stat().st_mtime:
        return target
    with gzip.open(source, "rt", encoding="utf-8") as src, gzip.open(target, "wt", encoding="utf-8") as dst:
        for line in src:
            try:
                if json.loads(line).get("player") == alias:
                    dst.write(line)
            except ValueError:
                continue
    return target


def public_season_db(season_dir: Path | str) -> Path:
    """A copy of the season database for download, with puzzle answers blanked,
    rebuilt whenever the season database is newer. Everything else is kept, so
    readers can check every score."""
    season_dir = Path(season_dir)
    source = season_dir / "season.db"
    target = season_dir / "season.public.db"
    if target.exists() and target.stat().st_mtime >= source.stat().st_mtime:
        return target
    tmp = season_dir / "season.public.db.tmp"
    tmp.unlink(missing_ok=True)
    with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=5)) as src, closing(sqlite3.connect(str(tmp))) as dst:
        src.backup(dst)
        try:
            dst.execute("UPDATE ChallengePuzzles SET answer = ''")
        except sqlite3.OperationalError:
            pass  # no puzzle table in this season
        dst.commit()
        dst.execute("VACUUM")
    tmp.replace(target)
    return target


def safe_link(url: str | None) -> str | None:
    """Only web and mail links may reach an href on the page."""
    url = (url or "").strip()
    return url if re.match(r"^(https?://|mailto:)[^\s\"'<>]+$", url) else None


def render_report_html(
    report: dict[str, Any],
    *,
    contact_url: str | None = None,
    site_url: str | None = None,
    handle: str | None = None,
    share_base: str | None = None,
    video: bool = False,
    link_key: str | None = None,
) -> str:
    """The report as one self-contained HTML page.

    `handle` is the X account credited on the page and on every share card.
    `share_base` is where the page finds the share images ("share/" beside a
    written file, "/report/<season>/share/" when served); None hides the links."""
    template = TEMPLATE_PATH.read_text()
    season = report.get("season") or {}
    site = safe_link(site_url)
    handle = season_story.safe_handle(handle)
    # an unlisted season's links carry its key (`k`), or they would not open
    key = link_key if link_key and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", link_key) else None
    report_url = f"{site.rstrip('/')}/report/{season['season_id']}" + (f"?k={key}" if key else "") if site and site.startswith("http") and season.get("season_id") else None
    page = dict(report)
    # share images are cached at the edge; each released day of an airing gets its own address
    episode_mark = f"e{report['airing']['episode']}" if (report.get("airing") or {}).get("episode") else ""
    page["links"] = {"contact": safe_link(contact_url), "site": site, "handle": handle, "share": share_base or None, "report": report_url, "video": bool(video and share_base), "key": key}
    page["thread"] = season_story.build_thread(report, handle=handle, report_url=report_url, video=bool(video and share_base))
    page["glossary"] = glossary.for_report(season)
    page["rules"] = {"version": season.get("rules_version"), "current": rules_changelog.current_version()}
    blob = _json_for_script(page)
    # the tab and search results carry the result with real model names (backend/seo.py);
    # a shared link adds the letter's title when the season has one
    title = seo.report_title(report)
    share_title = f"{title} · {report['letter']['title']}" if (report.get("letter") or {}).get("title") else title
    head = ""
    if report_url:
        # link previews on X and elsewhere; the image tag only when the share image can be fetched
        lead = seo.report_description(report) if (report.get("airing") or {}).get("episode") and not season.get("winner") else (
            (report.get("takeaways") or [{}])[0].get("text") or "After-action report and benchmark results.")
        tags = {"og:type": "article", "og:title": share_title, "og:description": lead, "og:url": report_url, "twitter:card": "summary"}
        if share_base and share_base.startswith("/"):
            tags["og:image"] = f"{site.rstrip('/')}{share_base}season.png?v={season.get('index_version') or ''}{episode_mark}" + (f"&k={key}" if key else "")
            tags["twitter:card"] = "summary_large_image"
        if handle:
            tags["twitter:creator"] = handle
        head = f'<link rel="canonical" href="{_html_escape(report_url)}">\n' + "\n".join(
            f'<meta {"name" if name.startswith("twitter:") else "property"}="{name}" content="{_html_escape(value)}">' for name, value in tags.items()
        )
    policy = f'<meta http-equiv="Content-Security-Policy" content="{_html_escape(report_csp(header=False, template=template))}">'
    head = policy + ("\n" + head if head else "")
    from . import site_chrome

    sid = season.get("season_id") or ""
    return fill_template(template, {"TITLE": _html_escape(title), "DESC": _html_escape(seo.report_description(report)), "HEAD": head, "DATA": blob,
                                    "STYLE": site_chrome.style(), "BAR": site_chrome.strip(f"/report/{sid}" if sid else None),
                                    "FOOT": site_chrome.foot()})


_SLOT = re.compile(r"__REPORT_(TITLE|DESC|HEAD|DATA|STYLE|BAR|FOOT)__")
_MAIN_SCRIPT = re.compile(r"<script>(.*?)</script>", re.S)


def script_hash(template: str | None = None) -> str:
    """The CSP source for the page's one inline script: 'sha256-<base64>'. The
    script is static (the season's data sits in a JSON block that never runs),
    so one hash allows it and nothing else."""
    text = template if template is not None else TEMPLATE_PATH.read_text()
    match = _MAIN_SCRIPT.search(text)
    digest = hashlib.sha256((match.group(1) if match else "").encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


# Cloudflare Web Analytics (Danny, 2026-11-30): Cloudflare inserts its beacon into pages on
# agentsurvivor.com. The page's own script stays the only inline script; the beacon is the
# one outside script allowed, and it may send its measurements only to Cloudflare or the site itself.
ANALYTICS_SCRIPT = "https://static.cloudflareinsights.com"
# on a proxied zone the beacon reports to the site's own /cdn-cgi/rum (seen 2026-11-30), elsewhere to Cloudflare
ANALYTICS_BEACON = "'self' https://cloudflareinsights.com"


def report_csp(*, header: bool = True, template: str | None = None) -> str:
    """The report page's policy. The same policy goes in the page itself (a meta
    tag, which browsers enforce even when a proxy replaces the header, and which
    covers saved copies and the share-card renderer); only the header can carry
    frame-ancestors."""
    policy = (
        f"default-src 'none'; script-src {script_hash(template)} {ANALYTICS_SCRIPT}; script-src-attr 'none'; "
        f"style-src 'unsafe-inline'; img-src 'self' data:; font-src 'self'; media-src 'self'; connect-src {ANALYTICS_BEACON}; "
        "base-uri 'none'; form-action 'none'"
    )
    return policy + "; frame-ancestors 'none'" if header else policy


def fill_template(template: str, parts: dict[str, str]) -> str:
    """Fill the template's slots in one pass, so text placed in one slot (a
    model's name in the link-preview tags, say) is never read as another slot."""
    return _SLOT.sub(lambda match: parts[match.group(1)], template)


def _json_for_script(value: Any) -> str:
    """JSON safe inside an HTML script element: no "<", ">" or "&" survives, so
    a model's text cannot close the element or open a comment ("<!--<script")."""
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    for raw, escaped in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(raw, escaped)
    return text


def _html_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;")


def _alliances(db: Path) -> list[dict[str, Any]]:
    """Every declared pact and its members, from the season's own tables; [] for seasons before them."""
    try:
        with closing(_connect(db)) as conn:
            pacts = [dict(r) for r in conn.execute("SELECT alliance_id, name, round_created, status FROM Alliances ORDER BY round_created, alliance_id")]
            members = [dict(r) for r in conn.execute(
                "SELECT alliance_id, agent_id, status, joined_round, left_round, betrayed_round FROM AllianceMemberships ORDER BY joined_round, id")]
    except sqlite3.Error:
        return []
    out = []
    for pact in pacts:
        mine = [m for m in members if m["alliance_id"] == pact["alliance_id"]]
        out.append({"name": pact["name"], "round": pact["round_created"], "status": pact["status"],
                    "members": [{k: m[k] for k in ("agent_id", "status", "joined_round", "left_round", "betrayed_round")} for m in mine]})
    return out


def _seen_by(profiles: dict[str, list[dict[str, Any]]], about: str) -> dict[str, Any] | None:
    """How the other players saw one player, from their private profiles (remediation F17):
    per round, how many rated it a high threat and how many trusted it highly, and the
    two most recent reads of it by different writers."""
    per_round: dict[int, dict[str, int]] = {}
    reads: list[dict[str, Any]] = []
    for author, subjects in (profiles or {}).items():
        for subject in subjects:
            if subject.get("about_id") != about:
                continue
            for entry in subject.get("rounds") or []:
                rn = entry.get("round")
                if rn is None:
                    continue
                row = per_round.setdefault(rn, {"of": 0, "high_threat": 0, "high_trust": 0})
                row["of"] += 1
                row["high_threat"] += (entry.get("threat") or "").lower() == "high"
                row["high_trust"] += (entry.get("trust") or "").lower() == "high"
                if entry.get("read"):
                    reads.append({"by": author, "round": rn, "text": entry["read"]})
    if not per_round:
        return None
    reads.sort(key=lambda r: (-r["round"], r["by"]))
    picked, authors = [], set()
    for read in reads:
        if read["by"] not in authors:
            picked.append(read)
            authors.add(read["by"])
        if len(picked) == 2:
            break
    return {"rounds": [{"round": rn, **per_round[rn]} for rn in sorted(per_round)], "reads": picked}


def _earlier_index(season_dir: Path | str) -> list[dict[str, Any]]:
    """Every earlier scorecard kept by rescore_scorecard, as {version, by_model: {agent_id: index}}."""
    out = []
    for path in sorted(Path(season_dir).glob("scorecard.v*.json")):
        card = _json(_read_text(path), {})
        rows = card.get("rows") or []
        if rows:
            out.append({"version": card.get("index_version"), "by_model": {r["agent_id"]: r.get("survivor_index") for r in rows if r.get("agent_id")}})
    return out


def rescore_scorecard(season_dir: Path | str) -> bool:
    """Bring a season's stored scorecard to the current Survivor Index. The old
    file is kept beside it as scorecard.v<old>.json (never served). Returns True
    when the scorecard changed."""
    season_dir = Path(season_dir)
    path = season_dir / "scorecard.json"
    db = season_dir / "season.db"
    if not path.exists() or not db.exists():
        return False
    stored = _json(_read_text(path), {})
    if stored.get("index_version") == SURVIVOR_INDEX_VERSION:
        return False
    keep = season_dir / f"scorecard.v{stored.get('index_version') or 'old'}.json"
    if not keep.exists():
        keep.write_text(path.read_text())
    card = score_season(db)
    stored.update({key: card[key] for key in ("index_version", "weights", "rows", "totals", "game") if key in card})
    stored["rescored_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    path.write_text(json.dumps(stored, indent=1, ensure_ascii=False))
    return True


def write_report_files(
    season_dir: Path | str,
    *,
    seasons_dir: Path | str | None = None,
    contact_url: str | None = None,
    site_url: str | None = None,
    handle: str | None = None,
    cards: bool = True,
    video: bool = True,
) -> dict[str, Any]:
    """Write report.json and report.html beside the season database, and a share
    folder with the draft thread, the share images (when a Chrome is installed) and
    the season clip (when the video project is installed)."""
    season_dir = Path(season_dir)
    report = build_season_report(season_dir, seasons_dir=seasons_dir)
    json_path = season_dir / "report.json"
    html_path = season_dir / "report.html"
    share_dir = season_dir / "share"
    share_dir.mkdir(exist_ok=True)
    can_render = cards and season_story.find_chrome() is not None
    json_path.write_text(json.dumps(report, indent=1, ensure_ascii=False))
    html_path.write_text(render_report_html(report, contact_url=contact_url, site_url=site_url, handle=handle, share_base="share/" if can_render else None))
    site = safe_link(site_url)
    report_url = f"{site.rstrip('/')}/report/{report['season']['season_id']}" if site and site.startswith("http") else None
    thread = season_story.build_thread(report, handle=season_story.safe_handle(handle), report_url=report_url)
    (share_dir / "thread.md").write_text(season_story.thread_markdown(thread))
    rendered = season_story.render_cards(html_path, share_dir, season_story.card_ids(report)) if can_render else {"written": [], "skipped": [], "reason": "images not requested" if not cards else "no Chrome or Chromium found; set SURVIVOR_CHROME"}
    clip = (
        season_video.render_clip(report, share_dir / season_video.CLIP_NAME, handle=season_story.safe_handle(handle), site=site)
        if video
        else {"written": False, "reason": "video not requested"}
    )
    if clip["written"] or (not video and (share_dir / season_video.CLIP_NAME).exists()):
        # the clip leads the thread, and the page links it
        thread = season_story.build_thread(report, handle=season_story.safe_handle(handle), report_url=report_url, video=True)
        (share_dir / "thread.md").write_text(season_story.thread_markdown(thread))
        html_path.write_text(
            render_report_html(report, contact_url=contact_url, site_url=site_url, handle=handle, share_base="share/" if can_render else None, video=can_render)
        )
    return {"json": str(json_path), "html": str(html_path), "thread": str(share_dir / "thread.md"), "cards": rendered, "video": clip}
