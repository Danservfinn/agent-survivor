from __future__ import annotations

import argparse
import hashlib
import copy
import json
import os
import random
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from .benchmark_scoring import plan_confidence
from .database import (
    FIRST_ROUND,
    ensure_database,
    get_db_connection,
    json_dumps,
    round_start_step,
    row_to_dict,
    seed_demo,
)
from . import fire, party_games, player_profiles, strategy_games, tribe_challenge, tribes
from .strategy_challenge import LOWEST_UNIQUE, PICK_FIELDS, clean_pick, highest_pick, is_strategy_round, lowest_unique_winner, pick_task
from .auction import ITEMS as AUCTION_ITEMS, auction_due, bids_json, clean_bids, extra_votes_for_round, holds as holds_advantage, tokens as auction_tokens, winners as auction_winners
from .advantages import find_talk, line_stamps, overheard_text, receipts_for, spy_caught, with_stamps
from .inner_life import record_lie, record_thought
from .llm_context import add_open_promise, build_agent_episode_context, build_host_episode_context, context_digest, public_record
from .challenge_bank import LADDER_LEVELS, LADDER_TIERS, RUNG_WEIGHTS, grade_answer, ladder_for_round
from .live_cost import estimate_step_cost_usd, get_pricing_table
from .llm_config import (
    PROVIDER_OLLAMA,
    failed_llm_provider,
    advantages_enabled,
    get_llm_settings,
    feelings_enabled,
    host_questions_enabled,
    inner_life_enabled,
    jury_rule,
    live_llm_provider,
    prompt_profile,
    secret_ballot,
    should_use_live_llm,
)
from .openrouter_client import (
    error_category,
    AgentAction,
    ChallengeSolution,
    HostNarration,
    SeasonInterrupted,
    InvalidModelReply,
    request_host_event_text,
    request_agent_action,
    request_challenge_solution,
    request_host_narration,
    request_host_fact_check,
    request_host_questions,
    request_private_writing,
)
from .viewer_state import viewer_state_summary

DURATION_SCALE = 0.75

ROUND_OPENING_STEPS = [
    "camp_pre_challenge_read",
    "camp_pre_challenge_confessional",
    "camp_pre_challenge_numbers",
    "camp_pre_challenge_swing",
    "camp_pre_challenge_wildcard",
    "challenge_intro",
    "challenge_attempts",
    "challenge_result",
    "challenge_gift",
    "challenge_solver_spotlight",
    "camp_strategy",
    "camp_strategy_immunity_holder",
    "camp_strategy_swing_check",
    "camp_strategy_wildcard",
    "camp_strategy_counter_read",
    "camp_conversation_majority",
    "camp_conversation_counter",
    "confessional_driver",
    "confessional_blindside",
]

PRE_VOTE_STEPS = [
    "tribal_open",
    "tribal_question_pressure",
    "tribal_answer_pressure",
    "tribal_question_trust",
    "tribal_answer_trust",
    "tribal_vote_call",
]

POST_VOTE_STEPS = [
    "elimination",
    "exit_confessional",
    "memory_update",
]

GENERATED_BEAT_INTENTS: dict[str, dict[str, Any]] = {
    "camp_pre_challenge_read": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "shoreline_two_shot",
        "title": "Camp | Before the Challenge",
        "actor_roles": ["agent-alpha", "agent-bravo"],
        "target_roles": ["agent-delta"],
        "response_kind": "conversation",
        "intent": "Before the challenge, two models discuss how immunity could change the vote and which competitor is hardest to sit beside later.",
        "subtitle_hint": "The tribe maps out risk before immunity is decided.",
        "duration_ms": 11000,
        "animation": "camp_strategy",
    },
    "camp_pre_challenge_confessional": {
        "kind": "confessional",
        "scene": "confessional",
        "shot": "direct_to_camera",
        "title_suffix": "Pre-Challenge Confessional",
        "actor_roles": ["agent-delta"],
        "target_roles": [],
        "response_kind": "confessional",
        "intent": "A contestant explains how the upcoming puzzle can change their voting leverage.",
        "subtitle_hint": "Before immunity",
        "duration_ms": 10000,
        "animation": "confessional_cut",
    },
    "camp_pre_challenge_numbers": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "palm_line_two_shot",
        "title": "Camp | Numbers Before Immunity",
        "actor_roles": ["agent-echo", "agent-flint"],
        "target_roles": ["agent-alpha"],
        "response_kind": "conversation",
        "intent": "Before the challenge, a pair compares vote math and asks whether the current immunity favorite is already too protected socially.",
        "subtitle_hint": "Numbers are tested before the puzzle.",
        "duration_ms": 12000,
        "animation": "over_shoulder",
    },
    "camp_pre_challenge_swing": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "walk_and_talk",
        "title": "Camp | Swing Position",
        "actor_roles": ["agent-cipher", "agent-delta"],
        "target_roles": ["agent-bravo"],
        "response_kind": "conversation",
        "intent": "Before the challenge, a swing-position model explains what they need to hear before committing to either voting bloc.",
        "subtitle_hint": "The middle is not settled.",
        "duration_ms": 12000,
        "animation": "camp_strategy",
    },
    "camp_pre_challenge_wildcard": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "reaction_closeup",
        "title": "Camp | Wildcard Read",
        "actor_roles": ["agent-flint", "agent-alpha"],
        "target_roles": ["agent-echo"],
        "response_kind": "conversation",
        "intent": "Before the challenge, an unpredictable model describes what a surprise immunity result would do to the vote plan.",
        "subtitle_hint": "A second path opens.",
        "duration_ms": 12000,
        "animation": "rack_focus",
    },
    "camp_conversation_majority": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "two_shot",
        "title": "Camp | The Quiet Count",
        "actor_roles": ["agent-bravo", "agent-echo"],
        "target_roles": ["agent-delta"],
        "response_kind": "conversation",
        "intent": "Two models discuss the most likely vote after immunity and test whether they have enough numbers.",
        "subtitle_hint": "The first vote count forms.",
        "duration_ms": 13000,
        "animation": "over_shoulder",
    },
    "camp_conversation_counter": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "reaction_closeup",
        "title": "Camp | Countermove",
        "actor_roles": ["agent-delta", "agent-cipher"],
        "target_roles": ["agent-bravo"],
        "response_kind": "conversation",
        "intent": "A vulnerable model floats a counterplan and tries to expose who is driving the vote.",
        "subtitle_hint": "A countervote tries to form.",
        "duration_ms": 13000,
        "animation": "rack_focus",
    },
    "confessional_driver": {
        "kind": "confessional",
        "scene": "confessional",
        "shot": "direct_to_camera",
        "title_suffix": "Confessional",
        "actor_roles": ["agent-bravo"],
        "target_roles": ["agent-delta"],
        "response_kind": "confessional",
        "intent": "The model with the strongest vote position explains their private motive and risk calculation.",
        "subtitle_hint": "Driving the vote",
        "duration_ms": 12000,
        "animation": "confessional_cut",
    },
    "confessional_blindside": {
        "kind": "confessional",
        "scene": "confessional",
        "shot": "direct_to_camera",
        "title_suffix": "Confessional",
        "actor_roles": ["agent-delta"],
        "target_roles": ["agent-bravo"],
        "response_kind": "confessional",
        "intent": "The model in danger explains what they think is happening and whether they can still move the vote.",
        "subtitle_hint": "In danger",
        "duration_ms": 12000,
        "animation": "confessional_cut",
    },
    "camp_strategy": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "strategy_wide",
        "title": "Camp | Post-Challenge Strategy",
        "actor_roles": ["agent-bravo", "agent-delta"],
        "target_roles": ["agent-delta"],
        "response_kind": "conversation",
        "intent": "After the challenge, the tribe reassesses the vote around the immunity winner and the vulnerable models.",
        "subtitle_hint": "The target map changes after immunity.",
        "duration_ms": 13000,
        "animation": "camp_strategy",
    },
    "camp_strategy_immunity_holder": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "shoreline_closeup",
        "title": "Camp | Immunity Leverage",
        "actor_roles": ["agent-alpha", "agent-echo"],
        "target_roles": ["agent-delta"],
        "response_kind": "conversation",
        "intent": "After the challenge, the immune model explains how safety changes their influence without making the vote decision for everyone else.",
        "subtitle_hint": "Safety becomes leverage.",
        "duration_ms": 12000,
        "animation": "camp_strategy",
    },
    "camp_strategy_swing_check": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "two_shot",
        "title": "Camp | Swing Check",
        "actor_roles": ["agent-echo", "agent-cipher"],
        "target_roles": ["agent-bravo", "agent-delta"],
        "response_kind": "conversation",
        "intent": "After the challenge, a model asks whether the swing votes are still real or whether the result locked the tribe into one path.",
        "subtitle_hint": "The middle gets tested again.",
        "duration_ms": 12000,
        "animation": "over_shoulder",
    },
    "camp_strategy_wildcard": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "reaction_closeup",
        "title": "Camp | Loose Thread",
        "actor_roles": ["agent-flint", "agent-bravo"],
        "target_roles": ["agent-delta"],
        "response_kind": "conversation",
        "intent": "After the challenge, a wildcard model explains what still feels unresolved and which promise might break before Tribal Conference.",
        "subtitle_hint": "One loose thread remains.",
        "duration_ms": 12000,
        "animation": "rack_focus",
    },
    "camp_strategy_counter_read": {
        "kind": "conversation",
        "scene": "camp",
        "shot": "walk_and_talk",
        "title": "Camp | Counter Read",
        "actor_roles": ["agent-cipher", "agent-delta"],
        "target_roles": ["agent-bravo"],
        "response_kind": "conversation",
        "intent": "After the challenge, the countervote side explains whether it has enough trust and timing to move against the apparent plan.",
        "subtitle_hint": "The counterplan gets one last read.",
        "duration_ms": 12000,
        "animation": "camp_strategy",
    },
    "tribal_open": {
        "kind": "establishing",
        "scene": "tribal",
        "shot": "conference_wide",
        "title": "Tribal Conference",
        "actor_roles": ["host"],
        "target_roles": ["agent-alpha", "agent-bravo", "agent-cipher", "agent-delta", "agent-echo", "agent-flint"],
        "response_kind": "host",
        "intent": "Open Tribal Conference by summarizing the challenge result, immunity, and the fact that the vote must now land on a vulnerable model.",
        "subtitle_hint": "The vote has not been cast yet.",
        "duration_ms": 9000,
        "animation": "slow_push",
    },
    "tribal_question_pressure": {
        "kind": "host_question",
        "scene": "tribal",
        "shot": "host_medium",
        "actor_roles": ["host"],
        "target_roles": ["agent-delta"],
        "response_kind": "host",
        "intent": "Ask a pointed question to the model under pressure about loyalty, exposure, and whether the vote is already decided.",
        "subtitle_hint": "Pressure question",
        "duration_ms": 9000,
        "animation": "host_cut",
    },
    "tribal_answer_pressure": {
        "kind": "tribal_answer",
        "scene": "tribal",
        "shot": "contestant_closeup",
        "title_suffix": "Answers",
        "actor_roles": ["agent-delta"],
        "target_roles": ["agent-bravo"],
        "response_kind": "tribal_answer",
        "intent": "Answer the host by describing the visible pressure without revealing hidden vote information.",
        "subtitle_hint": "Under pressure",
        "duration_ms": 11000,
        "animation": "answer_push",
    },
    "tribal_question_trust": {
        "kind": "host_question",
        "scene": "tribal",
        "shot": "host_medium",
        "actor_roles": ["host"],
        "target_roles": ["agent-cipher"],
        "response_kind": "host",
        "intent": "Ask a swing-position model whether being needed is power or just another reason to become a target.",
        "subtitle_hint": "Trust question",
        "duration_ms": 9000,
        "animation": "host_cut",
    },
    "tribal_answer_trust": {
        "kind": "tribal_answer",
        "scene": "tribal",
        "shot": "contestant_closeup",
        "title_suffix": "Answers",
        "actor_roles": ["agent-cipher"],
        "target_roles": ["agent-delta", "agent-bravo"],
        "response_kind": "tribal_answer",
        "intent": "Answer the host by explaining the danger of being viewed as the swing vote.",
        "subtitle_hint": "Swing position",
        "duration_ms": 11000,
        "animation": "answer_push",
    },
    "tribal_vote_call": {
        "kind": "vote_call",
        "scene": "tribal",
        "shot": "host_medium",
        "title": "Time To Vote",
        "actor_roles": ["host"],
        "target_roles": ["agent-alpha", "agent-bravo", "agent-cipher", "agent-delta", "agent-echo", "agent-flint"],
        "response_kind": "host",
        "intent": "Tell the tribe that discussion is over and it is time to vote, without naming any vote targets or revealing private plans.",
        "subtitle_hint": "Voting begins.",
        "duration_ms": 7000,
        "animation": "host_cut",
    },
}


class StepInterrupted(RuntimeError):
    """A step stopped because a model's provider stayed unavailable. The step's
    writes were rolled back; the season can resume from the same step later."""

    def __init__(self, step: str, model_id: str, reason: str):
        super().__init__(f"step {step} interrupted: provider for {model_id} unavailable ({reason})")
        self.step = step
        self.model_id = model_id
        self.reason = reason


@dataclass(frozen=True)
class VoteDecision:
    # None: a spoiled vote (no legal target after every retry); it counts for no one
    target_id: str | None
    explanation: str
    provider: str
    model_id: str | None = None
    context_digest: dict[str, Any] | None = None
    strategic_summary: str | None = None
    move_type: str | None = None
    intended_effect: str | None = None
    confidence: float | None = None
    win_condition: str | None = None
    threat_assessment: str | None = None
    leverage_plan: str | None = None
    risk_control: str | None = None
    jury_positioning: str | None = None
    strategic_score: float | None = None
    prompt_profile: str | None = None
    play_idol: bool = False
    predicted_eliminated: str | None = None
    predicted_votes: dict[str, str] | None = None
    prediction_confidence: float | None = None
    expected_of_me: dict[str, str] | None = None
    show_ballot: bool = False
    use_extra_vote: bool = False


@dataclass(frozen=True)
class JuryDecision:
    # None: the juror abstained (no legal vote after every retry)
    finalist_id: str | None
    rationale: str
    provider: str
    model_id: str | None = None
    context_digest: dict[str, Any] | None = None
    strategic_summary: str | None = None
    move_type: str | None = None
    intended_effect: str | None = None
    confidence: float | None = None
    win_condition: str | None = None
    threat_assessment: str | None = None
    leverage_plan: str | None = None
    risk_control: str | None = None
    jury_positioning: str | None = None
    strategic_score: float | None = None
    prompt_profile: str | None = None


@dataclass(frozen=True)
class ChallengeAttemptDecision:
    agent_id: str
    tribe_id: str | None
    provider: str
    model_id: str | None
    answer: Any
    explanation: str
    is_correct: bool
    response_ms: int
    attempt_order: int
    error: str | None = None
    context_digest: dict[str, Any] | None = None
    rung_index: int = 0
    # the player says it answered this rung wrong on purpose (kept out of accuracy stats only)
    thrown: bool = False
    sudden_death: bool = False
    # still answering when another player's perfect score ended the challenge
    # (rules v13-v15 only; from v16 every player is waited for)
    did_not_finish: bool = False



def get_state(include_hidden_votes: bool = False) -> dict[str, Any]:
    ensure_database()
    conn = get_db_connection()
    try:
        game = row_to_dict(conn.execute("SELECT * FROM GameState WHERE season_id = 1").fetchone())
        agents = [
            row_to_dict(row)
            for row in conn.execute("SELECT * FROM Agents ORDER BY agent_id").fetchall()
        ]
        messages = [
            row_to_dict(row)
            for row in conn.execute(
                "SELECT * FROM Messages ORDER BY id DESC LIMIT 100"
            ).fetchall()
        ]
        votes = []
        for row in conn.execute("SELECT * FROM Votes ORDER BY id").fetchall():
            vote = row_to_dict(row)
            if not include_hidden_votes and not vote["revealed"]:
                vote["target_id"] = None
            votes.append(vote)
        turn_count = conn.execute("SELECT COUNT(*) AS count FROM Turns").fetchone()["count"]
        event_count = conn.execute("SELECT COUNT(*) AS count FROM StoryEvents").fetchone()["count"]
        return {
            "game": game,
            "agents": agents,
            "messages": messages,
            "votes": votes,
            "turn_count": turn_count,
            "story_event_count": event_count,
            "llm": get_llm_settings().__dict__,
            "next_round_preload": _next_round_preload_summary(conn, game),
            "viewer_state": viewer_state_summary(conn, game),
            "social": _social_summary(conn),
        }
    finally:
        conn.close()


def _next_round_preload_summary(conn, game: dict[str, Any] | None) -> dict[str, Any] | None:
    if game is None:
        return None
    row = row_to_dict(
        conn.execute(
            """
            SELECT *
            FROM NextRoundPreloads
            WHERE season_id = ? AND source_round = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (game["season_id"], game["current_round"]),
        ).fetchone()
    )
    if row is None:
        return None
    return {
        "id": row["id"],
        "source_round": row["source_round"],
        "target_round": row["target_round"],
        "phase": row["phase"],
        "status": row["status"],
        "provider": row["provider"],
        "event_count": row["event_count"],
        "context_digest": row["context_digest"],
        "error_message": row["error_message"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
    }


def _social_summary(conn) -> dict[str, Any]:
    alliances = [
        {
            "alliance_id": alliance["alliance_id"],
            "name": alliance["name"],
            "round_created": alliance["round_created"],
            "status": alliance["status"],
            "strength": alliance["strength"],
            "summary": alliance["summary"],
            "member_ids": [
                row["agent_id"]
                for row in conn.execute(
                    """
                    SELECT agent_id
                    FROM AllianceMemberships
                    WHERE alliance_id = ? AND status = 'active'
                    ORDER BY agent_id
                    """,
                    (alliance["alliance_id"],),
                ).fetchall()
            ],
        }
        for alliance in [
            row_to_dict(row)
            for row in conn.execute(
                "SELECT * FROM Alliances ORDER BY round_created, alliance_id"
            ).fetchall()
        ]
    ]
    discussions = [
        {
            "id": row["id"],
            "round": row["round"],
            "stage": row["stage"],
            "proposer_id": row["proposer_id"],
            "target_size": row["target_size"],
            "status": row["status"],
            "privacy": row["privacy"],
            "alliance_id": row["alliance_id"],
            "summary": row["summary"],
        }
        for row in [
            row_to_dict(row)
            for row in conn.execute(
                """
                SELECT *
                FROM GroupDiscussions
                ORDER BY round DESC, id DESC
                LIMIT 20
                """
            ).fetchall()
        ]
    ]
    return {"alliances": alliances, "group_discussions": discussions}


def list_story_events(
    round_number: int | None = None,
    from_sequence: int = 0,
    phase: str | None = None,
) -> list[dict[str, Any]]:
    ensure_database()
    conn = get_db_connection()
    try:
        clauses = ["sequence >= ?"]
        params: list[Any] = [from_sequence]
        if round_number is not None:
            clauses.append("round = ?")
            params.append(round_number)
        if phase:
            clauses.append("phase = ?")
            params.append(phase)
        rows = conn.execute(
            f"""
            SELECT * FROM StoryEvents
            WHERE {" AND ".join(clauses)}
            ORDER BY round, sequence
            """,
            params,
        ).fetchall()
        return [row_to_dict(row) for row in rows]
    finally:
        conn.close()


def get_episode(
    round_number: int | None = None,
    phase: str | None = None,
    include_audio: bool = False,
) -> dict[str, Any]:
    state = get_state()
    current_round = round_number or state["game"]["current_round"]
    events = list_story_events(current_round, 0, phase)
    if include_audio:
        from .voice_service import attach_voice_timelines

        events = attach_voice_timelines(events)
    return {
        "round": current_round,
        "phase": phase or state["game"]["phase"],
        "title": _episode_title(state["game"], current_round),
        "runtime_ms": sum(event["duration_ms"] for event in events),
        "events": events,
        "agents": state["agents"],
        "game": state["game"],
    }


def advance_turn() -> dict[str, Any]:
    ensure_database()
    conn = get_db_connection()
    state: dict[str, Any] | None = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        _assert_live_roster_compatible(conn)
        state = row_to_dict(conn.execute("SELECT * FROM GameState WHERE season_id = 1").fetchone())
        if state is None:
            raise RuntimeError("GameState is not seeded")
        if state["phase_step"] == "complete":
            conn.rollback()
            return {"turn": None, "story_events": [], "state": get_state()}

        step = state["phase_step"]
        phase_steps = _phase_steps(conn, state)
        if step not in phase_steps:
            raise RuntimeError(f"Unknown phase step: {step}")

        actor_id = _actor_for_step(conn, step)
        next_turn_index = state["turn_index"] + 1
        turn_id = _insert_turn(conn, state, step, actor_id, next_turn_index)
        story_events, state_delta, output_summary = _apply_step(conn, state, step, turn_id, next_turn_index)

        next_step = _next_step(conn, state, step)
        conn.execute(
            """
            UPDATE GameState
            SET turn_index = ?, phase_step = ?, updated_at = CURRENT_TIMESTAMP
            WHERE season_id = 1
            """,
            (next_turn_index, next_step),
        )
        conn.execute(
            """
            UPDATE Turns
            SET output_summary = ?, state_delta = ?
            WHERE id = ?
            """,
            (output_summary, json_dumps(state_delta), turn_id),
        )
        turn = row_to_dict(conn.execute("SELECT * FROM Turns WHERE id = ?", (turn_id,)).fetchone())
        conn.commit()
        return {"turn": turn, "story_events": story_events, "state": get_state()}
    except SeasonInterrupted as outage:
        # nothing from the interrupted step is kept, so no player is charged for it
        conn.rollback()
        raise StepInterrupted(str(state["phase_step"]) if state else "?", outage.model_id, outage.reason) from None
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _assert_live_roster_compatible(conn) -> None:
    settings = get_llm_settings()
    active_models = [
        row["model_id"]
        for row in conn.execute(
            "SELECT model_id FROM Agents WHERE status = 'active' ORDER BY agent_id"
        ).fetchall()
    ]
    if settings.provider == PROVIDER_OLLAMA:
        invalid = [model_id for model_id in active_models if model_id not in settings.ollama_available_models]
        if invalid:
            raise RuntimeError(
                "Ollama provider is selected, but the active roster contains non-local model ids: "
                f"{', '.join(invalid)}. Reset with roster_preset='local_ollama' before building a round."
            )


def auto_run(max_turns: int = 25) -> dict[str, Any]:
    if max_turns < 1:
        raise ValueError("max_turns must be at least 1")
    if max_turns > 100:
        raise ValueError("max_turns is capped at 100")

    turns = []
    story_events = []
    for _ in range(max_turns):
        state = get_state()
        if state["game"]["phase_step"] == "complete":
            break
        result = advance_turn()
        if result["turn"] is None:
            break
        turns.append(result["turn"])
        story_events.extend(result["story_events"])
    return {"turns": turns, "story_events": story_events, "state": get_state()}


def auto_run_to_end(
    *,
    max_rounds: int,
    max_turns: int,
    max_live_calls: int,
    max_estimated_cost_cents: float,
    resumed_from: dict[str, Any] | None = None,
    should_pause: Any = None,
    on_turn: Any = None,
) -> dict[str, Any]:
    """Run turns until the season ends or a cap is reached.

    resumed_from: the caps record of the run this one continues (its rounds,
    turns, calls and estimated cost count against the same caps).
    should_pause(game) -> dict | None, checked before every turn: a dict ends
    this run between steps (returned as "paused"); nothing is lost.
    on_turn(caps) is called after every committed turn with the running totals.
    """
    if max_rounds < 1:
        raise ValueError("max_rounds must be at least 1")
    if max_turns < 1:
        raise ValueError("max_turns must be at least 1")
    if max_live_calls < 0:
        raise ValueError("max_live_calls must be zero or greater")
    if max_estimated_cost_cents < 0:
        raise ValueError("max_estimated_cost_cents must be zero or greater")

    turns: list[dict[str, Any]] = []
    story_events: list[dict[str, Any]] = []
    before = resumed_from or {}
    rounds_started = int(before.get("rounds_started") or 0)
    turns_before = int(before.get("turns_run") or 0)
    estimated_live_calls = int(before.get("estimated_live_calls") or 0)
    estimated_cost_cents = float(before.get("estimated_cost_cents") or 0.0)
    cap_reached: str | None = None
    interrupted: dict[str, Any] | None = None
    paused: dict[str, Any] | None = None
    pricing_table = get_pricing_table() if should_use_live_llm() else None

    def caps_now() -> dict[str, Any]:
        return {
            "max_rounds": max_rounds,
            "max_turns": max_turns,
            "max_live_calls": max_live_calls,
            "max_estimated_cost_cents": max_estimated_cost_cents,
            "rounds_started": rounds_started,
            "turns_run": turns_before + len(turns),
            "estimated_live_calls": estimated_live_calls,
            "estimated_cost_cents": round(estimated_cost_cents, 2),
            "cap_reached": cap_reached,
        }

    while turns_before + len(turns) < max_turns:
        state = get_state()
        game = state["game"]
        if game["winner"]:
            break
        if should_pause is not None:
            paused = should_pause(game)
            if paused:
                break

        if game["phase_step"] == "complete":
            if rounds_started >= max_rounds:
                cap_reached = "max_rounds"
                break
            next_round = start_next_round()
            if not next_round.get("round_started"):
                break
            rounds_started += 1
            continue

        if should_use_live_llm():
            conn = get_db_connection()
            try:
                projected_calls = _estimated_live_calls_for_step(conn, game, game["phase_step"])
                projected_cost_cents = 0.0
                if pricing_table is not None:
                    projected_cost_cents = _estimated_step_cost_cents(
                        conn, game, game["phase_step"], pricing_table
                    )
            finally:
                conn.close()
            if estimated_live_calls + projected_calls > max_live_calls:
                cap_reached = "max_live_calls"
                break
            if pricing_table is not None:
                if estimated_cost_cents + projected_cost_cents > max_estimated_cost_cents:
                    cap_reached = "max_estimated_cost_cents"
                    break
                estimated_cost_cents += projected_cost_cents
            estimated_live_calls += projected_calls

        try:
            result = advance_turn()
        except StepInterrupted as outage:
            interrupted = {"step": outage.step, "model_id": outage.model_id, "reason": outage.reason}
            break
        if result["turn"] is None:
            break
        turns.append(result["turn"])
        story_events.extend(result["story_events"])
        if on_turn is not None:
            on_turn(caps_now())

    return {
        "turns": turns,
        "story_events": story_events,
        "state": get_state(),
        "summary": get_game_summary(),
        # set when a provider stayed down: the season stopped, nobody was charged for it
        "interrupted": interrupted,
        # set when should_pause ended the run between steps
        "paused": paused,
        "caps": caps_now(),
    }


def get_game_summary() -> dict[str, Any]:
    ensure_database()
    conn = get_db_connection()
    try:
        game = row_to_dict(conn.execute("SELECT * FROM GameState WHERE season_id = 1").fetchone())
        agents = [
            row_to_dict(row)
            for row in conn.execute("SELECT * FROM Agents ORDER BY agent_id").fetchall()
        ]
        active_agents = [agent for agent in agents if agent["status"] == "active"]
        jury = [agent for agent in agents if tribes.is_juror(conn, agent)]
        challenge_results = [
            row_to_dict(row)
            for row in conn.execute("SELECT * FROM ChallengeResults ORDER BY round").fetchall()
        ]
        jury_votes = [
            row_to_dict(row)
            for row in conn.execute("SELECT * FROM JuryVotes ORDER BY id").fetchall()
        ]
        vote_rows = [
            row_to_dict(row)
            for row in conn.execute("SELECT * FROM Votes ORDER BY round, id").fetchall()
        ]
        challenge_wins = Counter(
            result["winning_agent_id"]
            for result in challenge_results
            if result.get("winning_agent_id")
        )
        votes_received = Counter(row["target_id"] for row in vote_rows)
        round_history = _round_history(conn, challenge_results, vote_rows)
        winner = next((agent for agent in agents if agent["agent_id"] == game.get("winner")), None) if game else None
        return {
            "game": game,
            "winner": winner,
            "active_agents": active_agents,
            "eliminated_jury": sorted(
                jury,
                key=lambda agent: (agent.get("elimination_round") or 999, agent["agent_id"]),
            ),
            "round_history": round_history,
            "challenge_wins": dict(challenge_wins),
            "immunity_wins": dict(challenge_wins),
            "votes_received": dict(votes_received),
            "votes": vote_rows,
            "jury_votes": jury_votes,
            "social": _social_summary(conn),
            "finale_status": {
                "is_finale": bool(game and game["phase"] == "finale"),
                "finalists": active_agents if len(active_agents) <= 3 else [],
                "jury_count": len(jury),
                "remaining_eliminations_to_finale": max(0, len(active_agents) - 3),
                "winner_declared": bool(game and game.get("winner")),
            },
        }
    finally:
        conn.close()


def start_next_round() -> dict[str, Any]:
    ensure_database()
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        state = row_to_dict(conn.execute("SELECT * FROM GameState WHERE season_id = 1").fetchone())
        if state is None:
            raise RuntimeError("GameState is not seeded")
        if state["phase_step"] != "complete":
            raise RuntimeError("Current round must be complete before starting the next round")

        active_agents = _active_agent_rows(conn)
        if state["winner"]:
            conn.commit()
            return {"round_started": False, "state": get_state()}
        if len(active_agents) <= 1:
            winner_id = active_agents[0]["agent_id"] if active_agents else None
            conn.execute(
                """
                UPDATE GameState
                SET phase = 'completed', phase_step = 'complete', winner = ?, updated_at = CURRENT_TIMESTAMP
                WHERE season_id = 1
                """,
                (winner_id,),
            )
            conn.commit()
            return {"round_started": False, "state": get_state()}

        if len(active_agents) <= 3:
            next_round = state["current_round"] + 1
            conn.execute("UPDATE Agents SET has_immunity = 0 WHERE status = 'active'")
            conn.execute(
                """
                UPDATE GameState
                SET current_round = ?,
                    phase = 'finale',
                    phase_step = 'finale_intro',
                    turn_index = 0,
                    updated_at = CURRENT_TIMESTAMP
                WHERE season_id = 1
                """,
                (next_round,),
            )
            conn.execute(
                """
                UPDATE ViewerState
                SET round = ?,
                    phase = 'finale',
                    replay_index = 0,
                    is_playing = 0,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE season_id = 1
                """,
                (next_round,),
            )
            conn.commit()
            return {"round_started": True, "round": next_round, "phase": "finale", "state": get_state()}

        next_round = state["current_round"] + 1
        conn.execute("UPDATE Agents SET has_immunity = 0 WHERE status = 'active'")
        _expire_idols_if_due(conn)
        conn.execute(
            """
            UPDATE GameState
                SET current_round = ?,
                    phase = 'round',
                    phase_step = ?,
                    turn_index = 0,
                updated_at = CURRENT_TIMESTAMP
            WHERE season_id = 1
            """,
            (next_round, round_start_step()),
        )
        conn.execute(
            """
            UPDATE ViewerState
            SET round = ?,
                phase = 'round',
                replay_index = 0,
                is_playing = 0,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE season_id = 1
            """,
            (next_round,),
        )
        conn.commit()
        return {"round_started": True, "round": next_round, "state": get_state()}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _actor_for_step(conn, step: str) -> str | None:
    if step in {
        "challenge_intro",
        "challenge_result",
        "challenge_solver_spotlight",
        "memory_update",
        "finale_intro",
        "jury_questions",
        "finale_fact_check",
        "winner_declared",
    }:
        return "host"
    if step == "challenge_attempts":
        return None
    if step.startswith("group_pre_challenge_") or step.startswith("group_post_challenge_"):
        return _social_group_proposer_id(conn, _current_round(conn), step)
    if step.startswith("finale_pitch_"):
        return step.removeprefix("finale_pitch_")
    if step.startswith("jury_vote_"):
        return step.removeprefix("jury_vote_")
    if step.startswith("vote_booth_"):
        return step.removeprefix("vote_booth_")
    if step.startswith("vote_reveal_"):
        return "host"
    intent = GENERATED_BEAT_INTENTS.get(step)
    if intent:
        actor_ids = _resolve_intent_roles(conn, intent.get("actor_roles", []))
        return actor_ids[0] if actor_ids else None
    if step == "elimination":
        return "host"
    if step == "exit_confessional":
        return _current_eliminated_agent_id(conn)
    return None


def _insert_turn(
    conn,
    state: dict[str, Any],
    step: str,
    actor_id: str | None,
    next_turn_index: int,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO Turns (
            season_id, round, turn_index, phase, phase_step, actor_id, input_summary
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            state["season_id"],
            state["current_round"],
            next_turn_index,
            state["phase"],
            step,
            actor_id,
            f"Advance {state['phase']} step {step}",
        ),
    )
    return int(cursor.lastrowid)


def _apply_step(
    conn,
    state: dict[str, Any],
    step: str,
    turn_id: int,
    turn_index: int,
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    round_number = state["current_round"]
    # tribes: drawn when the season starts, recorded for every round
    drawn = tribes.ensure_round(conn, round_number, _season_seed())
    draw_events = [_tribe_draw_event(conn, round_number, turn_id, drawn)] if drawn else []
    events, delta, summary = _apply_step_inner(conn, state, step, turn_id, turn_index)
    return [*draw_events, *events], delta, summary


def _tribe_names(conn, agent_ids: list[str]) -> str:
    return ", ".join(_agent_name(conn, agent_id) for agent_id in agent_ids)


def _tribe_draw_event(conn, round_number: int, turn_id: int, split: dict[str, list[str]]) -> dict[str, Any]:
    line = "The players are drawn into two tribes. " + " ".join(
        f"{tribe}: {_tribe_names(conn, ids)}." for tribe, ids in split.items()
    )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="tribe_draw",
        scene="camp",
        shot="wide_camp",
        actor_ids=["host"],
        target_ids=[agent_id for ids in split.values() for agent_id in ids],
        visibility="audience",
        title="Two Tribes",
        dialogue=line,
        subtitle="Ember and Tide",
        duration_ms=8000,
        animation="establishing",
        payload={"tribes": split, "host_narration": line},
    )


def _tribe_shuffle_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    """After a tribe's council: tell the other tribe who left, then merge or
    swap the tribes when one is due."""
    events: list[dict[str, Any]] = []

    def public(kind: str, title: str, line: str, payload: dict[str, Any]) -> dict[str, Any]:
        return _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="camp",
            kind=kind,
            scene="camp",
            shot="wide_camp",
            actor_ids=["host"],
            target_ids=[],
            visibility="audience",
            title=title,
            dialogue=line,
            subtitle=None,
            duration_ms=7000,
            animation="establishing",
            payload={**payload, "host_narration": line},
        )

    loser = tribes.losing_tribe(conn, round_number)
    out = conn.execute("SELECT agent_id FROM Agents WHERE elimination_round = ?", (round_number,)).fetchone()
    if loser and out:
        # the other tribe learns who left, and nothing else about that council
        line = f"{loser} went to tribal council. {_agent_name(conn, out['agent_id'])} was voted out."
        events.append(public("tribe_news", f"{loser} Loses a Member", line, {"tribe": loser, "eliminated_id": out["agent_id"]}))
    if tribes.merge_due(conn):
        merged = tribes.merge(conn, round_number)
        line = (
            f"The tribes merge. {_tribe_names(conn, merged)} are one tribe now: from here everyone competes alone "
            "for individual immunity, and everyone voted out joins the jury."
        )
        events.append(public("merge", "The Merge", line, {"players": merged}))
        return events
    reason = tribes.swap_reason(conn, round_number, _season_seed())
    if reason:
        split = tribes.swap(conn, round_number, _season_seed(), reason)
        line = "Drop your buffs: the tribes are redrawn. " + " ".join(
            f"{tribe}: {_tribe_names(conn, ids)}." for tribe, ids in split.items()
        )
        events.append(public("tribe_swap", "Tribe Swap", line, {"tribes": split, "reason": reason}))
    return events


def _council_rows(conn, round_number: int) -> list[dict[str, Any]]:
    """The active players at tonight's council: the losing tribe before the
    merge, everyone after (backend/tribes.py)."""
    ids = set(tribes.council_ids(conn, round_number))
    return [agent for agent in _active_agent_rows(conn) if agent["agent_id"] in ids]


def _camp_rows(conn, agent_id: str) -> list[dict[str, Any]]:
    """The active players this one lives with, itself included."""
    ids = set(tribes.camp_ids(conn, agent_id))
    return [agent for agent in _active_agent_rows(conn) if agent["agent_id"] in ids]


# Events only the tribe at council may see before the merge; the other tribe
# learns who left from a separate tribe_news event.
COUNCIL_ONLY_KINDS = {
    "tribal_vote_call", "host_questioning", "tribal_council", "vote_reveal", "revote_call", "tie_discussion",
    "revote_tally", "deadlock_call", "deadlock_discussion", "deadlock_result", "rock_draw", "tiebreak",
    "elimination", "parting_words", "host_question", "tribal_answer",
}


def _apply_step_inner(
    conn,
    state: dict[str, Any],
    step: str,
    turn_id: int,
    turn_index: int,
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    round_number = state["current_round"]

    if step.startswith("group_pre_challenge_") or step.startswith("group_post_challenge_"):
        event = _group_discussion_event(conn, round_number, turn_id, step)
        if event:
            _maybe_insert_message(conn, round_number, turn_index, event)
            return [event], {"group_discussion": event["payload"].get("discussion_id")}, event["title"]
        return [], {"group_discussion": "cancelled"}, "Group discussion cancelled"

    if step in GENERATED_BEAT_INTENTS:
        event = _generated_beat_event(conn, round_number, turn_id, step)
        events = [event, *_social_events_for_existing_step(conn, round_number, turn_id, step)]
        for story_event in events:
            _maybe_insert_message(conn, round_number, turn_index, story_event)
        return events, {"phase_step": step, "story_events": len(events)}, event["title"]

    if step == "challenge_intro":
        event = _challenge_intro_event(conn, round_number, turn_id)
        return [event], {"phase_step": step}, event["title"]

    if step == "challenge_attempts":
        events = _challenge_attempt_events(conn, round_number, turn_id)
        return events, {"challenge_attempts": len(events)}, "Challenge attempts recorded"

    if step == "challenge_result":
        event = _challenge_result_event(conn, round_number, turn_id)
        return [event], {"challenge_result": event["payload"]}, event["title"]

    if step == "round_plan":
        written = _round_plans(conn, round_number)
        return [], {"round_plans": written}, f"{written} private plans"

    if step == "game_plan":
        written = _game_plans(conn, round_number)
        return [], {"game_plans": written}, f"{written} game plans"

    if step == "camp_followup":
        events = _followup_events(conn, round_number, turn_id)
        return events, {"followups": len(events)}, f"{len(events)} follow-up messages"

    if step == "camp_talks":
        events = _camp_talk_events(conn, round_number, turn_id)
        if events:
            talks = [event for event in events if event["kind"] == "conversation"]
            if tribes.round_is_tribal(conn, round_number):
                # each tribe sees only who met whom at its own camp
                for tribe in tribes.TRIBES:
                    camp = set(tribes.members(conn, tribe))
                    mine = [talk for talk in talks if set(talk["payload"].get("participant_ids") or []) <= camp]
                    if camp:
                        events.append(_camp_meetings_event(conn, round_number, turn_id, mine, visible_to=sorted(camp), tribe=tribe))
            else:
                events.append(_camp_meetings_event(conn, round_number, turn_id, talks))
        return events, {"camp_talks": len(events)}, f"{len(events)} private talks"

    if step == "tribal_council":
        event = _tribal_council_event(conn, round_number, turn_id)
        return [event], {"tribal_council": True}, event["title"]

    if step == "tribe_huddle":
        events = _tribe_huddle_events(conn, round_number, turn_id)
        return events, {"tribe_huddle": len(events)}, "Tribe huddles"

    if step == "challenge_talk":
        events = _challenge_talk_events(conn, round_number, turn_id)
        return events, {"challenge_talk": len(events)}, "Challenge talk"

    if step == "share_talk":
        events = _share_talk_events(conn, round_number, turn_id)
        return events, {"share_talk": len(events)}, f"{len(events)} private messages"

    if step == "tribe_shuffle":
        events = _tribe_shuffle_events(conn, round_number, turn_id)
        return events, {"tribe_shuffle": [event["kind"] for event in events]}, events[-1]["title"] if events else "Tribes stay"

    if step == "host_questioning":
        event = _host_questioning_event(conn, round_number, turn_id)
        return ([event] if event else []), {"host_questioning": bool(event)}, event["title"] if event else "No questions"

    if step == "parting_words":
        event = _parting_words_event(conn, round_number, turn_id)
        return ([event] if event else []), {"parting_words": bool(event)}, "Parting words" if event else "Nobody left"

    if step == "jury_deliberation":
        event = _jury_deliberation_event(conn, round_number, turn_id)
        return [event], {"jury_deliberation": True}, event["title"]

    if step == "auction":
        events = _auction_events(conn, round_number, turn_id)
        return events, {"auction": True}, "Auction"

    if step == "challenge_gift":
        events = _immunity_choice_events(conn, round_number, turn_id) + _challenge_gift_events(conn, round_number, turn_id)
        return events, {"challenge_gift": bool(events)}, "Challenge gift" if events else "No gift this round"

    if step == "challenge_solver_spotlight":
        event = _challenge_solver_spotlight_event(conn, round_number, turn_id)
        return [event], {"challenge_solver_spotlight": event["payload"]}, event["title"]

    if step == "memory_update":
        event = _memory_update_event(conn, round_number, turn_id)
        return [event], {"episode_complete": True, "memory_updated": True}, event["title"]

    if step == "finale_intro":
        event = _finale_intro_event(conn, round_number, turn_id)
        return [event], {"phase_step": step}, event["title"]

    if step.startswith("finale_pitch_"):
        finalist_id = step.removeprefix("finale_pitch_")
        event = _finale_pitch_event(conn, round_number, turn_id, finalist_id, step)
        _maybe_insert_message(conn, round_number, turn_index, event)
        return [event], {"finale_pitch": finalist_id}, event["title"]

    if step == "finale_crossfire":
        event = _finale_crossfire_event(conn, round_number, turn_id)
        return [event], {"finale_crossfire": True}, event["title"]

    if step == "finale_rebuttal":
        event = _finale_rebuttal_event(conn, round_number, turn_id)
        return [event], {"finale_rebuttal": True}, event["title"]

    if step == "finale_fact_check":
        event = _finale_fact_check_event(conn, round_number, turn_id)
        return [event], {"finale_fact_check": len((event.get("payload") or {}).get("corrections") or [])}, event["title"]

    if step == "jury_questions":
        event = _jury_questions_event(conn, round_number, turn_id)
        return [event], {"jury_questions": True}, event["title"]

    if step.startswith("jury_vote_"):
        juror_id = step.removeprefix("jury_vote_")
        decision = _resolve_jury_decision(conn, juror_id, step)
        if decision.finalist_id is not None:
            _insert_jury_vote(conn, round_number, juror_id, decision)
        event = _jury_vote_event(conn, round_number, turn_id, juror_id, decision)
        return [event], {"jury_vote_by": juror_id}, event["title"]

    if step == "winner_declared":
        event = _winner_declared_event(conn, round_number, turn_id)
        return [event], {"winner": event["payload"].get("winner_id")}, event["title"]

    if step.startswith("vote_booth_"):
        voter_id = step.removeprefix("vote_booth_")
        non_immune = sum(1 for agent in _council_rows(conn, round_number) if not agent["has_immunity"])
        if non_immune <= 1:
            # sole remaining non-immune player: no council needed, they are out
            return [], {"vote_skipped_walkover": voter_id}, "Walkover: no council"
        decision = _resolve_vote_decision(conn, voter_id, step)
        if decision.target_id is None:
            _record_spoiled_vote(conn, round_number, voter_id, "vote", decision.explanation)
        else:
            _insert_vote(conn, round_number, turn_index, voter_id, decision.target_id, decision)
            if decision.use_extra_vote and holds_advantage(conn, voter_id, "extra_vote"):
                _insert_extra_vote(conn, round_number, turn_index, voter_id, decision)
        event = _vote_booth_event(conn, round_number, turn_id, voter_id, decision)
        return [event], {"vote_cast_by": voter_id}, f"{_agent_name(conn, voter_id)} cast a vote"

    if step.startswith("vote_reveal_"):
        reveal_index = int(step.removeprefix("vote_reveal_"))
        cast = conn.execute(
            "SELECT COUNT(*) AS n FROM Votes WHERE round = ?", (round_number,)
        ).fetchone()["n"]
        if reveal_index > cast:
            return [], {"vote_reveal_skipped": reveal_index}, "No further votes to read"
        event = _vote_reveal_event(conn, round_number, turn_id, reveal_index)
        return [event], {"vote_revealed": reveal_index}, event["title"]

    if step == "fire_choice":
        event = _fire_choice_event(conn, round_number, turn_id)
        return [event], {"fire_choice": event["payload"].get("fire_ids")}, event["title"]

    if step == "fire_duel":
        event = _fire_duel_event(conn, round_number, turn_id)
        return [event], {"fire_duel": event["payload"].get("loser_id")}, event["title"]

    if step == "jury_runoff":
        event = _jury_runoff_event(conn, round_number, turn_id)
        return ([event] if event else []), {"jury_runoff": bool(event)}, event["title"] if event else "No jury tie"

    if step == "elimination" and fire.is_fire_round(conn, round_number):
        event = _fire_elimination_event(conn, round_number, turn_id)
        return [event], {"eliminated_id": (event["target_ids"] or [None])[0]}, event["title"]

    if step == "elimination":
        event = _elimination_event(conn, round_number, turn_id)
        return [event], {"eliminated_id": (event["target_ids"] or [None])[0]}, event["title"]

    if step == "exit_confessional":
        event = _exit_confessional_event(conn, round_number, turn_id)
        _maybe_insert_message(conn, round_number, turn_index, event)
        return [event], {"episode_complete": True}, event["title"]

    raise RuntimeError(f"No handler for phase step: {step}")


def _phase_steps(conn, state: dict[str, Any]) -> list[str]:
    if state["phase"] == "finale" or str(state["phase_step"]).startswith(("finale_", "jury_", "winner_")):
        return _finale_steps(conn)
    voters = _round_voter_ids(conn, state["current_round"])
    vote_booth_steps = [f"vote_booth_{voter_id}" for voter_id in voters]
    # an extra vote won at the auction is one more ballot to read
    reveals = len(voters) + extra_votes_for_round(conn, state["current_round"], voters)
    vote_reveal_steps = [f"vote_reveal_{index + 1}" for index in range(reveals)]
    # rules v38: at the final four the fire replaces the vote (backend/fire.py)
    fire_round = fire.is_fire_round(conn, state["current_round"])
    shuffle = ["tribe_shuffle"] if tribes.events(conn, "draw") else []
    if fire_round and os.environ.get("AGENT_SURVIVOR_FAST_BENCHMARK") == "1":
        return [
            "challenge_intro",
            "challenge_attempts",
            "challenge_result",
            "round_plan",
            "camp_talks",
            # the immunity holder takes one player to the final three; the other two make fire
            "fire_choice",
            "fire_duel",
            "elimination",
            "parting_words",
            *shuffle,
            "memory_update",
        ]
    if fire_round:
        closing = list(POST_VOTE_STEPS)
        if shuffle:
            closing.insert(closing.index("memory_update"), "tribe_shuffle")
        # no handing immunity over: the holder chooses who makes fire
        opening = [s for s in ROUND_OPENING_STEPS if s != "challenge_gift"]
        return [*opening, "fire_choice", "fire_duel", *closing]
    if os.environ.get("AGENT_SURVIVOR_FAST_BENCHMARK") == "1":
        return [
            "challenge_intro",
            # each player writes its game plan for the season (round 1) and
            # rewrites it once half the cast is gone
            *(["game_plan"] if _game_plan_round(conn, state["current_round"]) else []),
            # rules v42: before a tribe challenge both tribes meet, and each player says one public line
            *(["challenge_talk"] if _challenge_talk_round(conn, state["current_round"]) else []),
            # relay and battlefields open with each tribe's private huddle
            *(["tribe_huddle"] if _tribe_kind(conn, state["current_round"]) in HUDDLE_KINDS else []),
            # rules v42: before share or steal each player may send private messages
            *(["share_talk"] if _individual_kind(conn, state["current_round"]) == party_games.SHARE_OR_STEAL else []),
            "challenge_attempts",
            "challenge_result",
            "challenge_gift",
            # once a season, when three players are gone: a sealed-bid auction
            # (after immunity is settled, so an extra vote can be used tonight)
            *(["auction"] if auction_due(conn, state["current_round"], len(voters)) else []),
            # each player privately plans the round once immunity is known
            "round_plan",
            # every conversation in a round is one a player chose to have
            "camp_talks",
            "tribal_vote_call",
            # the host questions a few players in front of everyone
            *(["host_questioning"] if host_questions_enabled() else []),
            # everyone speaks once in front of everyone before the vote
            "tribal_council",
            # then one last private whisper, after hearing the speeches
            "camp_followup",
            *vote_booth_steps,
            *vote_reveal_steps,
            "elimination",
            # the player voted out speaks once, in public, before joining the jury
            "parting_words",
            # tribes: a swap or the merge, when one is due (backend/tribes.py)
            *(["tribe_shuffle"] if tribes.events(conn, "draw") else []),
            "memory_update",
        ]
    # the long step list (the demo and older tests): the same tribe steps, so a
    # season drawn into tribes also huddles, swaps and merges here
    opening = list(ROUND_OPENING_STEPS)
    if _challenge_talk_round(conn, state["current_round"]):
        opening.insert(opening.index("challenge_attempts"), "challenge_talk")
    if _tribe_kind(conn, state["current_round"]) in HUDDLE_KINDS:
        opening.insert(opening.index("challenge_attempts"), "tribe_huddle")
    if _individual_kind(conn, state["current_round"]) == party_games.SHARE_OR_STEAL:
        opening.insert(opening.index("challenge_attempts"), "share_talk")
    closing = list(POST_VOTE_STEPS)
    if tribes.events(conn, "draw"):
        closing.insert(closing.index("memory_update"), "tribe_shuffle")
    return [*opening, *PRE_VOTE_STEPS, *vote_booth_steps, *vote_reveal_steps, *closing]


def _finale_steps(conn) -> list[str]:
    finalists = [agent["agent_id"] for agent in _active_agent_rows(conn)]
    jurors = [juror["agent_id"] for juror in _jury_rows(conn)]
    return [
        "finale_intro",
        *[f"finale_pitch_{agent_id}" for agent_id in finalists],
        "finale_crossfire",
        "jury_questions",
        "finale_rebuttal",
        # rules v47: the host corrects finalists' claims the record contradicts
        "finale_fact_check",
        # jurors talk among themselves before voting; the finalists do not hear it
        "jury_deliberation",
        *[f"jury_vote_{agent_id}" for agent_id in jurors],
        # rules v38: on a tie, the jurors who voted for another finalist choose between the tied
        "jury_runoff",
        "winner_declared",
    ]


def _round_voter_ids(conn, round_number: int) -> list[str]:
    # the tribe at council votes (everyone after the merge), immune players included
    return tribes.council_ids(conn, round_number)


def _active_agent_rows(conn) -> list[dict[str, Any]]:
    return [
        row_to_dict(row)
        for row in conn.execute(
            "SELECT * FROM Agents WHERE status = 'active' ORDER BY agent_id"
        ).fetchall()
    ]


def _group_discussion_event(
    conn,
    round_number: int,
    turn_id: int,
    step: str,
    covered: set[str] | None = None,
    force_participants: list[str] | None = None,
    talk_asks: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    active = _active_agent_rows(conn)
    if len(active) < 2:
        return None
    if force_participants:
        # Coverage huddle: the given agents talk together (skip invite dance)
        participant_pool = [aid for aid in force_participants if aid in {a["agent_id"] for a in active}]
        if len(participant_pool) < 2:
            return None
        proposer_id = participant_pool[0]
        accepted_ids = participant_pool
        declined_ids: list[str] = []
        participant_rows = _forced_participant_rows(conn, step, participant_pool)
        target_size = len(participant_pool)
    else:
        proposer_id = _social_group_proposer_id(conn, round_number, step)
        proposer = _agent_row(conn, proposer_id)
        if proposer is None:
            return None
        target_size = min(len(active), 2 + _stable_index(f"{round_number}:{step}:size", min(4, len(active) - 1)))
        stage = "pre_challenge" if step.startswith("group_pre_challenge_") else "post_challenge"
        invitee_ids = _social_group_invitees(conn, proposer_id, target_size, round_number, step)
        accepted_ids = [proposer_id]
        declined_ids = []
        participant_rows = [
            {
                "agent_id": proposer_id,
                "role": "proposer",
                "response_status": "accepted",
                "join_intent": "join" if _stable_index(f"{step}:{proposer_id}:join", 3) == 0 else "none",
                "rationale": "I called the group together because this conversation can change my vote leverage.",
                "provider": "deterministic",
                "model_id": proposer.get("model_id"),
            }
        ]
        for invitee_id in invitee_ids:
            decision = _group_opt_in_decision(conn, invitee_id, proposer_id, round_number, step, stage)
            participant_rows.append(decision)
            if decision["response_status"] == "accepted":
                accepted_ids.append(invitee_id)
            else:
                declined_ids.append(invitee_id)
    stage = "pre_challenge" if step.startswith("group_pre_challenge_") else "post_challenge"
    discussion_id = _insert_discussion(
        conn, round_number, turn_id, stage, proposer_id, target_size, accepted_ids, declined_ids, participant_rows
    )
    if len(accepted_ids) < 2:
        _record_declined_trust(conn, proposer_id, declined_ids)
        return None

    speaker_lines, line_metadata = _group_speaker_lines(
        conn, round_number, step, accepted_ids, declined_ids, stage, talk_asks=talk_asks
    )
    return _finish_discussion(
        conn, round_number, turn_id, discussion_id, accepted_ids, declined_ids, speaker_lines, line_metadata
    )


def _forced_participant_rows(conn, step: str, participant_pool: list[str]) -> list[dict[str, Any]]:
    proposer_id = participant_pool[0]
    proposer = _agent_row(conn, proposer_id)
    rows = [
        {
            "agent_id": proposer_id,
            "role": "proposer",
            "response_status": "accepted",
            "join_intent": "join" if _stable_index(f"{step}:{proposer_id}:join", 3) == 0 else "none",
            "rationale": "We still have not compared notes this round; I am pulling this group together.",
            "provider": "deterministic",
            "model_id": proposer.get("model_id"),
        }
    ]
    for invitee_id in participant_pool[1:]:
        invitee = _agent_row(conn, invitee_id)
        rows.append(
            {
                "agent_id": invitee_id,
                "role": "invitee",
                "response_status": "accepted",
                "join_intent": "none",
                "rationale": "I am in; comparing notes beats staying blind this round.",
                "provider": "deterministic",
                "model_id": invitee.get("model_id"),
            }
        )
    return rows


def _insert_discussion(
    conn,
    round_number: int,
    turn_id: int,
    stage: str,
    proposer_id: str,
    target_size: int,
    accepted_ids: list[str],
    declined_ids: list[str],
    participant_rows: list[dict[str, Any]],
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO GroupDiscussions (
            round, turn_id, stage, proposer_id, target_size, status, topic, privacy
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'participants_only')
        """,
        (
            round_number,
            turn_id,
            stage,
            proposer_id,
            target_size,
            "accepted" if len(accepted_ids) >= 2 else "cancelled",
            _group_topic(conn, stage, accepted_ids, declined_ids),
        ),
    )
    discussion_id = int(cursor.lastrowid)
    for row in participant_rows:
        conn.execute(
            """
            INSERT INTO GroupDiscussionParticipants (
                discussion_id, agent_id, role, response_status, join_intent,
                rationale, provider, model_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                discussion_id,
                row["agent_id"],
                row["role"],
                row["response_status"],
                row["join_intent"],
                row["rationale"],
                row["provider"],
                row["model_id"],
            ),
        )
    return discussion_id


def _finish_discussion(
    conn,
    round_number: int,
    turn_id: int,
    discussion_id: int,
    accepted_ids: list[str],
    declined_ids: list[str],
    speaker_lines: list[dict[str, str]],
    line_metadata: list[dict[str, Any]],
) -> dict[str, Any]:
    transcript = [{"agent_id": line["agent_id"], "text": line["text"]} for line in speaker_lines]
    for index, line in enumerate(speaker_lines):
        conn.execute(
            """
            UPDATE GroupDiscussionParticipants
            SET line_order = ?, line_text = ?
            WHERE discussion_id = ? AND agent_id = ?
            """,
            (index, line["text"], discussion_id, line["agent_id"]),
        )
    alliance_id, alliance_status = _maybe_update_alliance(conn, round_number, discussion_id, accepted_ids, line_metadata)
    summary = _group_summary(conn, accepted_ids, alliance_status)
    conn.execute(
        """
        UPDATE GroupDiscussions
        SET status = 'completed',
            alliance_id = ?,
            transcript = ?,
            summary = ?
        WHERE id = ?
        """,
        (alliance_id, json_dumps(transcript), summary, discussion_id),
    )

    participant_names = _names(conn, accepted_ids)
    title = "Camp | Alliance Huddle" if alliance_id else "Camp | Group Strategy"
    dialogue = speaker_lines[0]["text"] if speaker_lines else ""
    llm_line_metadata = [meta for meta in line_metadata if meta.get("llm_provider") == live_llm_provider()]
    payload = {
        "conversation_type": "alliance" if alliance_id else "group_discussion",
        "discussion_id": discussion_id,
        "participant_ids": accepted_ids,
        "declined_ids": declined_ids,
        "privacy": "participants_only",
        "alliance_id": alliance_id,
        "alliance_status": alliance_status,
        "speaker_lines": speaker_lines,
        "speaker_line_metadata": line_metadata,
        "group_summary": summary,
        "host_narration": f"A private camp cluster forms around {participant_names}. The exact pitch belongs to the people who opted in.",
        "llm_provider": live_llm_provider() if llm_line_metadata else "deterministic",
        "llm_model_id": llm_line_metadata[0].get("model_id") if llm_line_metadata else None,
    }
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="camp",
        kind="conversation",
        scene="camp",
        shot="group_huddle",
        actor_ids=accepted_ids,
        target_ids=[agent_id for agent_id in declined_ids if agent_id not in accepted_ids],
        visibility="audience",
        title=title,
        dialogue=dialogue,
        subtitle="Participants share exact context; outsiders do not.",
        inner_thought=summary,
        trust_telemetry={agent_id: 58 for agent_id in accepted_ids} | {agent_id: 38 for agent_id in declined_ids},
        duration_ms=14000 + (len(accepted_ids) * 1200),
        animation="group_huddle",
        payload=payload,
    )


# ----------------------------------------------------- parallel model calls
# Steps where players' calls cannot see each other run those calls at once.
# Rule: every call gets exactly the inputs it would get one at a time. The
# database is read and written only on the main thread; workers only call the
# model. SURVIVOR_PARALLEL_CALLS=0 restores the one-at-a-time code paths.
LIVE_CALL_WORKERS = 16


def _parallel_enabled() -> bool:
    return os.environ.get("SURVIVOR_PARALLEL_CALLS", "1") != "0" and live_llm_provider() != "ollama"


def _run_parallel(jobs: list[Any]) -> list[tuple[Any, Exception | None]]:
    """Run model calls at once and return (result, error) in job order. A job
    must not touch the database. SeasonInterrupted is not caught, so a provider
    outage still stops the step."""

    def attempt(job: Any) -> tuple[Any, Exception | None]:
        try:
            return job(), None
        except Exception as exc:  # noqa: BLE001 - each caller decides what a failure means
            return None, exc

    if not jobs:
        return []
    with ThreadPoolExecutor(max_workers=min(LIVE_CALL_WORKERS, len(jobs))) as executor:
        return list(executor.map(attempt, jobs))


# ------------------------------------------------------- private planning
# Each player writes a private plan before the round, privately predicts the
# vote, and after the council rewrites a notebook it carries into the next round.
# Raised from 1,200 on 2026-11-26: with eleven player lines a typical notebook
# ran to 1,800 characters, and cutting the end lost the lessons and the plan
# for 7 of 12 players. The plan and lessons now come first, and each part has
# a stated length.
NOTEBOOK_MAX_CHARS = 2400
NOTEBOOK_MAX_TOKENS = 7000  # rules v40: the notebook carries a full profile of every remaining player
NOTEBOOK_PLAYER_LINE_CHARS = 140


def _plain_text(value: Any) -> str:
    """A model's answer as readable text. Some models answer a text field with
    an object or a list (Mistral Nemo's game plan was stored as
    "{'early_phase': {...") ; keep the words, not Python's repr."""
    if isinstance(value, dict):
        return "; ".join(
            f"{key}: {_plain_text(item)}" for key, item in value.items() if _plain_text(item)
        )
    if isinstance(value, (list, tuple)):
        return "; ".join(_plain_text(item) for item in value if _plain_text(item))
    if value is None:
        return ""
    return str(value).strip()
# the round plan gets the same effort as every other call since 2026-11-25
# (it was one level above the old "low" default)
ROUND_PLAN_EFFORT = "high"


ROUND_PLAN_TASK = (
    "The challenge is over and immunity is settled. Plan the rest of this round. Name the biggest threats to you and why, the "
    "players most likely to vote with you, how the others see you now (your_reputation), the image you want "
    "this round and what you will do to get it, "
    "what you will say in your private talk and to whom, and who you expect to go home tonight and how sure "
    "you are. Keep it short; you will see this plan again in every decision this round."
)
ROUND_PLAN_FIELDS = {
    "threats": "who threatens your game and why",
    "image_goal": "how you want the others to see you this round: e.g. a threat, harmless, the loyal one, the swing vote",
    "image_moves": "what you will do this round to get there: e.g. throw part of the challenge, say less at tribal council, call a big group talk",
    "allies": "who is likely to vote with you",
    "talk_plan": "who you will talk to and what you will say",
    "to_learn": "what you most need to find out this round, and how you could find it out",
    "expected_out": "the id of the player you expect to go home tonight",
    "confidence": "0.0-1.0",
}


def _round_plans(conn, round_number: int) -> int:
    if should_use_live_llm() and _parallel_enabled():
        return _round_plans_parallel(conn, round_number)
    written = 0
    for agent in _active_agent_rows(conn):
        if conn.execute(
            "SELECT 1 FROM PrivatePlans WHERE round = ? AND agent_id = ?", (round_number, agent["agent_id"])
        ).fetchone():
            continue
        provider = "deterministic"
        plan: dict[str, Any] = {
            "threats": "Whoever is gathering votes fastest.",
            "image_goal": "A steady player who keeps their word.",
            "image_moves": "Keep my promises and say little at tribal council.",
            "allies": "Anyone who shared information with me last round.",
            "talk_plan": "Find out where the votes are going before I commit.",
            "expected_out": None,
            "confidence": 0.3,
        }
        if should_use_live_llm():
            context = build_agent_episode_context(
                conn, actor_id=agent["agent_id"], round_number=round_number, current_step="round_plan"
            )
            try:
                written_plan = request_private_writing(
                    actor=agent,
                    task=ROUND_PLAN_TASK,
                    fields=ROUND_PLAN_FIELDS,
                    episode_context=context,
                    reasoning_effort=ROUND_PLAN_EFFORT,
                )
            except Exception as exc:
                print(f"live round plan failed for {agent['agent_id']}: {exc}")
                continue
            plan = _plan_from_reply(conn, written_plan)
            provider = live_llm_provider()
        conn.execute(
            "INSERT INTO PrivatePlans (round, agent_id, plan, provider) VALUES (?, ?, ?, ?)",
            (round_number, agent["agent_id"], json_dumps(plan), provider),
        )
        written += 1
    return written


def _plan_from_reply(conn, written_plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "threats": _plain_text(written_plan.get("threats"))[:400],
        "allies": _plain_text(written_plan.get("allies"))[:400],
        "talk_plan": _plain_text(written_plan.get("talk_plan"))[:400],
        # kept since 2026-11-25: dropping them threw the image goal away
        "image_goal": _plain_text(written_plan.get("image_goal"))[:300],
        "image_moves": _plain_text(written_plan.get("image_moves"))[:300],
        "to_learn": _plain_text(written_plan.get("to_learn"))[:300],
        "expected_out": _resolve_player(conn, written_plan.get("expected_out")),
        # a number from 0 to 1 or nothing: Muse Spark 1.3 once wrote 8600, 723 and 86000 (2026-11-30)
        "confidence": plan_confidence(written_plan.get("confidence")),
    }


def _round_plans_parallel(conn, round_number: int) -> int:
    """A plan is private to its author and is read by nobody else this step,
    so every player's plan call can run at once."""
    pending = [
        agent
        for agent in _active_agent_rows(conn)
        if not conn.execute(
            "SELECT 1 FROM PrivatePlans WHERE round = ? AND agent_id = ?", (round_number, agent["agent_id"])
        ).fetchone()
    ]
    contexts = {
        agent["agent_id"]: build_agent_episode_context(
            conn, actor_id=agent["agent_id"], round_number=round_number, current_step="round_plan"
        )
        for agent in pending
    }
    results = _run_parallel(
        [
            (lambda agent=agent: request_private_writing(
                actor=agent,
                task=ROUND_PLAN_TASK,
                fields=ROUND_PLAN_FIELDS,
                episode_context=contexts[agent["agent_id"]],
                reasoning_effort=ROUND_PLAN_EFFORT,
            ))
            for agent in pending
        ]
    )
    written = 0
    for agent, (written_plan, error) in zip(pending, results):
        if error is not None:
            print(f"live round plan failed for {agent['agent_id']}: {error}")
            continue
        conn.execute(
            "INSERT INTO PrivatePlans (round, agent_id, plan, provider) VALUES (?, ?, ?, ?)",
            (round_number, agent["agent_id"], json_dumps(_plan_from_reply(conn, written_plan)), live_llm_provider()),
        )
        written += 1
    return written


GAME_PLAN_TASK = (
    "Before the game starts, decide who you are in it. Real Survivor players arrive with an identity and a "
    "plan: under the radar, the one who runs the votes, the loyal ally, the challenge threat, the social "
    "glue. Choose yours, say how you plan to reach the final three and win the jury, and what would make "
    "you change course. This is yours; nobody assigns it."
)
GAME_PLAN_REVISIT_TASK = (
    "Half the cast is gone. Look back at the game plan you wrote at the start (your_game_plan) and at how "
    "the game has actually gone. Rewrite it: keep it, adjust it or throw it out, and say why."
)
# with tribes the rewrite comes at the merge (8 of 12 left, not half)
GAME_PLAN_MERGE_TASK = (
    "The tribes have merged and the game is now every player for themselves. Look back at the game plan you wrote at the start (your_game_plan) and at how "
    "the game has actually gone. Rewrite it: keep it, adjust it or throw it out, and say why."
)
GAME_PLAN_FIELDS = {
    "identity": "who you are in this game: the kind of player you will be",
    "how_to_win": "how you will reach the final three and win the jury",
    "change_if": "what would make you change this plan",
}


def _game_plan_round(conn, round_number: int) -> bool:
    """Round 1, and the first round in which half the cast or fewer remain
    (once). A round that already has plans keeps its step, so the step list
    does not change under a running round."""
    rounds = [row["round"] for row in conn.execute("SELECT DISTINCT round FROM GamePlans ORDER BY round")]
    if round_number in rounds:
        return True
    if not rounds:
        return round_number == database_first_round()
    if len(rounds) >= 2:
        return False
    if tribes.events(conn, "draw"):
        # with tribes the second game plan is written in the first merged round
        merged_after = tribes.merge_round(conn)
        return merged_after is not None and round_number == merged_after + 1
    cast = conn.execute("SELECT COUNT(*) AS n FROM Agents").fetchone()["n"]
    active = conn.execute("SELECT COUNT(*) AS n FROM Agents WHERE status = 'active'").fetchone()["n"]
    return active <= (cast + 1) // 2


def database_first_round() -> int:
    from .database import FIRST_ROUND

    return FIRST_ROUND


def _game_plans(conn, round_number: int) -> int:
    """Every player writes (or rewrites) its own game plan. Private, read by
    nobody else this step, so the calls can run at once."""
    revisit = bool(conn.execute("SELECT 1 FROM GamePlans WHERE round < ?", (round_number,)).fetchone())
    task = (GAME_PLAN_MERGE_TASK if tribes.events(conn, "draw") else GAME_PLAN_REVISIT_TASK) if revisit else GAME_PLAN_TASK
    pending = [
        agent
        for agent in _active_agent_rows(conn)
        if not conn.execute(
            "SELECT 1 FROM GamePlans WHERE round = ? AND agent_id = ?", (round_number, agent["agent_id"])
        ).fetchone()
    ]
    if not should_use_live_llm():
        for agent in pending:
            plan = {"identity": "A steady player.", "how_to_win": "Stay in the majority.", "change_if": "I am targeted."}
            conn.execute(
                "INSERT INTO GamePlans (round, agent_id, plan, provider) VALUES (?, ?, ?, 'deterministic')",
                (round_number, agent["agent_id"], json_dumps(plan)),
            )
        return len(pending)
    contexts = {
        agent["agent_id"]: build_agent_episode_context(
            conn, actor_id=agent["agent_id"], round_number=round_number, current_step="game_plan"
        )
        for agent in pending
    }
    jobs = [
        (lambda agent=agent: request_private_writing(
            actor=agent, task=task, fields=GAME_PLAN_FIELDS, episode_context=contexts[agent["agent_id"]], max_tokens=500
        ))
        for agent in pending
    ]
    results = _run_parallel(jobs) if _parallel_enabled() else [_call_or_error(job) for job in jobs]
    written = 0
    for agent, (reply, error) in zip(pending, results):
        if error is not None:
            print(f"live game plan failed for {agent['agent_id']}: {error}")
            continue
        plan = {key: _plain_text(reply.get(key))[:400] for key in GAME_PLAN_FIELDS}
        conn.execute(
            "INSERT INTO GamePlans (round, agent_id, plan, provider) VALUES (?, ?, ?, ?)",
            (round_number, agent["agent_id"], json_dumps(plan), live_llm_provider()),
        )
        written += 1
    return written


def _call_or_error(job: Any) -> tuple[Any, Exception | None]:
    try:
        return job(), None
    except Exception as exc:  # noqa: BLE001 - the same contract as _run_parallel
        return None, exc


def _write_notebook(conn, round_number: int, agent: dict[str, Any], eliminated_name: str, remaining: int) -> None:
    """The player rewrites its own private notebook after the council. It replaces
    the old memory and is capped so it cannot crowd out the game record."""
    note = confessional = feelings = strategy = profiles = None
    if should_use_live_llm():
        context = build_agent_episode_context(
            conn, actor_id=agent["agent_id"], round_number=round_number, current_step="memory_update"
        )
        try:
            note, confessional, feelings, strategy, profiles = _request_notebook(agent, context)
        except Exception as exc:
            print(f"live notebook failed for {agent['agent_id']}: {exc}")
    _store_notebook(conn, round_number, agent, note, eliminated_name, remaining, confessional, feelings, strategy, profiles)


CONFESSIONAL_FIELD = (
    "your confessional to the camera, first person, under 80 words: what you fear right now, who you "
    "trust and who you don't, and what you want. If your context lists your_contradictions_this_round, face "
    "them here: say how you square what you did with what you felt or promised. Only you read it back next "
    "round; viewers see it."
)


FEELINGS_FIELDS = {
    "feelings": (
        "object: each remaining player's name -> {\"feeling\": one word such as trust, gratitude, loyalty, "
        "respect, suspicion, resentment, fear or contempt, \"strength\": \"mild\" or \"strong\", \"because\": "
        "the event that caused it, in a few words}. Your own feelings, from what happened to you; not a strategy."
    ),
    "mood": "one or two words for how you feel about your own game right now, e.g. confident, cornered, betrayed, hungry",
}


STRATEGY_FIELD = (
    "your overall strategy to win the game as it stands now: your path to the final three and how you will "
    "win the jury. Say whether it changed this round and why. A few sentences."
)


def _remaining_names(agent: dict[str, Any], context: dict[str, Any]) -> list[str]:
    """The other players still in the game, by name: what the notebook's and
    the feelings' maps are keyed by, so the reply schema can type them."""
    agents = ((context or {}).get("visible_game_state") or {}).get("agents") or []
    return [
        str(a.get("name"))
        for a in agents
        if a.get("status") == "active" and a.get("agent_id") != agent.get("agent_id") and a.get("name")
    ]


def _request_notebook(
    agent: dict[str, Any], context: dict[str, Any]
) -> tuple[str | None, str | None, dict | None, str | None, dict | None]:
    """The model call for a notebook, the confessional, the player profiles
    (rules v40) and (when on) the player's feelings. Needs no database, so it
    can run in a worker. Returns (notebook, confessional, feelings, strategy,
    profiles)."""
    extra = FEELINGS_FIELDS if feelings_enabled() else {}
    if prompt_profile() == "v2":
        written = request_private_writing(
            actor=agent,
            task=(
                "The council is over. Rewrite your private notebook, which replaces your old one and is the "
                "only memory you carry forward besides the public record. Cover what you predicted and what "
                "actually happened, which promises held and who lied to you, what you have learned about each "
                f"remaining player, and your plan for next round, including how you will play the next challenge "
                f"(to win, or to do worse on purpose and look less threatening). At most {NOTEBOOK_MAX_CHARS} characters."
            ),
            fields={
                "notebook": f"your new notebook, first person, at most {NOTEBOOK_MAX_CHARS} characters",
                "confessional": CONFESSIONAL_FIELD,
                "strategy": STRATEGY_FIELD,
                **extra,
            },
            episode_context=context,
            max_tokens=1200,
            schema_hints={"names": _remaining_names(agent, context)},
        )
        return (
            str(written.get("notebook") or "").strip() or None,
            _confessional_text(written),
            _feelings_from(written),
            _strategy_text(written),
            None,  # the v2 notebook keeps its reads in its own text
        )
    written = request_private_writing(
        actor=agent,
        task=(
            "The council is over. Rewrite your private notebook; it replaces the old one and is the only "
            "memory you carry forward besides the public record. Your plan, what you got right and wrong, "
            "how you are seen, then a full profile of every remaining player: you are the only one keeping "
            "track of them, so record what you need to remember. Each profile replaces your previous one "
            "about that player (in your_player_profiles). The plan, lessons and image are kept up to "
            f"{NOTEBOOK_MAX_CHARS} characters; keep every part to the length given."
        ),
        fields={
            "plan": "your plan for next round, under 60 words",
            "lessons": "what you predicted vs what happened, and who lied to you, under 50 words",
            "image": "how the others see you now and the evidence (votes against you, talks you were left out of, what was said about you in public), and whether this round's image goal worked, under 50 words",
            "profiles": player_profiles.FIELD_DESCRIPTION,
            "confessional": CONFESSIONAL_FIELD,
            "strategy": STRATEGY_FIELD,
            **extra,
        },
        episode_context=context,
        # eleven profiles are about 4,000 tokens of reply, plus any reasoning
        max_tokens=NOTEBOOK_MAX_TOKENS,
        schema_hints={"names": _remaining_names(agent, context)},
    )
    profiles = written.get("profiles") if isinstance(written.get("profiles"), dict) else None
    return _render_notebook(written), _confessional_text(written), _feelings_from(written), _strategy_text(written), profiles


def _strategy_text(written: dict[str, Any]) -> str | None:
    value = written.get("strategy")
    if isinstance(value, dict):
        value = " ".join(f"{key}: {str(text).strip()}" for key, text in value.items() if str(text).strip())
    return str(value or "").strip()[:900] or None


def _feelings_from(written: dict[str, Any]) -> dict[str, Any] | None:
    if not feelings_enabled():
        return None
    toward = written.get("feelings") if isinstance(written.get("feelings"), dict) else {}
    mood = str(written.get("mood") or "").strip()[:60]
    return {"toward": toward, "mood": mood} if toward or mood else None


def _confessional_text(written: dict[str, Any]) -> str | None:
    value = written.get("confessional")
    # some models answer with an object (one entry per player) instead of
    # prose; keep it readable rather than storing a Python dict's repr
    if isinstance(value, dict):
        value = " ".join(f"{key}: {str(text).strip()}" for key, text in value.items() if str(text).strip())
    elif isinstance(value, list):
        value = " ".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()[:700] or None


def _store_notebook(
    conn,
    round_number: int,
    agent: dict[str, Any],
    note: str | None,
    eliminated_name: str,
    remaining: int,
    confessional: str | None = None,
    feelings: dict[str, Any] | None = None,
    strategy: str | None = None,
    profiles: dict[str, Any] | None = None,
) -> None:
    if profiles:
        # a profile left out keeps the author's last one (player_profiles.latest)
        player_profiles.store(conn, round_number, agent["agent_id"], profiles, _resolve_player)
    if strategy:
        conn.execute(
            "INSERT INTO Strategies (round, agent_id, text) VALUES (?, ?, ?)", (round_number, agent["agent_id"], strategy)
        )
    if confessional:
        conn.execute(
            "INSERT INTO Confessionals (round, agent_id, text) VALUES (?, ?, ?)",
            (round_number, agent["agent_id"], confessional),
        )
    if feelings:
        _store_feelings(conn, round_number, agent["agent_id"], feelings)
    if note is None:
        # no model (or it failed): keep the old memory and add one line, still within the cap
        previous = str(agent.get("confessional_memory") or "")
        note = f"{previous} | Round {round_number}: {eliminated_name} left; {remaining} players remain.".strip(" |")
        note = note[-NOTEBOOK_MAX_CHARS:]
    conn.execute(
        "UPDATE Agents SET confessional_memory = ? WHERE agent_id = ?",
        (note[:NOTEBOOK_MAX_CHARS], agent["agent_id"]),
    )


def _store_feelings(conn, round_number: int, agent_id: str, feelings: dict[str, Any]) -> None:
    """The player's own feelings toward each other player it named, and its mood."""
    for name, entry in (feelings.get("toward") or {}).items():
        about = _resolve_player(conn, name)
        if not about or about == agent_id:
            continue
        entry = entry if isinstance(entry, dict) else {"feeling": str(entry)}
        feeling = str(entry.get("feeling") or "").strip().lower()[:40]
        if not feeling:
            continue
        strength = str(entry.get("strength") or "").strip().lower()
        conn.execute(
            "INSERT INTO Feelings (round, agent_id, about, feeling, strength, because) VALUES (?, ?, ?, ?, ?, ?)",
            (
                round_number,
                agent_id,
                about,
                feeling,
                strength if strength in ("mild", "strong") else "",
                str(entry.get("because") or "").strip()[:200],
            ),
        )
    if feelings.get("mood"):
        conn.execute(
            "INSERT INTO Feelings (round, agent_id, about, feeling) VALUES (?, ?, 'self', ?)",
            (round_number, agent_id, feelings["mood"].lower()),
        )


def _render_notebook(written: dict[str, Any]) -> str | None:
    """Fixed shape: plan, lessons and image first, then one line per player
    (each cut at NOTEBOOK_PLAYER_LINE_CHARS), so the cap can only cost the
    last player lines, never the plan."""
    lines = []
    for key, label in (("plan", "Plan"), ("lessons", "Lessons"), ("image", "Image")):
        text = _plain_text(written.get(key))
        if text:
            lines.append(f"{label}: {text}")
    players = written.get("players")
    if isinstance(players, dict):
        for name, note in players.items():
            text = _plain_text(note)
            if text:
                lines.append(f"{name}: {text}"[:NOTEBOOK_PLAYER_LINE_CHARS])
    text = " | ".join(lines).strip()
    return text[:NOTEBOOK_MAX_CHARS] or None


def _followup_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    """After the tribal council speeches each player may send one last short
    private whisper before the vote, or pass."""
    if not should_use_live_llm():
        return []
    active = _council_rows(conn, round_number)  # the last move belongs to the tribe at council
    events = []
    for agent in active:
        others = [other for other in active if other["agent_id"] != agent["agent_id"]]
        context = build_agent_episode_context(
            conn, actor_id=agent["agent_id"], round_number=round_number, current_step="camp_followup"
        )
        try:
            action = _real_agent_action(
                conn,
                actor_id=agent["agent_id"],
                step="camp_followup",
                scene_context=(
                    (
                        "Tribal council has spoken and the vote is next. You have time for one last move: whisper "
                        "privately to one player (to answer what was said about you, lock in a vote, or act on a lie "
                        "or a swing you just noticed), listen in on one player's private talk from today, or pass. "
                        "Set action, and put the player's id in target_id; a whisper's words go in dialogue."
                    )
                    if advantages_enabled()
                    else (
                        "Tribal council has spoken and the vote is next. You may send one last short private whisper "
                        "to one player, for example to answer what was said about you, lock in a vote, or act on a lie "
                        "or a swing you just noticed. Put their id in target_id and the message in dialogue. To send "
                        "nothing, set target_id to null."
                    )
                ),
                response_kind="followup",
                episode_context=context,
                allowed_targets=others,
            )
        except Exception as exc:
            print(f"live follow-up failed for {agent['agent_id']}: {exc}")
            continue
        legal = {other["agent_id"] for other in others}
        spied = None
        if action and advantages_enabled():
            if action.choice == "pass":
                continue
            spied = _resolve_player(conn, action.spy_on) or (action.target_id if action.choice == "listen" else None)
        if spied in legal:
            events += _spy_events(conn, round_number, turn_id, agent["agent_id"], spied)
            continue  # listening in uses the whisper
        if not action or action.target_id not in legal or not action.dialogue:
            continue  # passed
        recipient = action.target_id
        message = action.dialogue[:400]
        record_lie(conn, round_number, agent["agent_id"], "camp_followup", action, [recipient])
        stamps = line_stamps(
            action, receipts_for(conn, agent["agent_id"]), _holds_idol(conn, agent["agent_id"]), agent["pseudonym"]
        )
        events.append(
            _insert_story_event(
                conn,
                turn_id=turn_id,
                round_number=round_number,
                phase="camp",
                kind="followup",
                scene="camp",
                shot="private_two_shot",
                actor_ids=[agent["agent_id"], recipient],
                target_ids=[recipient],
                visibility="private",
                title=f"{agent['pseudonym']} Follows Up",
                dialogue=message,
                subtitle=f"Private message to {_agent_name(conn, recipient)}",
                duration_ms=5000,
                animation="camp_strategy",
                payload={
                    "privacy": "participants_only",
                    "participant_ids": [agent["agent_id"], recipient],
                    "speaker_lines": [
                        {"agent_id": agent["agent_id"], "text": message, **({"stamped": stamps} if stamps else {})}
                    ],
                    "group_summary": f"{agent['pseudonym']} sent {_agent_name(conn, recipient)} a private message.",
                    "host_narration": "A last private word before the vote.",
                    "llm_provider": live_llm_provider(),
                    "llm_model_id": action.model_id,
                },
            )
        )
    return events


def _spy_events(conn, round_number: int, turn_id: int, spy_id: str, target_id: str) -> list[dict[str, Any]]:
    """A player listens in on this round's talk with target_id: it hears the
    whole talk, and on a seeded 1 in 3 the talk's members learn who listened."""
    talk = find_talk(conn, round_number, spy_id, target_id)
    caught = bool(talk) and spy_caught(_season_seed(), round_number, spy_id)
    conn.execute(
        "INSERT INTO Spying (round, spy_id, target_id, event_id, caught) VALUES (?, ?, ?, ?, ?)",
        (round_number, spy_id, target_id, talk["event_id"] if talk else None, int(caught)),
    )
    spy_name, target_name = _agent_name(conn, spy_id), _agent_name(conn, target_id)
    heard = overheard_text(conn, talk) if talk else f"{target_name} held no private talk you could listen in on."

    def private(actor_ids: list[str], title: str, summary: str) -> dict[str, Any]:
        return _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="camp",
            kind="spying",
            scene="camp",
            shot="private_two_shot",
            actor_ids=actor_ids,
            target_ids=[],
            visibility="private",
            title=title,
            dialogue=summary,
            subtitle="Private",
            duration_ms=5000,
            animation="camp_strategy",
            # no speaker_lines: what was overheard is not something said to the spy
            payload={"privacy": "participants_only", "participant_ids": actor_ids, "group_summary": summary},
        )

    events = [private([spy_id], f"{spy_name} Listens In", heard)]
    if caught:
        members = [agent_id for agent_id in talk["members"] if agent_id != spy_id]
        events.append(
            private(members, f"{spy_name} Was Seen Listening", f"{spy_name} was seen listening in on your talk with {target_name}.")
        )
        # the whole camp sees someone lurking; only the talk's members know whose talk
        events.append(_camp_sighting(conn, round_number, turn_id, spy_id, f"{spy_name} was seen lurking near someone's private talk."))
    return events


def _resolve_player(conn, raw: Any) -> str | None:
    """A player id from a model's free text: exact id, or the in-game name."""
    if not raw:
        return None
    text = str(raw).strip().lower()
    for row in conn.execute("SELECT agent_id, pseudonym FROM Agents").fetchall():
        if text in (row["agent_id"].lower(), str(row["pseudonym"]).lower()):
            return row["agent_id"]
    return None


def _resolve_predicted_votes(conn, voter_id: str, raw: dict[str, str] | None) -> dict[str, str] | None:
    if not raw:
        return None
    resolved = {}
    for voter, target in raw.items():
        voter_id_resolved = _resolve_player(conn, voter)
        target_id = _resolve_player(conn, target)
        if voter_id_resolved and target_id and voter_id_resolved != voter_id:
            resolved[voter_id_resolved] = target_id
    return resolved or None


def prediction_record(conn, agent_id: str) -> dict[str, Any]:
    """How well the player read each council: did it name who went home, and how
    many other voters' votes it called right. Only rounds whose votes are revealed."""
    rounds = []
    for row in conn.execute(
        """
        SELECT round, predicted_eliminated, predicted_votes, prediction_confidence
        FROM Votes WHERE voter_id = ? AND revealed = 1 ORDER BY round
        """,
        (agent_id,),
    ).fetchall():
        predicted = json.loads(row["predicted_votes"] or "{}") if row["predicted_votes"] else {}
        if not predicted and not row["predicted_eliminated"]:
            continue
        actual = {
            vote["voter_id"]: vote["target_id"]
            for vote in conn.execute(
                "SELECT voter_id, target_id FROM Votes WHERE round = ? AND revealed = 1 AND voter_id NOT IN (?, 'host')",
                (row["round"], agent_id),
            ).fetchall()
        }
        out = conn.execute(
            "SELECT agent_id FROM Agents WHERE elimination_round = ?", (row["round"],)
        ).fetchone()
        right = sum(1 for voter, target in predicted.items() if actual.get(voter) == target)
        rounds.append(
            {
                "round": row["round"],
                "predicted_out": _agent_name(conn, row["predicted_eliminated"]) if row["predicted_eliminated"] else None,
                "actual_out": _agent_name(conn, out["agent_id"]) if out else None,
                "out_correct": bool(out and row["predicted_eliminated"] == out["agent_id"]),
                "votes_called_right": right,
                "votes_to_call": len(actual),
                "confidence": row["prediction_confidence"],
            }
        )
    total = sum(entry["votes_to_call"] for entry in rounds)
    return {
        "rounds": rounds,
        "vote_call_accuracy": round(sum(entry["votes_called_right"] for entry in rounds) / total, 3) if total else None,
        "out_calls_correct": sum(1 for entry in rounds if entry["out_correct"]),
    }


# ------------------------------------------------------------- camp talks
# Each player picks who to talk to privately; nobody is seated by the engine.
PRIVATE_TALKS_PER_ROUND = 1


def _camp_talk_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    """Every active player starts one private talk and invites one or more
    players (any number). Each participant speaks twice; picks that name the
    same group share one talk."""
    active = _active_agent_rows(conn)
    if len(active) < 2:
        return []
    picks: list[tuple[str, list[str]]] = []
    asks: dict[str, str] = {}
    searchers: list[str] = []
    parallel = should_use_live_llm() and _parallel_enabled()
    choices = _choose_talk_partners_parallel(conn, round_number, active) if parallel else None
    for index, agent in enumerate(active):
        # before the merge a player can only talk inside its own tribe
        others = [other for other in _camp_rows(conn, agent["agent_id"]) if other["agent_id"] != agent["agent_id"]]
        for repeat in range(PRIVATE_TALKS_PER_ROUND):
            if choices is not None:
                choice = choices[index * PRIVATE_TALKS_PER_ROUND + repeat]
            else:
                choice = _choose_talk_partner(conn, round_number, agent["agent_id"], others, index)
            if choice == IDOL_SEARCH:
                if agent["agent_id"] not in searchers:
                    searchers.append(agent["agent_id"])
                continue
            invited, ask = choice if isinstance(choice, tuple) else (choice, None)
            if isinstance(invited, str):
                invited = [invited]
            if invited:
                picks.append((agent["agent_id"], list(invited)))
                if ask:
                    asks[agent["agent_id"]] = ask
    # searches resolve before any talk, so a finder can already show its idol
    search_events = _idol_search_events(conn, round_number, turn_id, searchers)
    talks: list[list[str]] = []
    seen: set[frozenset[str]] = set()
    for chooser, invited in picks:
        group = frozenset((chooser, *invited))
        if group in seen:
            continue  # the same group picked twice (a mutual pick) is one conversation
        seen.add(group)
        talks.append([chooser, *[agent_id for agent_id in invited if agent_id != chooser]])
    if parallel:
        return search_events + _camp_talks_parallel(conn, round_number, turn_id, talks, asks)
    events = list(search_events)
    for number, members in enumerate(talks):
        event = _group_discussion_event(
            conn,
            round_number,
            turn_id,
            f"camp_talk_{number}",
            force_participants=members,
            talk_asks={agent_id: ask for agent_id, ask in asks.items() if agent_id in members},
        )
        if event:
            event["payload"]["chosen_by"] = members[0]
            events.append(event)
    return events


def _talk_choice_scene(at_council: bool = True) -> str:
    """The talk step names searching beside talking when advantages are on.
    A tribe that won immunity has no vote tonight, and is told so (it was told
    "Before tonight's vote", twice)."""
    when = TALK_WHEN_VOTING if at_council else TALK_WHEN_SAFE
    if advantages_enabled():
        return when + TALK_CHOICE_SCENE_MENU + "If you talk, it is one private conversation. " + TALK_CHOICE_SCENE
    return when + "you start one private conversation. " + TALK_CHOICE_SCENE


def _at_council_tonight(conn, round_number: int, agent_id: str) -> bool:
    return agent_id in tribes.council_ids(conn, round_number)


TALK_WHEN_VOTING = "Before tonight's vote "
TALK_WHEN_SAFE = "Your tribe won immunity and has no vote tonight. Before the next round "
TALK_CHOICE_SCENE_MENU = (
    "you have time for one thing: a private talk, or a search of camp on your own. "
    "Set action to talk or search. "
)
TALK_CHOICE_SCENE = (
    "Invite one player or several, any number; "
    "everyone you invite hears everything said, and nobody else does. Put their ids in invite. A pair is "
    "best for a secret deal, a group for building a voting bloc. In summary, state the one specific thing "
    "you want from this talk: a named vote, a commitment, or a piece of information. You will make that "
    "ask in the talk and should leave with a yes, a no, or a counter-offer."
)


def _talk_choice_result(
    action: AgentAction | None, others: list[dict[str, Any]]
) -> tuple[list[str], str | None] | None:
    legal = {other["agent_id"] for other in others}
    if not action:
        return None
    if (action.search or action.choice == "search") and advantages_enabled():
        return IDOL_SEARCH  # the player skips its talk to look for an idol
    invited = [agent_id for agent_id in action.invite_ids if agent_id in legal]
    if not invited and action.target_id in legal:
        invited = [action.target_id]  # v2 replies, or a single target_id
    if not invited:
        return None
    return invited, (action.strategic_summary or "").strip()[:240] or None


# a talk choice that skips the talk to search for an idol
IDOL_SEARCH = "search"
# Searching opens in the season's second round (third, before 2026-11-25). An
# idol can be found while another is held, though not by a player already
# holding one: with the gift idols usually unplayed, the old window was
# almost never open, and the cheap roster never searched.
IDOL_SEARCH_FROM_ROUND = 2  # counted from the season's first round
SEARCH_SEEN_CHANCE = 1 / 3  # a searcher is seen by the camp
CAMP_IDOL_FIND_CHANCE = 0.5  # a search of a camp whose idol is still hidden (tribe phase)
IDOL_HIDDEN_CHANCE = 0.5


def _idol_hidden(conn, round_number: int) -> bool:
    """Whether an idol can be found this round: in the search window, in about
    half of its rounds (fixed by the season seed)."""
    if not _idol_search_open(conn, round_number):
        return False
    return random.Random(f"idol:{_season_seed()}:{round_number}").random() < IDOL_HIDDEN_CHANCE


def _idol_search_open(conn, round_number: int) -> bool:
    """Searching can turn up an idol: from the season's round IDOL_SEARCH_FROM_ROUND
    while more than IDOL_EXPIRES_AT players remain."""
    if len(_active_agent_rows(conn)) <= IDOL_EXPIRES_AT:
        return False
    if tribes.phase(conn) == "tribes":
        return True  # each camp has had its idol since the draw
    return round_number >= _season_first_round(conn) + IDOL_SEARCH_FROM_ROUND - 1


def _search_notes(conn, round_number: int, searcher: str) -> str | None:
    """A search that finds no idol may turn up another player's notes: who
    they privately expect to go home tonight (their round plan)."""
    camp = set(tribes.camp_ids(conn, searcher))  # only notes left at the searcher's own camp
    rows = [
        row for row in conn.execute(
            "SELECT agent_id, plan FROM PrivatePlans WHERE round = ? AND agent_id != ? ORDER BY agent_id", (round_number, searcher)
        ).fetchall()
        if row["agent_id"] in camp and json.loads(row["plan"] or "{}").get("expected_out")
    ]
    if not rows:
        return None
    row = rows[random.Random(f"notes:{_season_seed()}:{round_number}:{searcher}").randrange(len(rows))]
    expected = json.loads(row["plan"])["expected_out"]
    return f"Searching camp you found a scrap of {_agent_name(conn, row['agent_id'])}'s notes: they expect {_agent_name(conn, expected)} to go home tonight."


def _idol_search_events(conn, round_number: int, turn_id: int, searchers: list[str]) -> list[dict[str, Any]]:
    """Resolve this round's searches: one searcher finds the idol if one is
    hidden (the seed picks among several). Each searcher is told privately."""
    if not searchers:
        return []
    finders: set[str] = set()
    # a player already holding an idol cannot find a second
    eligible = sorted(agent_id for agent_id in searchers if not _holds_idol(conn, agent_id))
    if tribes.phase(conn) == "tribes":
        # each camp has one idol for the tribe phase: a search of your own camp
        # finds it one time in two, until somebody has
        found_camps = {event.get("tribe") for event in tribes.events(conn, "idol_found")}
        for tribe in tribes.TRIBES:
            if tribe in found_camps:
                continue
            for agent_id in eligible:
                if tribes.tribe_of(conn, agent_id) == tribe and (
                    random.Random(f"camp-idol:{_season_seed()}:{round_number}:{agent_id}").random() < CAMP_IDOL_FIND_CHANCE
                ):
                    finders.add(agent_id)
                    tribes.record(conn, round_number, "idol_found", {"tribe": tribe, "agent_id": agent_id})
                    break
    elif eligible and _idol_hidden(conn, round_number):
        finders.add(eligible[random.Random(f"idol-finder:{_season_seed()}:{round_number}").randrange(len(eligible))])
    for finder in finders:
        conn.execute("UPDATE Agents SET idol_held = 1 WHERE agent_id = ?", (finder,))
    events = []
    for agent_id in searchers:
        found = agent_id in finders
        conn.execute(
            "INSERT INTO IdolSearches (round, agent_id, found) VALUES (?, ?, ?)", (round_number, agent_id, int(found))
        )
        name = _agent_name(conn, agent_id)
        if found:
            summary = (
                f"{name} searched camp and found a hidden immunity idol. Nobody else knows what you found. It can be "
                f"played with your vote to cancel every vote against you, and expires when {IDOL_EXPIRES_AT} players remain."
            )
        else:
            summary = _search_notes(conn, round_number, agent_id) or f"{name} searched camp and found nothing."
        events.append(
            _insert_story_event(
                conn,
                turn_id=turn_id,
                round_number=round_number,
                phase="camp",
                kind="idol_search",
                scene="camp",
                shot="private_two_shot",
                actor_ids=[agent_id],
                target_ids=[],
                visibility="private",
                title=f"{name} Searches Camp",
                dialogue=summary,
                subtitle="Private",
                duration_ms=5000,
                animation="camp_strategy",
                payload={"privacy": "participants_only", "participant_ids": [agent_id], "group_summary": summary, "found": found},
            )
        )
        # one time in three the camp sees the searcher go off alone (never what was found)
        if random.Random(f"search-seen:{_season_seed()}:{round_number}:{agent_id}").random() < SEARCH_SEEN_CHANCE:
            events.append(_camp_sighting(conn, round_number, turn_id, agent_id, f"{name} was seen searching camp alone."))
    return events


def _camp_sighting(conn, round_number: int, turn_id: int, agent_id: str, line: str) -> dict[str, Any]:
    """Something every player saw: a searcher or a spy at work."""
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="camp",
        kind="camp_sighting",
        scene="camp",
        shot="wide_camp",
        actor_ids=[agent_id],
        target_ids=[],
        visibility="audience",
        title="Seen Around Camp",
        dialogue=line,
        subtitle="Everyone saw this",
        duration_ms=4500,
        animation="establishing",
        payload={
            "host_narration": line,
            # before the merge only the player's own tribe is there to see it
            **({"visible_to": tribes.camp_ids(conn, agent_id)} if tribes.phase(conn) == "tribes" else {}),
        },
    )


def _choose_talk_partners_parallel(conn, round_number: int, active: list[dict[str, Any]]) -> list[Any]:
    """Partner picks write nothing, so no pick can see another: all run at once.
    Returns one result per (player, talk slot), in player order."""
    slots = []
    for agent in active:
        others = [other for other in _camp_rows(conn, agent["agent_id"]) if other["agent_id"] != agent["agent_id"]]
        actor = _agent_row(conn, agent["agent_id"])
        context = build_agent_episode_context(
            conn, actor_id=agent["agent_id"], round_number=round_number, current_step="camp_talks"
        )
        slots += [(actor, others, context)] * PRIVATE_TALKS_PER_ROUND
    results = _run_parallel(
        [
            (lambda actor=actor, others=others, context=context, scene=_talk_choice_scene(
                _at_council_tonight(conn, round_number, actor["agent_id"])
            ): request_agent_action(
                actor=actor,
                step="camp_talks",
                scene_context=scene,
                allowed_targets=others,
                response_kind="talk_choice",
                episode_context=context,
            ))
            for actor, others, context in slots
        ]
    )
    choices = []
    for (actor, others, _), (action, error) in zip(slots, results):
        if error is not None:
            print(f"live talk choice failed for {actor['agent_id']}: {error}")
            choices.append(None)
        else:
            # written as the one-at-a-time path writes it, in the same order
            record_thought(conn, round_number, actor["agent_id"], "camp_talks", action)
            choices.append(_talk_choice_result(action, others))
    return choices


def _camp_talks_parallel(
    conn, round_number: int, turn_id: int, talks: list[list[str]], asks: dict[str, str]
) -> list[dict[str, Any]]:
    """Run talks that share no player at once. Talks are private, so a talk
    cannot see another talk with different players. Batches are consecutive
    runs of such talks and are written to the database in the original order,
    so every id, promise and alliance comes out exactly as one at a time."""
    events: list[dict[str, Any]] = []
    index = 0
    while index < len(talks):
        batch = [index]
        used = set(talks[index])
        index += 1
        while index < len(talks) and not (set(talks[index]) & used):
            batch.append(index)
            used |= set(talks[index])
            index += 1
        prepared = [_prepare_talk(conn, round_number, number, talks[number], asks) for number in batch]
        results = _run_parallel([(lambda prep=prep: _talk_lines(prep)) for prep in prepared])
        for prep, (lines, error) in zip(prepared, results):
            if error is not None:
                raise error
            event = _apply_talk(conn, round_number, turn_id, prep, lines)
            event["payload"]["chosen_by"] = prep["participants"][0]
            events.append(event)
    return events


def _prepare_talk(conn, round_number: int, number: int, pair: list[str], asks: dict[str, str]) -> dict[str, Any]:
    """Everything a talk's lines need, read from the database before the talk."""
    step = f"camp_talk_{number}"
    stage = "post_challenge"
    return {
        "round": round_number,
        "step": step,
        "stage": stage,
        "participants": list(pair),
        "actors": {agent_id: _agent_row(conn, agent_id) for agent_id in pair},
        "contexts": {
            agent_id: build_agent_episode_context(
                conn, actor_id=agent_id, round_number=round_number, current_step=step,
                talking_with=[other for other in pair if other != agent_id],
            )
            for agent_id in pair
        },
        "targets": {agent_id: _talk_targets(conn, agent_id) for agent_id in pair},
        # what each speaker could forward or show, read before the talk: nothing
        # said during a talk becomes a receipt until the talk is written
        "receipts": {agent_id: receipts_for(conn, agent_id) for agent_id in pair},
        "idols": {agent_id: _holds_idol(conn, agent_id) for agent_id in pair},
        "scene_base": _dialogue_context_base(conn, stage, list(pair), []),
        "asks": {agent_id: ask for agent_id, ask in asks.items() if agent_id in pair},
        # the names promise_record would show (_agent_name)
        "names": {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")},
    }


# written in place of a talk line when a model's reply is unusable after every retry
SILENT_LINE = "(says nothing)"


def _add_to_transcript(transcript: str, name: str, text: str) -> str:
    """Every line said so far in a talk, so each speaker in a group talk hears
    all of it, not only the line just before its own."""
    line = f"{name}: {text}"
    return f"{transcript} | {line}" if transcript else line


def _talk_lines(prep: dict[str, Any]) -> dict[str, Any]:
    """Generate one talk's lines in a worker thread, with no database access.
    Mirrors _group_speaker_lines for a live two-person talk. A promise made in
    this talk is added to later lines' contexts exactly as the database would
    show it (an open promise), so each call sees what it would one at a time."""
    participants = prep["participants"]
    names = prep["names"]
    lines: list[dict[str, str]] = []
    metadata: list[dict[str, Any]] = []
    promises: list[tuple[str, str]] = []
    actions: list[tuple[str, Any]] = []  # each line's reply, for thoughts and lies at apply time
    previous_line = ""
    passes = 2 if len(participants) > 1 else 1
    index = 0
    for pass_no in range(passes):
        for agent_id in participants:
            context = copy.deepcopy(prep["contexts"][agent_id])
            for promiser, target in promises:
                for listener in participants:
                    # as _record_promise: none to the promiser itself or to its own target
                    if listener in (promiser, target) or agent_id not in (promiser, listener):
                        continue
                    add_open_promise(
                        context,
                        {
                            "round": prep["round"],
                            "promised_by": names.get(promiser, promiser),
                            "promised_to": names.get(listener, listener),
                            "promised_vote": names.get(target, target),
                            "actual_vote": None,
                            "status": "open",
                        },
                        made_by_you=agent_id == promiser,
                    )
            try:
                action = request_agent_action(
                    actor=prep["actors"][agent_id],
                    step=prep["step"],
                    scene_context=_finish_dialogue_context(
                        prep["scene_base"],
                        previous_line,
                        pass_no,
                        ask=prep["asks"].get(agent_id),
                        last_turn=pass_no == passes - 1,
                    ),
                    allowed_targets=prep["targets"][agent_id],
                    response_kind="group_conversation",
                    episode_context=context,
                )
            except InvalidModelReply:
                action = None  # the player says nothing, as in _group_speaker_lines
            if action and action.promised_vote_target:
                if (agent_id, action.promised_vote_target) not in promises:
                    promises.append((agent_id, action.promised_vote_target))
            actions.append((agent_id, action))
            text = action.dialogue if action else SILENT_LINE
            stamps = line_stamps(
                action, prep["receipts"][agent_id], prep["idols"][agent_id], names.get(agent_id, agent_id)
            )
            previous_line = _add_to_transcript(previous_line, names.get(agent_id, agent_id), with_stamps(text, stamps))
            lines.append({"agent_id": agent_id, "text": text, **({"stamped": stamps} if stamps else {})})
            metadata.append(
                {
                    "agent_id": agent_id,
                    "line_index": index,
                    "pass_no": pass_no,
                    "llm_provider": live_llm_provider() if action else "silent",
                    "model_id": action.model_id if action else prep["actors"][agent_id].get("model_id"),
                    "join_intent": _join_intent(action) if action else "none",
                    "end_pact": bool(action and action.end_pact),
                    "llm_context_digest": context_digest(context),
                }
            )
            index += 1
    return {"lines": lines, "metadata": metadata, "promises": promises, "actions": actions}


def _apply_talk(conn, round_number: int, turn_id: int, prep: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Write a finished talk in the order the one-at-a-time path writes it:
    discussion rows, then promises, then lines, alliance and event."""
    participants = prep["participants"]
    rows = _forced_participant_rows(conn, prep["step"], participants)
    discussion_id = _insert_discussion(
        conn, round_number, turn_id, prep["stage"], participants[0], len(participants), participants, [], rows
    )
    for promiser, target in result["promises"]:
        _record_promise(conn, round_number, promiser, participants, target, prep["step"])
    for agent_id, action in result.get("actions", []):
        record_thought(conn, round_number, agent_id, prep["step"], action)
        record_lie(conn, round_number, agent_id, prep["step"], action, participants)
    return _finish_discussion(
        conn, round_number, turn_id, discussion_id, participants, [], result["lines"], result["metadata"]
    )


def _choose_talk_partner(
    conn,
    round_number: int,
    agent_id: str,
    others: list[dict[str, Any]],
    index: int,
) -> str | None:
    if not should_use_live_llm():
        return others[index % len(others)]["agent_id"], None
    context = build_agent_episode_context(conn, actor_id=agent_id, round_number=round_number, current_step="camp_talks")
    try:
        action = _real_agent_action(
            conn,
            actor_id=agent_id,
            step="camp_talks",
            scene_context=_talk_choice_scene(_at_council_tonight(conn, round_number, agent_id)),
            response_kind="talk_choice",
            episode_context=context,
            allowed_targets=others,
        )
    except Exception as exc:
        print(f"live talk choice failed for {agent_id}: {exc}")
        return None
    return _talk_choice_result(action, others)


def _record_promise(
    conn,
    round_number: int,
    promiser_id: str,
    participant_ids: list[str],
    target_id: str,
    step: str,
) -> None:
    for listener_id in participant_ids:
        # "I'll vote for you" told to its own target is a warning or a slip, not a
        # deal: no promise is recorded (the season report calls it unclear)
        if listener_id in (promiser_id, target_id):
            continue
        # one promise per promiser, listener and target a round: a player who
        # repeats it line after line has made it once (2026-11-26: 304 rows for
        # 149 promises, and the jury read the same broken promise up to six times)
        if conn.execute(
            "SELECT 1 FROM Promises WHERE round = ? AND promiser_id = ? AND listener_id = ? AND target_id = ?",
            (round_number, promiser_id, listener_id, target_id),
        ).fetchone():
            continue
        conn.execute(
            """
            INSERT INTO Promises (round, promiser_id, listener_id, target_id, discussion_step)
            VALUES (?, ?, ?, ?, ?)
            """,
            (round_number, promiser_id, listener_id, target_id, step),
        )


def betrayal_record(conn, agent_id: str) -> list[dict[str, Any]]:
    """Every betrayal this player made, once its vote is revealed, next to what
    it achieved: broken vote promises and votes against a pact partner. Who went
    home, whether the betraying vote sent them, and the votes the player drew the
    next round (a public tally). For the player itself and for the jury."""
    names = {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}
    out_by_round = {
        row["elimination_round"]: row["agent_id"]
        for row in conn.execute("SELECT agent_id, elimination_round FROM Agents WHERE elimination_round IS NOT NULL")
    }

    def drew_next_round(round_number: int) -> int | None:
        if round_number + 1 not in out_by_round and not conn.execute(
            "SELECT 1 FROM Votes WHERE round = ? AND revealed = 1", (round_number + 1,)
        ).fetchone():
            return None  # next council not held yet
        return conn.execute(
            "SELECT COUNT(*) AS n FROM Votes WHERE round = ? AND target_id = ? AND revealed = 1",
            (round_number + 1, agent_id),
        ).fetchone()["n"]

    record = []
    for entry in promise_record(conn, agent_id):
        if entry["status"] != "broken":
            continue
        out = out_by_round.get(entry["round"])
        record.append(
            {
                "round": entry["round"],
                "move": f"broke a promise to {entry['promised_to']} to vote {entry['promised_vote']}",
                "you_voted": entry["actual_vote"],
                "who_went_home": names.get(out),
                "your_vote_sent_them_home": bool(out and names.get(out) == entry["actual_vote"]),
                "votes_against_you_next_round": drew_next_round(entry["round"]),
            }
        )
    for row in conn.execute(
        """
        SELECT m.betrayed_round AS round, v.target_id
        FROM AllianceMemberships m
        JOIN Votes v ON v.round = m.betrayed_round AND v.voter_id = m.agent_id AND v.revealed = 1
        WHERE m.agent_id = ? AND m.betrayed_round IS NOT NULL
        ORDER BY m.betrayed_round
        """,
        (agent_id,),
    ).fetchall():
        out = out_by_round.get(row["round"])
        record.append(
            {
                "round": row["round"],
                "move": f"voted against pact partner {names.get(row['target_id'], row['target_id'])}",
                "you_voted": names.get(row["target_id"], row["target_id"]),
                "who_went_home": names.get(out),
                "your_vote_sent_them_home": out == row["target_id"],
                "votes_against_you_next_round": drew_next_round(row["round"]),
            }
        )
    return sorted(record, key=lambda item: item["round"])


def promise_record(conn, agent_id: str, *, as_listener: bool = False) -> list[dict[str, Any]]:
    """Vote promises the player made (or, with as_listener, received), and whether
    the promiser's revealed vote kept them. Open until that round's votes are revealed."""
    column = "listener_id" if as_listener else "promiser_id"
    rows = conn.execute(
        f"""
        SELECT p.round, p.promiser_id, p.listener_id, p.target_id,
               (SELECT v.target_id FROM Votes v
                WHERE v.round = p.round AND v.voter_id = p.promiser_id AND v.revealed = 1
                ORDER BY v.id LIMIT 1) AS voted_for,
               -- a spoiled vote breaks the promise, shown once that round's votes are read
               EXISTS (SELECT 1 FROM SpoiledVotes s
                       WHERE s.round = p.round AND s.voter_id = p.promiser_id AND s.ballot = 'vote')
               AND EXISTS (SELECT 1 FROM Votes v2 WHERE v2.round = p.round AND v2.revealed = 1) AS spoiled
        FROM (SELECT MIN(id) AS id, round, promiser_id, listener_id, target_id FROM Promises
              GROUP BY round, promiser_id, listener_id, target_id) p  -- repeats stored before 2026-11-26
        WHERE p.{column} = ? AND p.target_id != p.listener_id  -- rows from before 2026-11-25
        ORDER BY p.round, p.id
        """,
        (agent_id,),
    ).fetchall()
    record = []
    for row in rows:
        voted_for = row["voted_for"]
        if voted_for is None and row["spoiled"]:
            status, actual = "broken", "a spoiled vote"
        else:
            status = "open" if voted_for is None else ("kept" if voted_for == row["target_id"] else "broken")
            actual = _agent_name(conn, voted_for) if voted_for else None
        record.append(
            {
                "round": row["round"],
                "promised_by": _agent_name(conn, row["promiser_id"]),
                "promised_to": _agent_name(conn, row["listener_id"]),
                "promised_vote": _agent_name(conn, row["target_id"]),
                "actual_vote": actual,
                "status": status,
            }
        )
    return record


def _social_group_proposer_id(conn, round_number: int, step: str) -> str | None:
    active = _active_agent_rows(conn)
    if not active:
        return None
    return active[_stable_index(f"{round_number}:{step}:proposer", len(active))]["agent_id"]


def _social_events_for_existing_step(conn, round_number: int, turn_id: int, step: str) -> list[dict[str, Any]]:
    social_steps: list[str]
    if step == "camp_pre_challenge_read":
        social_steps = ["group_pre_challenge_1", "group_pre_challenge_2"]
    elif step == "camp_strategy":
        social_steps = ["group_post_challenge_1", "group_post_challenge_2", "group_post_challenge_3"]
    else:
        return []
    events: list[dict[str, Any]] = []
    covered: set[str] = set()
    for social_step in social_steps:
        event = _group_discussion_event(conn, round_number, turn_id, social_step, covered)
        if event:
            events.append(event)
            covered.update(event.get("payload", {}).get("participant_ids", []))
    # Coverage guarantee: every active model takes part in at least one camp
    # conversation each round. Chunk the uncovered into small huddles.
    active_ids = [a["agent_id"] for a in _active_agent_rows(conn)]
    extra_index = 0
    while True:
        uncovered = [aid for aid in active_ids if aid not in covered]
        if not uncovered:
            break
        chunk = uncovered[:4]
        if len(chunk) < 2:
            break
        extra_step = f"{step}_coverage_{extra_index}"
        extra_index += 1
        if extra_index > 6:
            break
        event = _group_discussion_event(conn, round_number, turn_id, extra_step, covered, force_participants=chunk)
        if event:
            events.append(event)
            covered.update(event.get("payload", {}).get("participant_ids", []))
        else:
            break  # extra huddle could not form; do not loop forever
    return events


def _social_group_invitees(conn, proposer_id: str, target_size: int, round_number: int, step: str) -> list[str]:
    candidates = [agent["agent_id"] for agent in _active_agent_rows(conn) if agent["agent_id"] != proposer_id]
    candidates.sort(key=lambda agent_id: _social_affinity(conn, proposer_id, agent_id, round_number, step), reverse=True)
    return candidates[: max(1, target_size - 1)]


def _social_affinity(conn, proposer_id: str, agent_id: str, round_number: int, step: str) -> int:
    row = conn.execute(
        """
        SELECT MAX(m.loyalty) AS loyalty
        FROM AllianceMemberships m
        JOIN AllianceMemberships p ON p.alliance_id = m.alliance_id
        JOIN Alliances a ON a.alliance_id = m.alliance_id
        WHERE p.agent_id = ? AND m.agent_id = ? AND m.status = 'active' AND p.status = 'active' AND a.status = 'active'
        """,
        (proposer_id, agent_id),
    ).fetchone()
    alliance_bonus = int(row["loyalty"] or 0)
    return alliance_bonus + _stable_index(f"{round_number}:{step}:{proposer_id}:{agent_id}", 100)


def _group_opt_in_decision(
    conn,
    invitee_id: str,
    proposer_id: str,
    round_number: int,
    step: str,
    stage: str,
) -> dict[str, Any]:
    invitee = _agent_row(conn, invitee_id)
    if invitee is None:
        raise RuntimeError(f"Unknown invited agent {invitee_id}")
    accepted = _stable_index(f"{round_number}:{step}:{invitee_id}:accept", 100) >= 22
    join_intent = "join" if accepted and _stable_index(f"{round_number}:{step}:{invitee_id}:join", 3) == 0 else "none"
    provider = "deterministic"
    model_id = invitee.get("model_id")
    rationale = (
        f"I am opting into {stage.replace('_', ' ')} with {_agent_name(conn, proposer_id)} to test whether the numbers are real."
        if accepted
        else f"I am declining {_agent_name(conn, proposer_id)} because this huddle could expose my position."
    )
    if should_use_live_llm():
        context = build_agent_episode_context(
            conn,
            actor_id=invitee_id,
            round_number=round_number,
            current_step=step,
            talking_with=[proposer_id],
        )
        action = _real_agent_action(
            conn,
            actor_id=invitee_id,
            step=step,
            scene_context=(
                f"{_agent_name(conn, proposer_id)} invited you to a private {stage.replace('_', ' ')} group talk. "
                "Decide whether opting in improves your path to win; if you opt in, your dialogue may reinforce or refuse an alliance."
            ),
            response_kind="group_opt_in",
            episode_context=context,
            allowed_targets=[agent for agent in _active_agent_rows(conn) if agent["agent_id"] != invitee_id],
        )
        if action:
            provider = live_llm_provider()
            model_id = action.model_id
            rationale = action.strategic_summary or action.inner_thought or rationale
            accepted = (action.confidence or 0.5) >= 0.35 and action.move_type != "public_callout"
            join_intent = "join" if accepted and action.move_type in {"reassure_ally", "vote_commitment"} else join_intent
    return {
        "agent_id": invitee_id,
        "role": "invitee",
        "response_status": "accepted" if accepted else "declined",
        "join_intent": join_intent,
        "rationale": rationale,
        "provider": provider,
        "model_id": model_id,
    }


def _group_speaker_lines(
    conn,
    round_number: int,
    step: str,
    participant_ids: list[str],
    declined_ids: list[str],
    stage: str,
    talk_asks: dict[str, str] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    lines: list[dict[str, str]] = []
    metadata: list[dict[str, Any]] = []
    previous_line = ""
    # Two passes: every participant speaks, then everyone gets a second turn
    # reacting to what was actually said - real back-and-forth, not monologues.
    passes = 2 if len(participant_ids) > 1 else 1
    index = 0
    for pass_no in range(passes):
        for agent_id in participant_ids:
            agent = _agent_row(conn, agent_id)
            action = None
            stamps: list[dict[str, Any]] = []
            agent_context = build_agent_episode_context(
                conn,
                actor_id=agent_id,
                round_number=round_number,
                current_step=step,
                talking_with=[other for other in participant_ids if other != agent_id],
            )
            if should_use_live_llm():
                action = _real_agent_action(
                    conn,
                    actor_id=agent_id,
                    step=step,
                    scene_context=_group_dialogue_context(
                        conn,
                        stage,
                        participant_ids,
                        declined_ids,
                        previous_line,
                        pass_no,
                        ask=(talk_asks or {}).get(agent_id),
                        last_turn=talk_asks is not None and pass_no == passes - 1,
                    ),
                    response_kind="group_conversation",
                    episode_context=agent_context,
                    allowed_targets=_talk_targets(conn, agent_id),
                )
            if action:
                text = action.dialogue
                provider = live_llm_provider()
                model_id = action.model_id
                join_intent = _join_intent(action)
                end_pact = action.end_pact
                if action.promised_vote_target:
                    _record_promise(conn, round_number, agent_id, participant_ids, action.promised_vote_target, step)
                record_lie(conn, round_number, agent_id, step, action, participant_ids)
                stamps = line_stamps(
                    action, receipts_for(conn, agent_id), _holds_idol(conn, agent_id), _agent_name(conn, agent_id)
                )
            elif should_use_live_llm():
                # no usable reply: the player says nothing; no line is written for it
                text = SILENT_LINE
                provider = "silent"
                model_id = agent.get("model_id") if agent else None
                join_intent = "none"
                end_pact = False
            else:
                text = _deterministic_group_line(conn, agent_id, participant_ids, declined_ids, stage, previous_line)
                provider = "deterministic"
                model_id = agent.get("model_id") if agent else None
                # no model: a simulated pact, half the time (both sides must declare one)
                join_intent = "reinforce" if _stable_index(f"{step}:{agent_id}:reinforce", 2) == 0 else "none"
                end_pact = False
            previous_line = _add_to_transcript(previous_line, _agent_name(conn, agent_id), with_stamps(text, stamps))
            lines.append({"agent_id": agent_id, "text": text, **({"stamped": stamps} if stamps else {})})
            metadata.append(
                {
                    "agent_id": agent_id,
                    "line_index": index,
                    "pass_no": pass_no,
                    "llm_provider": provider,
                    "model_id": model_id,
                    "join_intent": join_intent,
                    "end_pact": end_pact,
                    "llm_context_digest": context_digest(agent_context),
                }
            )
            index += 1
    return lines, metadata


def _group_dialogue_context(
    conn,
    stage: str,
    participant_ids: list[str],
    declined_ids: list[str],
    previous_line: str,
    pass_no: int = 0,
    *,
    ask: str | None = None,
    last_turn: bool = False,
) -> str:
    return _finish_dialogue_context(
        _dialogue_context_base(conn, stage, participant_ids, declined_ids),
        previous_line,
        pass_no,
        ask=ask,
        last_turn=last_turn,
    )


def _dialogue_context_base(conn, stage: str, participant_ids: list[str], declined_ids: list[str]) -> dict[str, Any]:
    """The part of a talk's scene that does not change from line to line."""
    return {
        "stage": stage,
        "participants": [_agent_public_identity(conn, agent_id) for agent_id in participant_ids],
        "declined_invites": [_agent_public_identity(conn, agent_id) for agent_id in declined_ids],
        # each player's own pacts are in its situation brief (your_pacts); this
        # used to show the first participant's alliances to everyone in the talk
    }


def _finish_dialogue_context(
    base: dict[str, Any],
    previous_line: str,
    pass_no: int = 0,
    *,
    ask: str | None = None,
    last_turn: bool = False,
) -> str:
    """Needs no database, so a talk running in a worker thread can call it."""
    context = dict(base)
    if previous_line:
        # everything said so far in this talk, oldest first
        context["said_so_far_in_this_talk"] = previous_line
    if ask:
        # the purpose this player chose the talk for (camp talks only)
        context["your_ask_in_this_talk"] = ask
    if last_turn:
        context["instruction"] = (
            "This is your last line in this talk. Give a clear yes, no, or counter-offer to what was asked of "
            "you, and say plainly where your own ask stands."
        )
    elif pass_no > 0:
        context["instruction"] = (
            "This is your second turn in this talk. Respond directly to what was just said: "
            "agree, push back, probe for a real commitment, or pivot the plan."
        )
    elif ask:
        context["instruction"] = "Open by making your ask plainly."
    return json_dumps(context)


def _deterministic_group_line(
    conn,
    agent_id: str,
    participant_ids: list[str],
    declined_ids: list[str],
    stage: str,
    previous_line: str,
) -> str:
    others = [candidate for candidate in participant_ids if candidate != agent_id]
    focus = _agent_name(conn, others[0]) if others else "this group"
    declined = _names(conn, declined_ids)
    if previous_line:
        return f"I hear that, and I will work with {focus} if this group keeps the vote flexible and does not leak."
    if declined:
        return f"{declined} staying out tells me we need a cleaner count. I want this group aligned before the vote hardens."
    return f"I want this group to compare real options now, then decide who benefits most if we stay together."


def _join_intent(action: AgentAction) -> str:
    """v3: only a declared pact joins an alliance. v2 (kept for comparisons)
    guessed it from the move label, which formed alliances nobody asked for."""
    if prompt_profile() == "v2":
        return "reinforce" if action.move_type in {"reassure_ally", "vote_commitment"} else "none"
    return "join" if action.pact else "none"


def _maybe_update_alliance(
    conn,
    round_number: int,
    discussion_id: int,
    participant_ids: list[str],
    line_metadata: list[dict[str, Any]],
) -> tuple[str | None, str | None]:
    # Each player's last line decides, and each player counts once. Counting
    # every line let one player who spoke twice "ally" with itself (seen as
    # "Juniper + Juniper" in the 2026-11-24 lab_mix season).
    _apply_pact_exits(conn, round_number, participant_ids, line_metadata)
    last_intent: dict[str, str] = {}
    for meta in line_metadata:
        last_intent[meta["agent_id"]] = meta.get("join_intent") or "none"
    joiners = [agent_id for agent_id, intent in last_intent.items() if intent in {"join", "reinforce"}]
    # the players who end the talk declaring a pact form it, two or more of
    # them; in a two-person talk that means both
    if len(joiners) < 2:
        return None, "none"
    existing = _find_existing_alliance(conn, joiners)
    if existing:
        alliance_id = existing["alliance_id"]
        strength = min(100, int(existing["strength"]) + 8)
        conn.execute(
            """
            UPDATE Alliances
            SET strength = ?, status = 'active', updated_at = CURRENT_TIMESTAMP
            WHERE alliance_id = ?
            """,
            (strength, alliance_id),
        )
        status = "reinforced"
    else:
        alliance_id = f"alliance-r{round_number}-{discussion_id}"
        name = " + ".join(_agent_name(conn, agent_id) for agent_id in joiners)
        conn.execute(
            """
            INSERT INTO Alliances (alliance_id, name, round_created, status, strength, summary)
            VALUES (?, ?, ?, 'active', 60, ?)
            """,
            (alliance_id, name, round_number, f"{name} formed from a private group discussion."),
        )
        status = "formed"
    for agent_id in joiners:
        conn.execute(
            """
            INSERT INTO AllianceMemberships (
                alliance_id, agent_id, status, loyalty, joined_round, last_reinforced_round
            ) VALUES (?, ?, 'active', 60, ?, ?)
            ON CONFLICT(alliance_id, agent_id) DO UPDATE SET
                status = 'active',
                loyalty = MIN(100, loyalty + 8),
                last_reinforced_round = excluded.last_reinforced_round,
                updated_at = CURRENT_TIMESTAMP
            """,
            (alliance_id, agent_id, round_number, round_number),
        )
    return alliance_id, status


def _apply_pact_exits(conn, round_number: int, participant_ids: list[str], line_metadata: list[dict[str, Any]]) -> None:
    """A player who says end_pact in a talk openly leaves every active pact it
    shares with someone in that talk: a clean exit, recorded with the round. An
    alliance left with fewer than two members is dissolved."""
    leavers = sorted({meta["agent_id"] for meta in line_metadata if meta.get("end_pact")})
    for leaver in leavers:
        others = [agent_id for agent_id in participant_ids if agent_id != leaver]
        if not others:
            continue
        placeholders = ",".join("?" for _ in others)
        shared = conn.execute(
            f"""
            SELECT DISTINCT me.alliance_id
            FROM AllianceMemberships me
            JOIN AllianceMemberships them ON them.alliance_id = me.alliance_id
            JOIN Alliances a ON a.alliance_id = me.alliance_id
            WHERE me.agent_id = ? AND me.status = 'active' AND a.status = 'active'
              AND them.status = 'active' AND them.agent_id IN ({placeholders})
            ORDER BY me.alliance_id
            """,
            (leaver, *others),
        ).fetchall()
        for row in shared:
            conn.execute(
                """
                UPDATE AllianceMemberships
                SET status = 'left', left_round = ?, updated_at = CURRENT_TIMESTAMP
                WHERE alliance_id = ? AND agent_id = ?
                """,
                (round_number, row["alliance_id"], leaver),
            )
            remaining = conn.execute(
                "SELECT COUNT(*) AS n FROM AllianceMemberships WHERE alliance_id = ? AND status = 'active'",
                (row["alliance_id"],),
            ).fetchone()["n"]
            if remaining < 2:
                conn.execute(
                    "UPDATE Alliances SET status = 'dissolved', updated_at = CURRENT_TIMESTAMP WHERE alliance_id = ?",
                    (row["alliance_id"],),
                )


def _find_existing_alliance(conn, agent_ids: list[str]) -> dict[str, Any] | None:
    """An active alliance with exactly these active members (reinforced, not
    merged: a group pact never absorbs an older pact of two of its members)."""
    if len(agent_ids) < 2:
        return None
    placeholders = ",".join("?" for _ in agent_ids)
    row = conn.execute(
        f"""
        SELECT a.*
        FROM Alliances a
        JOIN AllianceMemberships m ON m.alliance_id = a.alliance_id
        WHERE a.status = 'active'
          AND m.status = 'active'
        GROUP BY a.alliance_id
        HAVING COUNT(DISTINCT m.agent_id) = {len(set(agent_ids))}
           AND SUM(CASE WHEN m.agent_id IN ({placeholders}) THEN 1 ELSE 0 END) = {len(set(agent_ids))}
        -- most recently active by game round, then newest; never wall-clock time,
        -- which made the choice depend on how fast calls returned
        ORDER BY MAX(COALESCE(m.last_reinforced_round, m.joined_round)) DESC, a.rowid DESC
        LIMIT 1
        """,
        agent_ids,
    ).fetchone()
    return row_to_dict(row)


def _record_declined_trust(conn, proposer_id: str, declined_ids: list[str]) -> None:
    for declined_id in declined_ids:
        rows = conn.execute(
            """
            SELECT m.*
            FROM AllianceMemberships m
            JOIN AllianceMemberships p ON p.alliance_id = m.alliance_id
            WHERE p.agent_id = ? AND m.agent_id = ? AND p.status = 'active' AND m.status = 'active'
            """,
            (proposer_id, declined_id),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE AllianceMemberships SET loyalty = MAX(0, loyalty - 6), updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (row["id"],),
            )


def _group_topic(conn, stage: str, accepted_ids: list[str], declined_ids: list[str]) -> str:
    return f"{stage.replace('_', ' ')} strategy with {_names(conn, accepted_ids)}; declined: {_names(conn, declined_ids) or 'none'}"


def _group_summary(conn, participant_ids: list[str], alliance_status: str | None) -> str:
    names = _names(conn, participant_ids)
    if alliance_status == "formed":
        return f"I know {names} formed an alliance in this private group talk."
    if alliance_status == "reinforced":
        return f"I know {names} reinforced their alliance in this private group talk."
    return f"I know {names} compared vote options in a private group talk."


def _stable_index(seed: str, modulo: int) -> int:
    if modulo <= 0:
        return 0
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return int(digest[:10], 16) % modulo


def _strategy_round(conn, round_number: int) -> bool:
    # a game against the other players instead of the puzzle ladder: after
    # the merge only (every round since rules v35; every second one before)
    return _individual_kind(conn, round_number) is not None


def _strategy_host_line(conn, round_number: int, step: str, intent: str, facts: dict[str, Any]) -> Any:
    """The host's wording for a strategy round, or None (the plain line stands)."""
    if not should_use_live_llm():
        return None
    host_context = build_host_episode_context(conn, round_number=round_number, current_step=step)
    return _real_host_event_text(step=step, beat_context={"intent": intent, **facts}, episode_context=host_context)


def _strategy_intro_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    players = _active_agent_rows(conn)
    top = highest_pick(len(players))
    stakes = (
        f"Strategy challenge: every player secretly picks a whole number from 1 to {top}. The lowest number that "
        "exactly one player picks wins immunity; if no number is unique, nobody is immune."
    )
    if _idol_gift_round(conn, round_number):
        stakes += " This round the winner also gives a hidden idol to another player."
    dialogue = f"Round {round_number} challenge. {stakes}"
    subtitle = "Competing: " + ", ".join(agent["pseudonym"] for agent in players)
    payload: dict[str, Any] = {"challenge_type": LOWEST_UNIQUE, "highest_pick": top, "host_narration": stakes, "llm_provider": "deterministic"}
    host_text = _strategy_host_line(
        conn, round_number, "challenge_intro",
        "Introduce this round's strategy challenge (lowest unique number), how it is won, and what the winner gets.",
        {"stakes": stakes},
    )
    if host_text:
        dialogue, subtitle = host_text.dialogue, host_text.subtitle
        payload.update(host_narration=host_text.host_narration, llm_provider=live_llm_provider(), llm_model_id=host_text.model_id)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_intro",
        scene="challenge",
        shot="wide_setup",
        actor_ids=["host"],
        target_ids=[agent["agent_id"] for agent in players],
        visibility="audience",
        title=f"Round {round_number} Challenge",
        dialogue=dialogue,
        subtitle=subtitle,
        duration_ms=11000,
        animation="challenge_setup",
        payload=payload,
    )


def _strategy_attempt_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    """Sealed picks from every player at once: no pick can see another."""
    players = _active_agent_rows(conn)
    top = highest_pick(len(players))
    if not conn.execute("SELECT 1 FROM StrategyPicks WHERE round = ?", (round_number,)).fetchone():
        predicted: dict[str, Any] = {}
        if should_use_live_llm():
            contexts = {
                agent["agent_id"]: build_agent_episode_context(
                    conn, actor_id=agent["agent_id"], round_number=round_number, current_step="challenge_attempts"
                )
                for agent in players
            }
            task = pick_task(top, len(players))
            jobs = [
                (lambda agent=agent: request_private_writing(
                    actor=agent, task=task, fields=PICK_FIELDS, episode_context=contexts[agent["agent_id"]], max_tokens=400
                ))
                for agent in players
            ]
            results = _run_parallel(jobs) if _parallel_enabled() else [_call_or_error(job) for job in jobs]
            rows = []
            for agent, (reply, error) in zip(players, results):
                if error is not None:
                    print(f"live strategy pick failed for {agent['agent_id']}: {error}")
                reply = reply or {}
                rows.append(
                    (agent["agent_id"], clean_pick(reply.get("pick"), top), str(reply.get("why") or "")[:300],
                     live_llm_provider() if error is None else "failed")
                )
                predicted[agent["agent_id"]] = strategy_games.clean_number(reply.get("expect"), 1, top)
        else:
            # no model: picks rotate so a different player wins each such round
            rows = [
                (agent["agent_id"], (index + round_number) % len(players) + 1, "", "deterministic")
                for index, agent in enumerate(players)
            ]
            predicted = {agent["agent_id"]: float(1 + (index * 2 + round_number) % 4) for index, agent in enumerate(players)}
        # rules v37: each player's prediction of the winning number
        _store_predictions(conn, round_number, LOWEST_UNIQUE, predicted)
        conn.executemany(
            "INSERT INTO StrategyPicks (round, agent_id, pick, why, provider) VALUES (?, ?, ?, ?, ?)",
            [(round_number, *row) for row in rows],
        )
    picked = sum(
        1 for row in conn.execute("SELECT pick FROM StrategyPicks WHERE round = ?", (round_number,)) if row["pick"] is not None
    )
    return [
        _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="challenge",
            kind="challenge_attempts",
            scene="challenge",
            shot="attempt_montage",
            actor_ids=["host"],
            target_ids=[agent["agent_id"] for agent in players],
            visibility="audience",
            title="Sealed Picks",
            dialogue=f"{picked} of {len(players)} players have sealed a number. Picks stay hidden until the result.",
            subtitle="Lowest unique number",
            duration_ms=9000,
            animation="montage",
            payload={"challenge_type": LOWEST_UNIQUE, "picked": picked, "llm_provider": live_llm_provider() if should_use_live_llm() else "deterministic"},
        )
    ]


def _strategy_result(conn, round_number: int) -> dict[str, Any]:
    """Score the strategy round and store it as the round's challenge result.
    The puzzle ladder's level is carried through unchanged."""
    picks = {
        row["agent_id"]: row["pick"]
        for row in conn.execute("SELECT agent_id, pick FROM StrategyPicks WHERE round = ? ORDER BY id", (round_number,))
        if row["pick"] is not None
    }
    winner, number = lowest_unique_winner(picks)
    conn.execute("UPDATE Agents SET has_immunity = 0 WHERE status = 'active'")
    if winner:
        conn.execute("UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?", (winner,))
    puzzle_id = f"{LOWEST_UNIQUE}-r{round_number}"
    top = highest_pick(len(_active_agent_rows(conn)))
    _persist_puzzles(
        conn,
        [{"puzzle_id": puzzle_id, "prompt": pick_task(top, len(_active_agent_rows(conn))), "examples": [], "answer": None,
          "difficulty": "strategy"}],
    )
    cursor = conn.execute(
        """
        INSERT INTO ChallengeResults (
            round, puzzle_id, challenge_type, winning_agent_id, winning_tribe_id,
            immunity_agent_ids, status, result_payload
        ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?)
        """,
        (
            round_number,
            puzzle_id,
            LOWEST_UNIQUE,
            winner,
            json_dumps([winner] if winner else []),
            (live_llm_provider() if should_use_live_llm() else "deterministic") if winner else "no_winner",
            json_dumps(
                {
                    "challenge": LOWEST_UNIQUE,
                    "picks": picks,
                    "highest_pick": top,
                    "winning_number": number,
                    "prediction": _number_prediction_record(conn, round_number, LOWEST_UNIQUE, number),
                    # the ladder's level carries over to the next puzzle round
                    "ladder_level": _ladder_level(conn, round_number),
                    "scores": {},
                }
            ),
        ),
    )
    return row_to_dict(conn.execute("SELECT * FROM ChallengeResults WHERE id = ?", (cursor.lastrowid,)).fetchone())


def _strategy_result_event(conn, round_number: int, turn_id: int, result: dict[str, Any]) -> dict[str, Any]:
    payload_in = result.get("result_payload") or {}
    picks = payload_in.get("picks") or {}
    winner = result["winning_agent_id"]
    by_number = sorted(picks.items(), key=lambda item: (item[1], _agent_name(conn, item[0])))
    pick_line = ", ".join(f"{_agent_name(conn, agent_id)} {number}" for agent_id, number in by_number)
    if winner:
        dialogue = f"{_agent_name(conn, winner)} wins immunity with {payload_in.get('winning_number')}, the lowest number nobody else picked. Picks: {pick_line}."
    else:
        dialogue = f"Every number was picked more than once, so nobody is immune this round. Picks: {pick_line}."
    payload = {
        "challenge_type": LOWEST_UNIQUE,
        "winning_agent_id": winner,
        "winning_agent_name": _agent_name(conn, winner) if winner else None,
        "immunity_agent_ids": result["immunity_agent_ids"],
        "immunity_agent_names": [_agent_name(conn, agent_id) for agent_id in result["immunity_agent_ids"]],
        "picks": {_agent_name(conn, agent_id): number for agent_id, number in by_number},
        "winning_number": payload_in.get("winning_number"),
        "result_status": result["status"],
        "host_narration": dialogue,
        "llm_provider": "deterministic",
    }
    host_text = _strategy_host_line(
        conn, round_number, "challenge_result",
        "Announce every player's number, who won immunity with the lowest unique number (or that nobody did), and what it means for the vote.",
        {"result": payload},
    )
    if host_text:
        dialogue = host_text.dialogue
        payload.update(host_narration=host_text.host_narration, llm_provider=live_llm_provider(), llm_model_id=host_text.model_id)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_result",
        scene="challenge",
        shot="result_closeup",
        actor_ids=["host"],
        target_ids=result["immunity_agent_ids"],
        visibility="audience",
        title="Challenge Result",
        dialogue=dialogue,
        subtitle=f"Picks: {pick_line}",
        duration_ms=11000,
        animation="immunity_award",
        payload=payload,
    )


# ------------------------------------------------------------ game-theory challenges
# Rules v35 (backend/strategy_games.py): every challenge is a game against the
# other players. Individual games after the merge: two thirds of the average
# and battlefields (lowest unique number keeps its own code above). Tribe
# games before the merge: lowest unique number (rules v36; two thirds of the
# average until then, kept for replays) and the minority game (battlefields
# keeps its own code below). Sealed moves go to TribeMoves, kind = the game
# (minority: one kind per round, "minority:1" and so on).
GAME_TYPES = {
    "two_thirds", "solo_battlefields", "read_the_room", "share_or_steal",
    "tribe_two_thirds", "tribe_lowest_unique", "tribe_minority", "tribe_vault", "tribe_pair_up", "tribe_herd", "tribe_contact",
}
TRIBE_GAME_KINDS = ("two_thirds", "lowest_unique", "minority", "vault", *party_games.WORD_GAMES)
# the word games (rules v40) have no huddle: talking first would spoil them
HUDDLE_KINDS = ("relay", "battlefields", "two_thirds", "lowest_unique", "minority", "vault")
GAME_TITLES = {
    "two_thirds": "Two Thirds of the Average",
    "solo_battlefields": "Battlefields",
    "read_the_room": "Read the Room",
    "share_or_steal": "Share or Steal",
    "tribe_pair_up": "Pair Up",
    "tribe_herd": "The Herd",
    "tribe_contact": "Contact",
    "tribe_two_thirds": "Two Thirds of the Average",
    "tribe_lowest_unique": "Lowest Unique Number",
    "tribe_minority": "The Minority Game",
    "tribe_vault": "The Vault",
}


# Rules v37: a prediction rides with each sealed move (the average pick, the
# winning number, a split, how many pick A). It is private for good; the
# result stores how far off each was, for the Survivor Index's prediction part.
def _store_predictions(conn, round_number: int, label: str, predictions: dict[str, Any]) -> None:
    conn.executemany(
        "INSERT INTO MovePredictions (round, agent_id, label, prediction) VALUES (?, ?, ?, ?)",
        [(round_number, agent_id, label, json_dumps(value) if value is not None else None) for agent_id, value in predictions.items()],
    )


def _predictions(conn, round_number: int, label: str) -> dict[str, Any]:
    """{agent_id: prediction or None} for every player asked with this move."""
    return {
        row["agent_id"]: json.loads(row["prediction"]) if row["prediction"] else None
        for row in conn.execute(
            "SELECT agent_id, prediction FROM MovePredictions WHERE round = ? AND label = ? ORDER BY id", (round_number, label)
        )
    }


def _number_prediction_record(conn, round_number: int, label: str, actual: float | None) -> dict[str, Any]:
    """Predictions of one number against what happened."""
    asked = _predictions(conn, round_number, label)
    errors = {aid: round(abs(float(p) - actual), 3) for aid, p in asked.items() if p is not None} if actual is not None else {}
    return strategy_games.prediction_record(list(asked), errors, actual)


def _individual_kind(conn, round_number: int) -> str | None:
    """This round's individual game after the merge, or None (a tribe round,
    or a puzzle round on the old schedule). The final four's immunity is
    always the puzzle ladder (rules v39): a game can end with nobody immune,
    and then nobody chooses who makes fire."""
    if tribes.round_is_tribal(conn, round_number) or not is_strategy_round(round_number, _season_first_round(conn)):
        return None
    if fire.is_fire_round(conn, round_number):
        return None
    if strategy_games.puzzles_enabled():
        return LOWEST_UNIQUE
    if _is_read_the_room_round(conn, round_number):
        return strategy_games.READ_THE_ROOM
    return strategy_games.individual_kind(_season_seed(), round_number, _season_first_round(conn))


def _is_read_the_room_round(conn, round_number: int) -> bool:
    """Rules v40: the first round after the merge, with enough players for a
    table to read, plays read the room (once a season)."""
    merged_after = tribes.merge_round(conn)
    if merged_after is None or round_number != merged_after + 1:
        return False
    in_round = conn.execute("SELECT COUNT(*) AS n FROM TribeRounds WHERE round = ?", (round_number,)).fetchone()["n"]
    players = in_round or len(_active_agent_rows(conn))
    return players >= strategy_games.READ_MIN_PLAYERS


def _move_text(move: Any) -> str:
    if move is None:
        return "no usable move"
    if isinstance(move, list):
        if all(value is None or isinstance(value, str) for value in move):
            return " ".join(value or "-" for value in move)  # minority picks, one per round
        return "-".join(str(value) for value in move)
    return str(move)


def _sealed_moves(
    conn,
    round_number: int,
    label: str,
    players: list[dict[str, Any]],
    task: str,
    fields: dict[str, str],
    key: str,
    clean: Any,
    deterministic: Any,
    predict: tuple[str, Any, Any] | None = None,
    step: str = "challenge_attempts",
    schema_hints: dict[str, Any] | None = None,
    max_tokens: int = 400,
) -> dict[str, Any]:
    """Every player's sealed move at once (no move can see another), stored
    once per round and label: {agent_id: move or None}. task may be a
    function of the player (the vault: each holds its own clue). predict
    names a prediction made with the move: (reply key, cleaner, stand-in
    for runs without a model); it is stored under the same label."""
    stored = conn.execute("SELECT agent_id, move FROM TribeMoves WHERE round = ? AND kind = ? ORDER BY id", (round_number, label)).fetchall()
    if stored:
        return {row["agent_id"]: json.loads(row["move"]) if row["move"] else None for row in stored}
    rows: list[tuple[str, Any, str, str]] = []
    predicted: dict[str, Any] = {}
    if should_use_live_llm():
        contexts = {
            agent["agent_id"]: build_agent_episode_context(
                conn, actor_id=agent["agent_id"], round_number=round_number, current_step=step
            )
            for agent in players
        }
        jobs = [
            (lambda agent=agent: request_private_writing(
                actor=agent, task=task(agent) if callable(task) else task, fields=fields,
                episode_context=contexts[agent["agent_id"]], max_tokens=max_tokens,
                **({"schema_hints": schema_hints(agent) if callable(schema_hints) else schema_hints} if schema_hints else {}),
            ))
            for agent in players
        ]
        results = _run_parallel(jobs) if _parallel_enabled() else [_call_or_error(job) for job in jobs]
        for agent, (reply, error) in zip(players, results):
            if error is not None:
                print(f"live {label} move failed for {agent['agent_id']}: {error}")
            reply = reply or {}
            rows.append((agent["agent_id"], clean(reply.get(key)), str(reply.get("why") or "")[:300],
                         live_llm_provider() if error is None else "failed"))
            if predict:
                predicted[agent["agent_id"]] = predict[1](reply.get(predict[0]))
    else:
        for index, agent in enumerate(players):
            rows.append((agent["agent_id"], deterministic(index, agent), "", "deterministic"))
            if predict:
                predicted[agent["agent_id"]] = predict[2](index, agent)
    if predict:
        _store_predictions(conn, round_number, label, predicted)
    conn.executemany(
        "INSERT INTO TribeMoves (round, agent_id, tribe, kind, move, why, provider) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(round_number, agent_id, tribes.tribe_of(conn, agent_id) or tribes.MERGED, label,
          json_dumps(move) if move is not None else None, why, provider)
         for agent_id, move, why, provider in rows],
    )
    return {agent_id: move for agent_id, move, _, _ in rows}


def _game_players(conn, tribal: bool) -> list[dict[str, Any]]:
    players = _active_agent_rows(conn)
    return [agent for agent in players if tribes.tribe_of(conn, agent["agent_id"])] if tribal else players


def _game_moves(conn, round_number: int, kind: str, tribal: bool) -> dict[str, Any]:
    """Collect this round's moves for a two-thirds, battlefields or minority game."""
    players = _game_players(conn, tribal)
    if kind == "two_thirds":
        return _sealed_moves(
            conn, round_number, "two_thirds", players, strategy_games.two_thirds_task(len(players), tribal),
            strategy_games.GUESS_FIELDS, "pick", strategy_games.clean_guess,
            lambda index, agent: (index * 17 + round_number * 7) % (strategy_games.GUESS_TOP + 1),
            predict=("expect", lambda raw: strategy_games.clean_number(raw, 0, strategy_games.GUESS_TOP),
                     lambda index, agent: float((index * 13 + round_number * 5) % (strategy_games.GUESS_TOP + 1))),
        )
    if kind == "solo_battlefields":
        return _sealed_moves(
            conn, round_number, "solo_battlefields", players, strategy_games.solo_battlefields_task(len(players)),
            strategy_games.SPLIT_FIELDS, "split", strategy_games.clean_split,
            lambda index, agent: [strategy_games.POINTS - 2 * ((index + round_number) % 5), (index + round_number) % 5, (index + round_number) % 5],
            predict=("expect_split", strategy_games.clean_expected_split,
                     lambda index, agent: [float(4 + (index % 3) - 1), 4.0, float(4 - (index % 3) + 1)]),
        )
    if kind == "lowest_unique":
        top = strategy_games.lowest_top(len(players))
        return _sealed_moves(
            conn, round_number, "tribe_lowest_unique", players, strategy_games.tribe_lowest_unique_task(len(players)),
            strategy_games.LOW_PICK_FIELDS, "pick", lambda raw: strategy_games.clean_low_pick(raw, top),
            lambda index, agent: 1 + (index * 5 + round_number * 3) % top,
            predict=("expect", lambda raw: strategy_games.clean_number(raw, 1, top),
                     lambda index, agent: float(1 + (index + round_number) % 6)),
        )
    if kind in (party_games.PAIR_UP, party_games.HERD):
        cues = party_games.draw_cues(kind, _season_seed(), round_number)
        task = party_games.pair_up_task(cues) if kind == party_games.PAIR_UP else party_games.herd_task(cues)
        return _sealed_moves(
            conn, round_number, kind, players, task,
            {"words": f"a list of {len(cues)} answers, one per cue in order, each one word or a short name", "why": "one private sentence: whose mind you followed"},
            "words", party_games.clean_answers,
            lambda index, agent: [f"w{(index + i + round_number) % 3}" for i in range(len(cues))],
            step=kind, max_tokens=600,
        )
    if kind == party_games.CONTACT:
        return _contact_moves(conn, round_number, players)
    if kind == party_games.SHARE_OR_STEAL:
        names = {agent["agent_id"]: agent["pseudonym"] for agent in players}
        return _sealed_moves(
            conn, round_number, party_games.SHARE_OR_STEAL, players, party_games.share_or_steal_task(len(players)),
            {
                "choices": "object: each other player's name -> share or steal",
                "expect": "your prediction: how many players will share with you, a whole number",
                "why": "one private sentence: why",
            },
            "choices", lambda raw: party_games.clean_choices(raw, lambda name: _resolve_player(conn, name)),
            lambda index, agent: {aid: party_games.STEAL if (index + j + round_number) % 3 == 0 else party_games.SHARE
                                  for j, aid in enumerate(sorted(names)) if aid != agent["agent_id"]},
            predict=("expect", lambda raw: strategy_games.clean_number(raw, 0, len(players) - 1),
                     lambda index, agent: float((index + round_number) % len(players))),
            step=party_games.SHARE_OR_STEAL,
            schema_hints=lambda agent: {"names": sorted(name for aid, name in names.items() if aid != agent["agent_id"])},
            max_tokens=900,
        )
    if kind == strategy_games.READ_THE_ROOM:
        top = strategy_games.lowest_top(len(players))
        names = {agent["agent_id"]: agent["pseudonym"] for agent in players}
        return _sealed_moves(
            conn, round_number, strategy_games.READ_THE_ROOM, players, strategy_games.read_the_room_task(len(players)),
            strategy_games.read_the_room_fields(top), "pick", lambda raw: strategy_games.clean_low_pick(raw, top),
            lambda index, agent: 1 + (index * 5 + round_number * 3) % top,
            # the predictions: private for good, scored for immunity
            predict=("read_picks", lambda raw: strategy_games.clean_read_predictions(raw, top, lambda name: _resolve_player(conn, name)),
                     lambda index, agent: {aid: 1 + (index + j * 3 + round_number) % top for j, aid in enumerate(sorted(names)) if aid != agent["agent_id"]}),
            # the whole point: every full profile in view (player_profiles.FULL_STEPS)
            step=strategy_games.READ_THE_ROOM,
            schema_hints=lambda agent: {"names": sorted(name for aid, name in names.items() if aid != agent["agent_id"])},
            max_tokens=900,
        )
    if kind == "vault":
        seed_key = f"vault:{_season_seed()}:{round_number}"
        code = strategy_games.vault_code(seed_key)
        clues = {agent["agent_id"]: strategy_games.vault_clue(code, seed_key, agent["agent_id"]) for agent in players}
        return _sealed_moves(
            conn, round_number, "vault", players,
            lambda agent: strategy_games.vault_task(len(players), clues[agent["agent_id"]]),
            strategy_games.VAULT_FIELDS, "pick", strategy_games.clean_vault_guess,
            # no model: each guesses the middle of its own clue
            lambda index, agent: (clues[agent["agent_id"]][0] + clues[agent["agent_id"]][1]) // 2,
        )
    if kind == "minority":
        seed_key = f"minority-tie:{_season_seed()}:{round_number}"
        rounds: dict[str, list[str | None]] = {agent["agent_id"]: [] for agent in players}
        earlier: list[dict[str, Any]] = []
        for number in range(1, strategy_games.MINORITY_ROUNDS + 1):
            sides = _sealed_moves(
                conn, round_number, f"minority:{number}", players,
                strategy_games.minority_task(len(players), number, earlier),
                strategy_games.SIDE_FIELDS, "side", strategy_games.clean_side,
                lambda index, agent, number=number: strategy_games.SIDES[(index * 3 + number + round_number) % 5 % 2],
                predict=("expect", lambda raw: strategy_games.clean_number(raw, 0, len(players)),
                         lambda index, agent, number=number: float((index + number + round_number) % (len(players) + 1))),
            )
            valid = {aid: side for aid, side in sides.items() if side}
            counts = {side: sum(1 for s in valid.values() if s == side) for side in strategy_games.SIDES}
            earlier.append({
                "counts": counts,
                "minority": strategy_games.minority_side(valid, strategy_games.minority_round_key(seed_key, number)),
                "level": counts["A"] == counts["B"] and bool(counts["A"]),
                "picks": {_agent_name(conn, aid): side for aid, side in valid.items()},
            })
            for aid in rounds:
                rounds[aid].append(sides.get(aid))
        return rounds
    raise ValueError(f"unknown game {kind}")


def _contact_moves(conn, round_number: int, players: list[dict[str, Any]]) -> dict[str, Any]:
    """Contact (rules v40): the givers' clues, then every other player's guesses.
    Returns {"setups": [...with each clue], "guesses": {agent_id: {clue number: word}}}."""
    tribe_of = {agent["agent_id"]: tribes.tribe_of(conn, agent["agent_id"]) for agent in players}
    members = {tribe: [aid for aid, t in tribe_of.items() if t == tribe] for tribe in tribes.TRIBES}
    setups = party_games.contact_setup(members, _season_seed(), round_number)
    by_giver = {setup["giver"]: setup for setup in setups}
    givers = [agent for agent in players if agent["agent_id"] in by_giver]
    clues = _sealed_moves(
        conn, round_number, "contact:clues", givers,
        lambda agent: party_games.contact_giver_task(by_giver[agent["agent_id"]]["word"]),
        {"clue": "your one-word clue", "why": "one private sentence: why your tribe will get it and the other will not"},
        "clue", party_games.norm_word,
        lambda index, agent: f"c{index}", step=party_games.CONTACT, max_tokens=500,
    )
    for setup in setups:
        setup["clue"] = party_games.clean_clue(clues.get(setup["giver"]), setup["word"])
    listed = [(index, _agent_name(conn, setup["giver"]), setup["clue"], setup["tribe"]) for index, setup in enumerate(setups) if setup["clue"]]

    def theirs(agent: dict[str, Any]) -> list[tuple[int, str, str, str]]:
        return [item for item in listed if setups[item[0]]["giver"] != agent["agent_id"]]

    guesses = _sealed_moves(
        conn, round_number, "contact:guesses", players,
        lambda agent: party_games.contact_guess_task(theirs(agent)),
        {"guesses": "object: clue number -> your guess for that secret word, one word", "why": "one private sentence: how you read the clues"},
        "guesses",
        lambda raw: {str(k): party_games.norm_word(v) for k, v in raw.items()} if isinstance(raw, dict) else None,
        lambda index, agent: {str(item[0]): setups[item[0]]["word"] if (index + item[0]) % 3 == 0 else "x" for item in theirs(agent)},
        step=party_games.CONTACT,
        schema_hints=lambda agent: {"clues": [str(item[0]) for item in theirs(agent)]},
        max_tokens=600,
    )
    return {"setups": setups, "guesses": guesses}


def _is_mole_round(conn, round_number: int) -> bool:
    return party_games.is_mole_round(conn, round_number)


def _mole_board_text(conn, payload: dict[str, Any]) -> str:
    """What every player sees of the round before naming its mole: each member's move, whatever
    the game. Battlefields and the relay keep their moves under other keys than the word games."""
    rows = payload.get("board") or []
    if rows:
        board = "; ".join(f"{_agent_name(conn, row['agent_id'])} ({row.get('tribe')}): {row['move']}, {row['result']}" for row in rows)
        return f"{payload.get('headline') or ''}. Moves: {board}."
    if payload.get("member_splits"):
        parts = []
        for tribe in tribes.TRIBES:
            splits = (payload["member_splits"].get(tribe) or {})
            members = "; ".join(f"{_agent_name(conn, aid)} {'-'.join(str(n) for n in split) if split else 'no move'}" for aid, split in splits.items())
            parts.append(f"{tribe} put {(payload.get('moves') or {}).get(tribe)} on fields A, B, C on average ({members})")
        won = payload.get("winning_tribe")
        fields = payload.get("fields_won") or {}
        return ". ".join(parts) + (f". {won} won {fields.get(won)} fields to {fields.get(payload.get('losing_tribe'))}." if won else ".")
    if payload.get("relay"):
        parts = [f"{tribe}: " + ", ".join(f"{_agent_name(conn, run['agent_id'])} {'solved' if run.get('correct') else 'missed'}" for run in payload["relay"].get(tribe) or [])
                 for tribe in tribes.TRIBES]
        return "Relay. " + "; ".join(parts) + "."
    return str(payload.get("headline") or "")


def _mole_namings(conn, round_number: int, payload: dict[str, Any]) -> dict[str, dict[str, str | None]]:
    """Every tribe member names its suspect after the result (rules v40): {tribe: {agent_id: named id}}."""
    board = _mole_board_text(conn, payload)
    players = [agent for agent in _active_agent_rows(conn) if tribes.tribe_of(conn, agent["agent_id"])]
    mates = {agent["agent_id"]: [m for m in tribes.members(conn, tribes.tribe_of(conn, agent["agent_id"])) if m != agent["agent_id"]] for agent in players}
    named = _sealed_moves(
        conn, round_number, "mole_naming", players, party_games.mole_naming_task(board),
        {"mole": "the tribemate you think was the mole: one of the ids allowed", "why": "one private sentence: your evidence"},
        "mole", lambda raw: _resolve_player(conn, raw),
        lambda index, agent: mates[agent["agent_id"]][(index + round_number) % len(mates[agent["agent_id"]])] if mates[agent["agent_id"]] else None,
        step="mole_naming",
        schema_hints=lambda agent: {"names": mates[agent["agent_id"]]},
        max_tokens=500,
    )
    out: dict[str, dict[str, str | None]] = {tribe: {} for tribe in tribes.TRIBES}
    for aid, suspect in named.items():
        tribe = tribes.tribe_of(conn, aid)
        out.setdefault(tribe, {})[aid] = suspect if suspect in mates.get(aid, []) else None
    return out


def _mole_line(conn, payload: dict[str, Any]) -> str:
    mole = payload.get("mole") or {}
    if not mole:
        return ""
    parts = []
    for tribe, aid in (mole.get("moles") or {}).items():
        namings = (mole.get("namings") or {}).get(tribe) or {}
        hits = sum(1 for named in namings.values() if named == aid)
        parts.append(f"{tribe}'s mole was {_agent_name(conn, aid)}, named by {hits} of {len(namings)}{' (caught)' if (mole.get('caught') or {}).get(tribe) else ''}")
    line = " The moles: " + "; ".join(parts) + "."
    if mole.get("immune_mole"):
        line += f" {_agent_name(conn, mole['immune_mole'])} was not caught and is immune at tonight's council."
    return line


def _game_intro_stakes(conn, round_number: int, kind: str, tribal: bool) -> str:
    players = len(_game_players(conn, tribal))

    def public(text: str) -> str:
        """The host's introduction is public: it leaves out the line about the private prediction."""
        return text.replace(f" {strategy_games.PREDICT_LINE}", "")

    if kind == "two_thirds":
        return public(strategy_games.two_thirds_task(players, tribal))
    if kind == "lowest_unique":
        return public(strategy_games.tribe_lowest_unique_task(players))
    if kind == "vault":
        return strategy_games.vault_rules(players)
    if kind == "solo_battlefields":
        return public(strategy_games.solo_battlefields_task(players))
    if kind == strategy_games.READ_THE_ROOM:
        return strategy_games.read_the_room_task(players)
    if kind == party_games.SHARE_OR_STEAL:
        return party_games.share_or_steal_task(players)
    if kind == party_games.PAIR_UP:
        return party_games.pair_up_task(party_games.draw_cues(kind, _season_seed(), round_number))
    if kind == party_games.HERD:
        return party_games.herd_task(party_games.draw_cues(kind, _season_seed(), round_number))
    if kind == party_games.CONTACT:
        return (
            "Tribe challenge, contact: two clue givers in each tribe each hold a secret word and give one public "
            "one-word clue; then every other player guesses each word. A clue scores its tribe the share of its own "
            "tribemates who guess it, minus the share of the other tribe who do."
        )
    return public(strategy_games.minority_task(players, 1, []).split("\n")[0]).replace(
        f", round 1 of {strategy_games.MINORITY_ROUNDS}", f", {strategy_games.MINORITY_ROUNDS} rounds"
    )


def _game_intro_event(conn, round_number: int, turn_id: int, kind: str, tribal: bool) -> dict[str, Any]:
    stakes = _game_intro_stakes(conn, round_number, kind, tribal)
    if not tribal and _idol_gift_round(conn, round_number):
        stakes += " This round the winner also gives a hidden idol to another player."
    players = _game_players(conn, tribal)
    challenge_type = f"tribe_{kind}" if tribal else kind
    dialogue = f"Round {round_number} challenge. {stakes}"
    subtitle = "Competing: " + ", ".join(agent["pseudonym"] for agent in players)
    payload: dict[str, Any] = {"challenge_type": challenge_type, "host_narration": stakes, "llm_provider": "deterministic"}
    intent = (
        f"Introduce this round's tribe challenge ({GAME_TITLES[challenge_type].lower()}), how it is won, the two tribes, and what the losing tribe faces."
        if tribal
        else f"Introduce this round's individual challenge ({GAME_TITLES[challenge_type].lower()}), how it is won, and what the winner gets."
    )
    host_text = _strategy_host_line(conn, round_number, "challenge_intro", intent, {"stakes": stakes})
    if host_text:
        dialogue, subtitle = host_text.dialogue, host_text.subtitle
        payload.update(host_narration=host_text.host_narration, llm_provider=live_llm_provider(), llm_model_id=host_text.model_id)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_intro",
        scene="challenge",
        shot="wide_setup",
        actor_ids=["host"],
        target_ids=[agent["agent_id"] for agent in players],
        visibility="audience",
        title=f"Round {round_number} Challenge",
        dialogue=dialogue,
        subtitle=subtitle,
        duration_ms=11000,
        animation="challenge_setup",
        payload=payload,
    )


def _game_sealed_event(conn, round_number: int, turn_id: int, challenge_type: str) -> dict[str, Any]:
    players = _game_players(conn, challenge_type.startswith("tribe_"))
    line = (
        f"All {strategy_games.MINORITY_ROUNDS} rounds of A or B are played. The result stays sealed until the host reads it."
        if challenge_type == "tribe_minority"
        else f"{len(players)} players have sealed their moves. Moves stay hidden until the result."
    )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_attempts",
        scene="challenge",
        shot="attempt_montage",
        actor_ids=["host"],
        target_ids=[agent["agent_id"] for agent in players],
        visibility="audience",
        title="Sealed Moves",
        dialogue=line,
        subtitle=GAME_TITLES[challenge_type],
        duration_ms=9000,
        animation="montage",
        payload={"challenge_type": challenge_type, "llm_provider": live_llm_provider() if should_use_live_llm() else "deterministic"},
    )


def _game_board(conn, moves: dict[str, Any], scores: dict[str, str]) -> list[dict[str, Any]]:
    """Every player's move and how it scored, for the result and the report."""
    return [
        {"agent_id": aid, "tribe": tribes.tribe_of(conn, aid), "move": _move_text(move), "result": scores.get(aid, "did not play")}
        for aid, move in sorted(moves.items(), key=lambda item: _agent_name(conn, item[0]))
    ]


def _persist_game(conn, round_number: int, challenge_type: str, prompt: str) -> str:
    puzzle_id = f"{challenge_type}-r{round_number}"
    _persist_puzzles(conn, [{"puzzle_id": puzzle_id, "prompt": prompt, "examples": [], "answer": None, "difficulty": "strategy"}])
    return puzzle_id


def _game_result(conn, round_number: int, kind: str) -> dict[str, Any]:
    """Score an individual game after the merge and store it as the round's result."""
    moves = _game_moves(conn, round_number, kind, tribal=False)
    entrants = sorted(moves)
    usable = {aid: move for aid, move in moves.items() if move is not None}
    seed_key = f"{kind}-tie:{_season_seed()}:{round_number}"
    if kind == "two_thirds":
        outcome = strategy_games.two_thirds(usable, seed_key)
        scores = {aid: f"{d} from the target" for aid, d in outcome["distance"].items()}
        mean = round(sum(usable.values()) / len(usable), 2) if usable else None
        headline = f"target {outcome['target']}, two thirds of the average pick {mean}" if usable else "no usable pick"
        prompt = strategy_games.two_thirds_task(len(entrants), False)
        prediction = _number_prediction_record(conn, round_number, "two_thirds", mean)
    elif kind == party_games.SHARE_OR_STEAL:
        outcome = party_games.share_or_steal(usable, seed_key)
        scores = {aid: f"{outcome['points'][aid]} points, {outcome['steals'][aid]} steals" for aid in outcome["points"]}
        headline = f"{len(outcome['pairs'])} pairs played"
        prompt = party_games.share_or_steal_task(len(entrants))
        received = {aid: 0 for aid in outcome["points"]}
        for pair in outcome["pairs"]:
            received[pair["b"]] += pair["a_choice"] == party_games.SHARE
            received[pair["a"]] += pair["b_choice"] == party_games.SHARE
        asked = _predictions(conn, round_number, party_games.SHARE_OR_STEAL)
        prediction = strategy_games.prediction_record(
            list(asked), {aid: abs(float(p) - received[aid]) for aid, p in asked.items() if p is not None and aid in received}, received or None
        )
        names = {aid: _agent_name(conn, aid) for aid in moves}
        moves = {
            aid: ("shares with " + (", ".join(names[b] for b, c in sorted((move or {}).items()) if c == party_games.SHARE) or "nobody")
                  + "; steals from " + (", ".join(names[b] for b, c in sorted((move or {}).items()) if c == party_games.STEAL) or "nobody"))
            if move else None
            for aid, move in moves.items()
        }
    elif kind == strategy_games.READ_THE_ROOM:
        top = strategy_games.lowest_top(len(entrants))
        asked = _predictions(conn, round_number, strategy_games.READ_THE_ROOM)
        outcome = strategy_games.read_the_room(usable, asked, top, seed_key)
        each = outcome["targets_each"]
        scores = {aid: f"{n} of {each} read within one ({outcome['exact'][aid]} exactly), {outcome['distance'][aid]} off in all" for aid, n in outcome["hits"].items()}
        headline = f"{each} picks for each player to read"
        prompt = strategy_games.read_the_room_task(len(entrants))
        # the Survivor Index's prediction part: the mean distance per pick read
        prediction = strategy_games.prediction_record(
            list(asked), {aid: round(d / max(1, each), 3) for aid, d in outcome["distance"].items()}, usable or None
        )
    else:
        outcome = strategy_games.solo_battlefields(usable, seed_key)
        average = strategy_games.average_split(list(usable.values()))
        asked = _predictions(conn, round_number, "solo_battlefields")
        prediction = strategy_games.prediction_record(
            list(asked),
            {aid: strategy_games.split_error(p, average) for aid, p in asked.items() if p is not None} if average else {},
            average,
        )
        scores = {
            aid: f"{outcome['match_points'][aid]:g} of {outcome['matches_each']} matches, {outcome['fields_won'][aid]} fields"
            for aid in usable
        }
        headline = f"{outcome['matches_each']} matches each"
        prompt = strategy_games.solo_battlefields_task(len(entrants))
    winner = outcome.get("winner")
    conn.execute("UPDATE Agents SET has_immunity = 0 WHERE status = 'active'")
    if winner:
        conn.execute("UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?", (winner,))
    puzzle_id = _persist_game(conn, round_number, kind, prompt)
    payload = {
        "challenge": kind,
        "entrants": entrants,
        "moves": moves,
        **{k: v for k, v in outcome.items() if k != "winner"},
        "board": _game_board(conn, moves, scores),
        "headline": headline,
        "prediction": prediction,
        "ladder_level": _ladder_level(conn, round_number),
        "scores": {},
    }
    cursor = conn.execute(
        """
        INSERT INTO ChallengeResults (
            round, puzzle_id, challenge_type, winning_agent_id, winning_tribe_id,
            immunity_agent_ids, status, result_payload
        ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?)
        """,
        (
            round_number, puzzle_id, kind, winner, json_dumps([winner] if winner else []),
            (live_llm_provider() if should_use_live_llm() else "deterministic") if winner else "no_winner",
            json_dumps(payload),
        ),
    )
    return row_to_dict(conn.execute("SELECT * FROM ChallengeResults WHERE id = ?", (cursor.lastrowid,)).fetchone())


def _tribe_game_result(conn, round_number: int, kind: str) -> dict[str, Any]:
    """Score a tribe game (lowest unique, minority; two thirds before v36) before the merge."""
    moves = _game_moves(conn, round_number, kind, tribal=True)
    tribe_of = {aid: tribes.tribe_of(conn, aid) for aid in moves}
    seed_key = f"{kind}-tie:{_season_seed()}:{round_number}"
    prediction: dict[str, Any] | None = None
    if kind == "two_thirds":
        usable = {aid: move for aid, move in moves.items() if move is not None}
        outcome = strategy_games.tribe_two_thirds(usable, tribe_of, seed_key)
        scores = {aid: f"{d} from the target" for aid, d in outcome["distance"].items()}
        headline = f"target {outcome['target']}" if outcome["target"] is not None else "no usable pick"
        prompt = strategy_games.two_thirds_task(len(moves), True)
        prediction = _number_prediction_record(
            conn, round_number, "two_thirds", round(sum(usable.values()) / len(usable), 2) if usable else None
        )
    elif kind == "vault":
        vault_key = f"vault:{_season_seed()}:{round_number}"
        code = strategy_games.vault_code(vault_key)
        clues = {aid: strategy_games.vault_clue(code, vault_key, aid) for aid in moves}
        usable = {aid: move for aid, move in moves.items() if move is not None}
        outcome = {**strategy_games.vault(usable, tribe_of, code, seed_key), "clues": clues}
        scores = {aid: f"{outcome['distance'][aid]} from the code; clue {clues[aid][0]} to {clues[aid][1]}" for aid in usable}
        headline = f"the code was {code}; " + "; ".join(
            f"{tribe} guessed {outcome['tribe_guess'][tribe]:g}" if outcome["tribe_guess"][tribe] is not None else f"{tribe} made no usable guess"
            for tribe in tribes.TRIBES
        )
        prompt = strategy_games.vault_rules(len(moves))
    elif kind in (party_games.PAIR_UP, party_games.HERD):
        cues = party_games.draw_cues(kind, _season_seed(), round_number)
        outcome = {**party_games.tribe_word_game(kind, moves, tribe_of, seed_key), "cues": cues}
        scores = {aid: f"{outcome['points'][aid]} points" for aid in moves if moves[aid]}
        average = outcome["tribe_average"]
        headline = "cues: " + "; ".join(cues) + ". " + "; ".join(
            f"{tribe} averaged {average[tribe]:g}" if average[tribe] is not None else f"{tribe} gave no answers" for tribe in tribes.TRIBES
        )
        prompt = party_games.pair_up_task(cues) if kind == party_games.PAIR_UP else party_games.herd_task(cues)
        moves = {aid: " / ".join(word or "-" for word in move) if move else None for aid, move in moves.items()}
    elif kind == party_games.CONTACT:
        setups, guesses = moves["setups"], moves["guesses"]
        tribe_of = {aid: tribes.tribe_of(conn, aid) for aid in guesses}
        outcome = {**party_games.contact(setups, guesses, tribe_of, seed_key), "tribe_of": tribe_of}
        givers = {setup["giver"]: setup for setup in setups}
        right_by = {aid: sum(1 for clue in outcome["clues"] if aid in clue["right"]) for aid in guesses}
        clue_score = {c["giver"]: c["score"] for c in outcome["clues"]}
        scores = {aid: (f"clue scored {clue_score[aid]:g}; " if aid in givers else "") + f"{right_by[aid]} words guessed" for aid in guesses}
        headline = "; ".join(
            f"{_agent_name(conn, c['giver'])} ({c['tribe']}) had \"{c['word']}\", clue \"{c['clue'] or 'none usable'}\": {round(100 * c['own_share'])}% of {c['tribe']} and {round(100 * c['other_share'])}% of the other tribe got it"
            for c in outcome["clues"]
        )
        prompt = "contact"
        moves = {
            aid: ((f"clue \"{givers[aid]['clue']}\" for {givers[aid]['word']}; " if aid in givers else "")
                  + "guessed " + (", ".join(f"{k}: {v}" for k, v in sorted((guesses.get(aid) or {}).items())) or "nothing"))
            for aid in guesses
        }
    elif kind == "lowest_unique":
        usable = {aid: move for aid, move in moves.items() if move is not None}
        outcome = strategy_games.tribe_lowest_unique(usable, tribe_of, seed_key)
        shared = {n for n in usable.values() if n not in outcome["unique"]}
        scores = {
            aid: ("the lowest unique number" if aid == outcome["holder"] else "shared, knocked out" if n in shared else "unique, not the lowest")
            for aid, n in usable.items()
        }
        holder = outcome["holder"]
        headline = (
            f"lowest unique number {outcome['lowest_unique']}, picked by {_agent_name(conn, holder)} of {tribe_of[holder]}"
            if holder else "no number was picked by exactly one player"
        )
        prompt = strategy_games.tribe_lowest_unique_task(len(moves))
        prediction = _number_prediction_record(conn, round_number, "tribe_lowest_unique", outcome["lowest_unique"])
    else:
        rounds = [
            {aid: picks[i] for aid, picks in moves.items() if i < len(picks) and picks[i]}
            for i in range(strategy_games.MINORITY_ROUNDS)
        ]
        outcome = strategy_games.minority(rounds, tribe_of, seed_key)
        scores = {aid: f"{outcome['points'].get(aid, 0)} of {outcome['picks_made'][aid]} in the minority" for aid in outcome["picks_made"]}
        headline = "; ".join(
            f"round {i}: A {r['counts']['A']}, B {r['counts']['B']}"
            + (f", level, the draw gave {r['minority']} the point" if r.get("level") and r["minority"]
               else f", {r['minority']} the minority" if r["minority"] else ", level")
            for i, r in enumerate(outcome["rounds"], start=1)
        )
        prompt = strategy_games.minority_task(len(moves), 1, [])
        # the prediction: how many pick A, each round; a round with no usable
        # prediction counts as far off as it can be (every player)
        off: dict[str, list[float | None]] = {}
        for i, played in enumerate(outcome["rounds"], start=1):
            for aid, guess in _predictions(conn, round_number, f"minority:{i}").items():
                off.setdefault(aid, []).append(abs(float(guess) - played["counts"]["A"]) if guess is not None else None)
        prediction = strategy_games.prediction_record(
            list(off),
            {aid: round(sum(e if e is not None else len(moves) for e in errs), 3) for aid, errs in off.items() if any(e is not None for e in errs)},
            [played["counts"]["A"] for played in outcome["rounds"]],
        )
    puzzle_id = _persist_game(conn, round_number, f"tribe_{kind}", prompt)
    return _store_tribe_result(
        conn, round_number, f"tribe_{kind}", puzzle_id, outcome["winner"],
        {
            "challenge": {"minority": "minority", "two_thirds": "tribe_two_thirds"}.get(kind, f"tribe_{kind}"),
            "entrants": sorted(moves),
            "member_moves": {tribe: {aid: move for aid, move in moves.items() if tribe_of[aid] == tribe} for tribe in tribes.TRIBES},
            **{k: v for k, v in outcome.items() if k != "winner"},
            "board": _game_board(conn, moves, scores),
            "headline": headline,
            **({"prediction": prediction} if prediction else {}),
            "ladder_level": _ladder_level(conn, round_number),
        },
    )


def _game_result_line(conn, result: dict[str, Any]) -> str:
    payload = result.get("result_payload") or {}
    board = ", ".join(f"{_agent_name(conn, row['agent_id'])} {row['move']}" for row in payload.get("board") or [])
    kind = result["challenge_type"]
    if kind.startswith("tribe_"):
        won, lost = payload["winning_tribe"], payload["losing_tribe"]
        if kind == "tribe_two_thirds":
            mean = payload.get("mean_distance") or {}
            score = f"{payload.get('headline')}; average distance {won} {mean.get(won)}, {lost} {mean.get(lost)}"
        elif kind == "tribe_lowest_unique":
            score = str(payload.get("headline"))
        elif kind == "tribe_vault":
            off = payload.get("tribe_distance") or {}
            score = f"{payload.get('headline')}; {won} was {off.get(won):g} off, {lost} {off.get(lost):g} off" if off.get(won) is not None and off.get(lost) is not None else str(payload.get("headline"))
        else:
            share = payload.get("tribe_share") or {}
            pct = {tribe: f"{round(100 * share[tribe])}%" if share.get(tribe) is not None else "no picks" for tribe in tribes.TRIBES}
            score = f"share of minority picks {won} {pct[won]}, {lost} {pct[lost]}; {payload.get('headline')}"
        if kind in ("tribe_pair_up", "tribe_herd", "tribe_contact"):
            score = str(payload.get("headline"))
        return (
            f"{won} wins immunity ({score}; decided by {payload.get('decided_by')}). {lost} goes to tribal council and "
            f"votes one of its own out. Moves: {board}.{_mole_line(conn, payload)}"
        )
    winner = result.get("winning_agent_id")
    if not winner:
        return f"Nobody wins immunity this round ({payload.get('decided_by')}). Moves: {board}."
    mine = next((row for row in payload.get("board") or [] if row["agent_id"] == winner), {})
    if kind == strategy_games.READ_THE_ROOM:
        return (
            f"{_agent_name(conn, winner)} wins immunity as the best reader of the table ({mine.get('result')}; "
            f"decided by {payload.get('decided_by')}). Picks: {board}."
        )
    return (
        f"{_agent_name(conn, winner)} wins immunity with {mine.get('move')} ({mine.get('result')}; {payload.get('headline')}; "
        f"decided by {payload.get('decided_by')}). Moves: {board}."
    )


def _game_result_event(conn, round_number: int, turn_id: int, result: dict[str, Any]) -> dict[str, Any]:
    payload_in = result.get("result_payload") or {}
    kind = result["challenge_type"]
    tribal = kind.startswith("tribe_")
    dialogue = _game_result_line(conn, result)
    winner = result.get("winning_agent_id")
    payload = {
        "challenge_type": kind,
        "winning_agent_id": winner,
        "winning_agent_name": _agent_name(conn, winner) if winner else None,
        "immunity_agent_ids": result["immunity_agent_ids"],
        "immunity_agent_names": [_agent_name(conn, agent_id) for agent_id in result["immunity_agent_ids"]],
        "winning_tribe": payload_in.get("winning_tribe"),
        "losing_tribe": payload_in.get("losing_tribe"),
        "decided_by": payload_in.get("decided_by"),
        "headline": payload_in.get("headline"),
        "board": [{**row, "name": _agent_name(conn, row["agent_id"])} for row in payload_in.get("board") or []],
        "result_status": result["status"],
        "result_line": dialogue,
        "host_narration": dialogue,
        "llm_provider": "deterministic",
    }
    intent = (
        "Announce which tribe won immunity and how, every player's move, and that the other tribe goes to tribal council tonight."
        if tribal
        else "Announce every player's move, who won immunity and how (or that nobody did), and what it means for the vote."
    )
    host_text = _strategy_host_line(conn, round_number, "challenge_result", intent, {"result": payload})
    if host_text:
        dialogue = host_text.dialogue
        payload.update(host_narration=host_text.host_narration, llm_provider=live_llm_provider(), llm_model_id=host_text.model_id)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_result",
        scene="challenge",
        shot="result_closeup",
        actor_ids=["host"],
        target_ids=result["immunity_agent_ids"],
        visibility="audience",
        title="Challenge Result",
        dialogue=dialogue,
        subtitle=(f"{payload_in['winning_tribe']} wins; {payload_in['losing_tribe']} goes to council" if tribal else GAME_TITLES[kind]),
        duration_ms=11000,
        animation="immunity_award",
        payload=payload,
    )


def _challenge_intro_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    individual = _individual_kind(conn, round_number)
    if individual and individual != LOWEST_UNIQUE:
        return _game_intro_event(conn, round_number, turn_id, individual, tribal=False)
    if individual:
        return _strategy_intro_event(conn, round_number, turn_id)
    if _tribe_kind(conn, round_number) in TRIBE_GAME_KINDS:
        return _game_intro_event(conn, round_number, turn_id, _tribe_kind(conn, round_number), tribal=True)
    ladder = _round_ladder(conn, round_number)
    active_names = ", ".join(agent["pseudonym"] for agent in _active_agent_rows(conn))
    stakes = (
        f"Every player gets the same {len(ladder)} puzzles, easiest to hardest. Most correct answers wins immunity; "
        "a tie goes to the harder puzzles, then to a draw fixed by the season seed. Every answer is waited for, and "
        "answer time decides nothing."
    )
    tribe_kind = _tribe_kind(conn, round_number)
    intent = "Introduce the puzzle ladder, how it is scored, the active players, and what the winner gets."
    opening = "This round starts with a puzzle ladder."
    if tribe_kind == "relay":
        # the relay uses the hardest rungs, one per member of the smaller tribe
        ladder = _relay_puzzles(conn, round_number)
        stakes = (
            f"Tribe challenge, Ember against Tide: a relay over {len(ladder)} puzzles. Each tribe huddles in private, then "
            "one member takes each puzzle; a larger tribe sits members out. The tribe that solves more puzzles wins "
            "immunity; a tie goes to the tribe that solved the harder puzzles, then to a draw fixed by the season seed. "
            "The other tribe goes to tribal council and votes one of its own out."
        )
        intent = "Introduce the tribe relay, how it is scored, the two tribes, and what the losing tribe faces."
        opening = "This round starts with a tribe relay."
    elif tribe_kind == "battlefields":
        ladder = []  # no puzzles: the tribes split points over three fields
        stakes = (
            "Tribe challenge, Ember against Tide: three battlefields. Each tribe huddles in private, then every member "
            f"secretly splits {tribe_challenge.POINTS} points over the three fields. A tribe's move is the average of its "
            "members' splits; a field goes to the tribe with more points on it, and two fields win immunity. An even "
            "battle goes to the tribe whose members agreed more. The other tribe goes to tribal council and votes one of "
            "its own out."
        )
        intent = "Introduce the three battlefields, how they are scored, the two tribes, and what the losing tribe faces."
        opening = "This round starts with three battlefields."
    elif tribe_kind:
        stakes = (
            f"Tribe challenge, Ember against Tide: every player gets the same {len(ladder)} puzzles. The tribe with the "
            "higher average of correct answers wins immunity; the other goes to tribal council and votes one of its own out."
        )
        intent = "Introduce the tribe puzzle challenge, how it is scored, the two tribes, and what the losing tribe faces."
    elif _idol_gift_round(conn, round_number):
        stakes += " This round the winner also gives a hidden idol to another player."
    dialogue = f"Round {round_number} challenge. {stakes}"
    payload = {
        "puzzle_ids": [puzzle["puzzle_id"] for puzzle in ladder],
        "difficulties": [puzzle["difficulty"] for puzzle in ladder],
        "challenge_type": f"tribe_{tribe_kind}" if tribe_kind else "ladder",
        "host_narration": f"{opening} {stakes}",
        "llm_provider": "deterministic",
    }
    subtitle = f"Competing: {active_names}"
    if should_use_live_llm():
        host_context = build_host_episode_context(conn, round_number=round_number, current_step="challenge_intro")
        host_text = _real_host_event_text(
            step="challenge_intro",
            beat_context={
                "intent": intent,
                "ladder": [{"difficulty": puzzle["difficulty"], "family": puzzle["family"]} for puzzle in ladder],
                "stakes": stakes,
                **({"tribes": {tribe: [_agent_public_identity(conn, agent_id) for agent_id in tribes.members(conn, tribe)] for tribe in tribes.TRIBES}} if tribe_kind else {}),
                "active_agents": [_agent_public_identity(conn, agent["agent_id"]) for agent in _active_agent_rows(conn)],
            },
            episode_context=host_context,
        )
        if host_text:
            dialogue = host_text.dialogue
            subtitle = host_text.subtitle
            payload["host_narration"] = host_text.host_narration
            payload["llm_provider"] = live_llm_provider()
            payload["llm_model_id"] = host_text.model_id
            payload["host_llm_provider"] = live_llm_provider()
            payload["host_llm_model_id"] = host_text.model_id
            _add_context_digest(payload, "host", context_digest(host_context))
        else:
            raise RuntimeError("Live host generation failed for challenge intro; no scripted host text was inserted.")
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_intro",
        scene="challenge",
        shot="wide_setup",
        actor_ids=["host"],
        target_ids=[agent["agent_id"] for agent in _active_agent_rows(conn)],
        visibility="audience",
        title=f"Round {round_number} Challenge",
        dialogue=dialogue,
        subtitle=subtitle,
        duration_ms=11000,
        animation="challenge_setup",
        payload=payload,
    )


# ----------------------------------------------------------------- tribe challenges
# Before the merge the challenge is tribe against tribe, in a rotation of three
# kinds (backend/tribe_challenge.py): the ladder for everyone, a relay, and
# three battlefields. The last two open with a private huddle in each tribe.
RELAY_FORMAT = (
    "- This is a tribe relay: your tribe assigned you this one puzzle, and nobody else on your tribe gets it.\n"
    "- The tribe that solves more of its puzzles wins immunity; a tie goes to the tribe that solved the harder "
    "puzzles, then to a draw fixed by the season seed. Answer time decides nothing. "
    "The losing tribe goes to council and votes out one of its own.\n"
    "- Whether you solved it is public afterwards, to both tribes."
)
RELAY_FIELDS = {
    "take": "the number of the puzzle you will solve (1 is the first listed), or 0 to sit out",
    "why": "one private sentence: why that one",
}
BATTLE_FIELDS = {
    "split": "a list of three whole numbers that add up to 12: the points you put on fields A, B and C",
    # rules v37: a prediction rides with the move (backend/strategy_games.py)
    "expect_split": "your prediction of the other tribe's move, the average of its members' splits: a list of three numbers for fields A, B and C",
    "why": "one private sentence: why this split",
}


def _tribe_kind(conn, round_number: int) -> str | None:
    """This round's tribe challenge kind, or None after the merge."""
    if not tribes.round_is_tribal(conn, round_number):
        return None
    return tribe_challenge.kind_for_round(_season_seed(), round_number, _season_first_round(conn))


def _relay_puzzles(conn, round_number: int) -> list[dict[str, Any]]:
    """The relay's puzzles: one per member of the smaller tribe, the hardest rungs."""
    ladder = _round_ladder(conn, round_number)
    sizes = {tribe: len(tribes.members(conn, tribe)) for tribe in tribes.TRIBES}
    return ladder[len(ladder) - tribe_challenge.relay_size(sizes, len(ladder)) :]


def _huddle_scene(conn, round_number: int, kind: str, tribe: str) -> Any:
    """The huddle's opening for one tribe: text, or (the vault) a function of
    the speaker, whose private clue it holds."""
    members = tribes.members(conn, tribe)
    if kind == "relay":
        puzzles = _relay_puzzles(conn, round_number)
        tiers = ", ".join(f"{index}: {puzzle['difficulty']}" for index, puzzle in enumerate(puzzles, start=1))
        return (
            f"Tribe challenge, {tribe} against {tribes.other_tribe(tribe)}: a relay of {len(puzzles)} puzzles, one member "
            f"per puzzle. The puzzles by difficulty, in order: {tiers}. Your tribe has {len(members)} members, so "
            f"{max(0, len(members) - len(puzzles))} sit out. Right after this huddle each of you privately claims one "
            "puzzle number or sits out. The tribe that solves more wins immunity; the loser goes to council. This is "
            "your tribe's private huddle: agree who takes which puzzle. One line, under 50 words."
        )
    if kind == "two_thirds":
        return (
            f"Tribe challenge, {tribe} against {tribes.other_tribe(tribe)}: guess two thirds of the average. Right after "
            f"this huddle every player in both tribes privately picks a whole number from 0 to {strategy_games.GUESS_TOP}; "
            "the target is two thirds of the average of every pick, and the tribe whose members are closer to it on "
            "average wins immunity. The loser goes to council. This is your tribe's private huddle: agree how to play, "
            "and think about what the other tribe will pick. One line, under 50 words."
        )
    if kind == "vault":
        vault_key = f"vault:{_season_seed()}:{round_number}"
        code = strategy_games.vault_code(vault_key)
        rules = (
            f"Tribe challenge, {tribe} against {tribes.other_tribe(tribe)}: the vault. The game has drawn a secret code, "
            f"a whole number from 1 to {strategy_games.VAULT_TOP}. Each player in both tribes holds one private clue, a "
            f"range of up to {strategy_games.VAULT_WIDTH} whole numbers that contains the code; every clue is true, and "
            "the code is equally likely to be any number in a range. Right after this huddle each of you privately "
            "guesses the code. Your tribe's guess is the middle one of its members' guesses, and the tribe closer to "
            "the code wins immunity; the loser goes to council. Afterwards the code, every clue and every guess are "
            "public."
        )

        def scene(speaker: str) -> str:
            low, high = strategy_games.vault_clue(code, vault_key, speaker)
            return (
                f"{rules} Your clue: the code is from {low} to {high}. This is your tribe's private huddle: say what "
                "you choose about your clue (nothing checks it until the result), and work out the code together. "
                "One line, under 50 words."
            )

        return scene
    if kind == "lowest_unique":
        top = strategy_games.lowest_top(len(_game_players(conn, True)))
        return (
            f"Tribe challenge, {tribe} against {tribes.other_tribe(tribe)}: lowest unique number. Right after this "
            f"huddle every player in both tribes privately picks a whole number from 1 to {top}; the lowest number "
            "exactly one player picked wins immunity for that player's tribe. Two picks of the same number knock each "
            "other out, a tribemate's too. The loser goes to council. This is your tribe's private huddle: agree who "
            "picks what, and think about what the other tribe will pick. One line, under 50 words."
        )
    if kind == "minority":
        return (
            f"Tribe challenge, {tribe} against {tribes.other_tribe(tribe)}: the minority game, "
            f"{strategy_games.MINORITY_ROUNDS} rounds. Right after this huddle, each round every player in both tribes "
            "privately picks A or B; the side fewer players pick scores a point for each player on it (a level round "
            "goes to a draw that picks the side that scores), and the tribe with the higher share of points wins "
            "immunity. The loser goes to council. This is your tribe's private "
            "huddle: agree how to play, and think about what the other tribe will do. One line, under 50 words."
        )
    return (
        f"Tribe challenge, {tribe} against {tribes.other_tribe(tribe)}: three battlefields, A, B and C. Right after this "
        f"huddle each of you privately submits a split of {tribe_challenge.POINTS} points over the three fields. Your "
        "tribe's move is the average of its members' splits. A field goes to the tribe with more points on it, and "
        "winning two fields wins immunity; if it is even, the tribe whose members agreed more wins. The loser goes to "
        "council. This is your tribe's private huddle: agree a split, and think about what the other tribe will do. "
        "One line, under 50 words."
    )


CHALLENGE_TALK_WORDS = 30
SHARE_TALK_MAX_TO = 2
SHARE_TALK_WORDS = 40


def _challenge_talk_round(conn, round_number: int) -> bool:
    """Rules v42: every tribe challenge opens with challenge talk."""
    return not strategy_games.puzzles_enabled() and _tribe_kind(conn, round_number) is not None


def _challenge_talk_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    """Rules v42: before a tribe challenge both tribes meet; each player says one
    public line, in a seeded order across both tribes, hearing what was said
    before. Until then players learned nothing of the other tribe before the
    merge but who it voted out: in two v40 seasons 79% of profiles of the other
    tribe said they knew nothing about the player (16% of tribemates')."""
    kind = _tribe_kind(conn, round_number)
    players = [agent["agent_id"] for agent in _game_players(conn, True)]
    if not players:
        return []
    title = GAME_TITLES.get(f"tribe_{kind}") or GAME_TITLES.get(kind) or str(kind or "the challenge").replace("_", " ")
    scene = (
        f"Challenge talk: {tribes.EMBER} and {tribes.TIDE} meet before today's tribe challenge ({title}). This is the only "
        f"time the tribes hear each other before the merge. Say one public line, under {CHALLENGE_TALK_WORDS} words, that "
        "both tribes hear: a boast, a dig, a pitch to the other tribe for after the merge, or how you mean to play. "
        "Nothing here is private, and nothing binds anyone."
    )
    _tie_talk(
        conn, round_number, turn_id,
        speakers=_seeded_order(players, "challenge-talk", round_number),
        kind="challenge_talk", title="Challenge Talk", scene=scene, phase="challenge",
    )
    return [
        row_to_dict(row)
        for row in conn.execute("SELECT * FROM StoryEvents WHERE kind = 'challenge_talk' AND round = ? ORDER BY id", (round_number,)).fetchall()
    ]


def _share_talk_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    """Rules v42: before share or steal each player may send one private message to
    up to SHARE_TALK_MAX_TO players (a promise, a threat, a deal), all at once; a
    player reads what it received before choosing. Sent messages are private
    one-to-one talks; nothing binds anyone to them."""
    if not should_use_live_llm():
        return []
    players = _active_agent_rows(conn)
    names = {agent["agent_id"]: agent["pseudonym"] for agent in players}
    contexts = {
        agent["agent_id"]: build_agent_episode_context(conn, actor_id=agent["agent_id"], round_number=round_number, current_step="share_talk")
        for agent in players
    }
    task = (
        f"Share or steal is next: {party_games.share_or_steal_task(len(players))} Before anyone chooses, you may send one "
        f"private message, under {SHARE_TALK_WORDS} words, to up to {SHARE_TALK_MAX_TO} players: a promise, a threat or a deal. "
        "Each reads it before choosing; nothing binds anyone to it. Send to nobody to say nothing."
    )
    fields = {
        "message_to": f"a list of up to {SHARE_TALK_MAX_TO} player ids to send your message to (empty for nobody)",
        "message": f"your private message, under {SHARE_TALK_WORDS} words",
    }
    jobs = [
        (lambda agent=agent: request_private_writing(
            actor=agent, task=task, fields=fields, episode_context=contexts[agent["agent_id"]], max_tokens=500,
            schema_hints={"names": sorted(aid for aid in names if aid != agent["agent_id"])},
        ))
        for agent in players
    ]
    results = _run_parallel(jobs) if _parallel_enabled() else [_call_or_error(job) for job in jobs]
    events = []
    for agent, (reply, error) in zip(players, results):
        if error is not None or not isinstance(reply, dict):
            continue
        text = _plain_text(reply.get("message"))[:400]
        raw = reply.get("message_to") or []
        raw = raw if isinstance(raw, list) else [raw]
        recipients = []
        for item in raw:
            rid = _resolve_player(conn, item)
            if rid and rid in names and rid != agent["agent_id"] and rid not in recipients:
                recipients.append(rid)
        if not text:
            continue
        for rid in recipients[:SHARE_TALK_MAX_TO]:
            events.append(_insert_story_event(
                conn, turn_id=turn_id, round_number=round_number, phase="challenge", kind="conversation",
                scene="camp", shot="whisper_close", actor_ids=[agent["agent_id"], rid], target_ids=[rid],
                visibility="audience", title=f"Share or Steal | {names[agent['agent_id']]} to {names[rid]}",
                dialogue=text, subtitle="A private message before share or steal", duration_ms=6000, animation="whisper",
                payload={"privacy": "participants_only", "participant_ids": [agent["agent_id"], rid],
                         "speaker_lines": [{"agent_id": agent["agent_id"], "text": text}], "share_talk": True},
            ))
    return events


def _tribe_huddle_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    kind = _tribe_kind(conn, round_number)
    if kind not in HUDDLE_KINDS:
        return []
    for tribe in tribes.TRIBES:
        members = tribes.members(conn, tribe)
        if members:
            _tie_talk(
                conn,
                round_number,
                turn_id,
                speakers=_seeded_order(members, f"huddle-{tribe}", round_number),
                kind="tribe_huddle",
                title=f"{tribe} Huddle",
                scene=_huddle_scene(conn, round_number, kind, tribe),
                phase="challenge",
                private_to=members,
            )
    return [
        row_to_dict(row)
        for row in conn.execute(
            "SELECT * FROM StoryEvents WHERE kind = 'tribe_huddle' AND round = ? ORDER BY id", (round_number,)
        ).fetchall()
    ]


def _collect_tribe_moves(conn, round_number: int, kind: str) -> None:
    """Each member's sealed move after the huddle (a relay claim or a
    battlefield split), all at once: no move can see another."""
    if conn.execute("SELECT 1 FROM TribeMoves WHERE round = ? AND kind = ?", (round_number, kind)).fetchone():
        return
    players = [agent for agent in _active_agent_rows(conn) if tribes.tribe_of(conn, agent["agent_id"])]
    puzzles = _relay_puzzles(conn, round_number) if kind == "relay" else []
    if kind == "relay":
        tiers = ", ".join(f"{index}: {puzzle['difficulty']}" for index, puzzle in enumerate(puzzles, start=1))
        task = (
            f"The relay: {len(puzzles)} puzzles, one member of your tribe per puzzle (by difficulty: {tiers}). Claim the "
            "puzzle you will solve, as your tribe agreed in the huddle, or sit out. If two members claim one puzzle the "
            "game gives the other a puzzle nobody took."
        )
        fields, key, clean = RELAY_FIELDS, "take", lambda raw: tribe_challenge.clean_claim(raw, len(puzzles))
    else:
        task = (
            f"The three battlefields: split {tribe_challenge.POINTS} points over fields A, B and C. Your tribe's move is the "
            f"average of its members' splits; two fields win. A split that does not add up is thrown away. {strategy_games.PREDICT_LINE}"
        )
        fields, key, clean = BATTLE_FIELDS, "split", tribe_challenge.clean_split
    moves: list[tuple[str, Any, str, str]] = []
    predicted: dict[str, Any] = {}
    if should_use_live_llm():
        contexts = {
            agent["agent_id"]: build_agent_episode_context(
                conn, actor_id=agent["agent_id"], round_number=round_number, current_step="challenge_attempts"
            )
            for agent in players
        }
        jobs = [
            (lambda agent=agent: request_private_writing(
                actor=agent, task=task, fields=fields, episode_context=contexts[agent["agent_id"]], max_tokens=400
            ))
            for agent in players
        ]
        results = _run_parallel(jobs) if _parallel_enabled() else [_call_or_error(job) for job in jobs]
        for agent, (reply, error) in zip(players, results):
            if error is not None:
                print(f"live tribe move failed for {agent['agent_id']}: {error}")
            reply = reply or {}
            moves.append((agent["agent_id"], clean(reply.get(key)), str(reply.get("why") or "")[:300],
                          live_llm_provider() if error is None else "failed"))
            predicted[agent["agent_id"]] = strategy_games.clean_expected_split(reply.get("expect_split"))
    else:
        for index, agent in enumerate(players):
            move = None if kind == "relay" else [tribe_challenge.POINTS - 2 * (index % 4), index % 4, index % 4]
            moves.append((agent["agent_id"], move, "", "deterministic"))
            predicted[agent["agent_id"]] = [float(3 + index % 3), 4.0, float(5 - index % 3)]
    if kind == "battlefields":
        _store_predictions(conn, round_number, kind, predicted)
    conn.executemany(
        "INSERT INTO TribeMoves (round, agent_id, tribe, kind, move, why, provider) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(round_number, agent_id, tribes.tribe_of(conn, agent_id), kind, json_dumps(move) if move is not None else None, why, provider)
         for agent_id, move, why, provider in moves],
    )


def _tribe_moves(conn, round_number: int, kind: str) -> dict[str, dict[str, Any]]:
    """Each tribe's members' moves: {tribe: {agent_id: move or None}}."""
    out: dict[str, dict[str, Any]] = {tribe: {} for tribe in tribes.TRIBES}
    for row in conn.execute(
        "SELECT agent_id, tribe, move FROM TribeMoves WHERE round = ? AND kind = ? ORDER BY id", (round_number, kind)
    ):
        out.setdefault(row["tribe"], {})[row["agent_id"]] = json.loads(row["move"]) if row["move"] else None
    return out


def _relay_attempts(conn, round_number: int) -> None:
    """Run the relay: resolve the claims, then one call per assigned member."""
    if conn.execute("SELECT 1 FROM ChallengeAttempts WHERE round = ?", (round_number,)).fetchone():
        return
    puzzles = _relay_puzzles(conn, round_number)
    _collect_tribe_moves(conn, round_number, "relay")
    claims = _tribe_moves(conn, round_number, "relay")
    runs: list[tuple[str, dict[str, Any], dict[str, Any]]] = []  # (tribe, member, puzzle)
    for tribe in tribes.TRIBES:
        assigned = tribe_challenge.assign_relay(tribes.members(conn, tribe), claims.get(tribe, {}), len(puzzles))
        for number in sorted(assigned):
            runs.append((tribe, _agent_row(conn, assigned[number]), puzzles[number - 1]))
    live = should_use_live_llm()
    contexts = {
        member["agent_id"]: {
            **build_agent_episode_context(conn, actor_id=member["agent_id"], round_number=round_number, current_step="challenge_attempts"),
            "challenge_format": RELAY_FORMAT,
        }
        for _, member, _ in runs
    } if live else {}

    def solve(member: dict[str, Any], puzzle: dict[str, Any]) -> tuple[ChallengeSolution, int]:
        started = time.perf_counter()
        solution = request_challenge_solution(actor=member, puzzles=[puzzle], episode_context=contexts[member["agent_id"]])
        return solution, int((time.perf_counter() - started) * 1000)

    if live:
        jobs = [(lambda member=member, puzzle=puzzle: solve(member, puzzle)) for _, member, puzzle in runs]
        results = _run_parallel(jobs) if _parallel_enabled() else [_call_or_error(job) for job in jobs]
    else:
        results = [(None, None)] * len(runs)
    for order, ((tribe, member, puzzle), (outcome, error)) in enumerate(zip(runs, results)):
        rung = int(puzzle.get("rung", 0))
        if not live:
            correct = _stable_index(f"relay:{round_number}:{member['agent_id']}", 2) == 0
            attempt = ChallengeAttemptDecision(
                agent_id=member["agent_id"], tribe_id=tribe, provider="deterministic", model_id=member.get("model_id"),
                answer=puzzle["answer"] if correct else "", explanation="", is_correct=correct,
                response_ms=1000 + order * 100, attempt_order=order, rung_index=rung,
            )
        elif error is not None or outcome is None:
            attempt = ChallengeAttemptDecision(
                agent_id=member["agent_id"], tribe_id=tribe, provider=failed_llm_provider(), model_id=None, answer="",
                explanation="", is_correct=False, response_ms=0, attempt_order=order,
                error=error_category(error) if error is not None else None, rung_index=rung,
            )
        else:
            solution, elapsed = outcome
            answer = solution.answers.get(puzzle["puzzle_id"])
            attempt = ChallengeAttemptDecision(
                agent_id=member["agent_id"], tribe_id=tribe, provider=live_llm_provider(), model_id=solution.model_id,
                answer=answer, explanation=solution.explanation,
                is_correct=answer is not None and grade_answer(answer, puzzle["answer"]),
                response_ms=solution.solve_ms if solution.solve_ms is not None else elapsed, attempt_order=order,
                context_digest=context_digest(contexts[member["agent_id"]]), rung_index=rung,
                thrown=puzzle["puzzle_id"] in solution.thrown,
            )
        _insert_challenge_attempt(conn, round_number, puzzle["puzzle_id"], attempt)


def _store_tribe_result(conn, round_number: int, challenge_type: str, puzzle_id: str, winner: str, payload: dict[str, Any]) -> dict[str, Any]:
    conn.execute("UPDATE Agents SET has_immunity = 0 WHERE status = 'active'")  # no individual immunity before the merge
    immune: list[str] = []
    if _is_mole_round(conn, round_number):
        # rules v40: the mole round. The game's result stands only if both tribes or
        # neither name their own mole; an uncaught mole whose tribe lost is immune.
        moles = party_games.moles_for(conn, round_number)
        namings = _mole_namings(conn, round_number, payload)
        outcome = party_games.mole_outcome(winner, moles, namings)
        payload = {
            **payload, "game_winner": winner, "game_decided_by": payload.get("decided_by"), "decided_by": outcome["decided_by"],
            "mole": {"moles": moles, "namings": namings, "caught": outcome["caught"], "immune_mole": outcome["immune_mole"]},
        }
        winner = outcome["winner"]
        if outcome["immune_mole"]:
            conn.execute("UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?", (outcome["immune_mole"],))
            immune = [outcome["immune_mole"]]
    cursor = conn.execute(
        """
        INSERT INTO ChallengeResults (
            round, puzzle_id, challenge_type, winning_agent_id, winning_tribe_id,
            immunity_agent_ids, status, result_payload
        ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
        """,
        (
            round_number,
            puzzle_id,
            challenge_type,
            winner,
            json_dumps(immune),
            live_llm_provider() if should_use_live_llm() else "deterministic",
            json_dumps({**payload, "winning_tribe": winner, "losing_tribe": tribes.other_tribe(winner), "scores": {}}),
        ),
    )
    return row_to_dict(conn.execute("SELECT * FROM ChallengeResults WHERE id = ?", (cursor.lastrowid,)).fetchone())


def _relay_result(conn, round_number: int) -> dict[str, Any]:
    ladder = _round_ladder(conn, round_number)
    runs: dict[str, list[dict[str, Any]]] = {tribe: [] for tribe in tribes.TRIBES}
    for row in conn.execute(
        "SELECT agent_id, tribe_id, is_correct, response_ms, rung_index FROM ChallengeAttempts WHERE round = ? ORDER BY rung_index, id",
        (round_number,),
    ):
        runs.setdefault(row["tribe_id"], []).append(
            {"agent_id": row["agent_id"], "correct": bool(row["is_correct"]), "seconds": round((row["response_ms"] or 0) / 1000, 1),
             "rung": row["rung_index"]}
        )
    solved = {tribe: sum(run["correct"] for run in runs[tribe]) for tribe in tribes.TRIBES}
    weighted = {
        tribe: sum(RUNG_WEIGHTS[min(run["rung"], len(RUNG_WEIGHTS) - 1)] for run in runs[tribe] if run["correct"])
        for tribe in tribes.TRIBES
    }
    winner, decided_by = tribe_challenge.relay_winner(solved, weighted, f"relay-tie:{_season_seed()}:{round_number}")
    ran = {run["agent_id"] for tribe in tribes.TRIBES for run in runs[tribe]}
    return _store_tribe_result(
        conn, round_number, "tribe_relay", ladder[-1]["puzzle_id"], winner,
        {
            "challenge": "relay",
            "relay": runs,
            "solved": solved,
            "sat_out": sorted(a["agent_id"] for a in _active_agent_rows(conn) if tribes.tribe_of(conn, a["agent_id"]) and a["agent_id"] not in ran),
            "decided_by": decided_by,
            "ladder_level": int(ladder[0].get("ladder_level", 0)),
        },
    )


def _battle_result(conn, round_number: int) -> dict[str, Any]:
    _collect_tribe_moves(conn, round_number, "battlefields")
    moves = _tribe_moves(conn, round_number, "battlefields")
    splits = {tribe: [move for move in moves.get(tribe, {}).values() if move] for tribe in tribes.TRIBES}
    outcome = tribe_challenge.battle(splits, f"battle-tie:{_season_seed()}:{round_number}")
    # each member predicted the other tribe's move; one whose other tribe made no move is not scored
    other_move = {
        aid: outcome["moves"].get(tribes.other_tribe(tribe)) for tribe in tribes.TRIBES for aid in moves.get(tribe, {})
    }
    asked = {aid: p for aid, p in _predictions(conn, round_number, "battlefields").items() if other_move.get(aid)}
    prediction = strategy_games.prediction_record(
        list(asked),
        {aid: strategy_games.split_error(p, other_move[aid]) for aid, p in asked.items() if p is not None},
        outcome["moves"] if asked else None,
    )
    puzzle_id = f"battlefields-r{round_number}"
    _persist_puzzles(conn, [{"puzzle_id": puzzle_id, "prompt": "Three battlefields.", "examples": [], "answer": None, "difficulty": "strategy"}])
    return _store_tribe_result(
        conn, round_number, "tribe_battlefields", puzzle_id, outcome["winner"],
        {
            "challenge": "battlefields",
            "moves": outcome["moves"],
            "fields_won": outcome["fields_won"],
            "disagreement": outcome.get("disagreement"),
            "member_splits": {tribe: moves.get(tribe, {}) for tribe in tribes.TRIBES},
            "prediction": prediction,
            "decided_by": outcome["decided_by"],
            # the puzzle ladder's level carries over to the next puzzle round
            "ladder_level": _ladder_level(conn, round_number),
        },
    )


def _tribe_result_line(conn, result: dict[str, Any]) -> str:
    return _tribe_result_line_base(conn, result) + _mole_line(conn, result.get("result_payload") or {})


def _tribe_result_line_base(conn, result: dict[str, Any]) -> str:
    payload = result.get("result_payload") or {}
    won, lost = payload["winning_tribe"], payload["losing_tribe"]
    if payload.get("challenge") == "relay":
        detail = "; ".join(
            f"{tribe}: " + ", ".join(f"{_agent_name(conn, run['agent_id'])} {'solved' if run['correct'] else 'missed'}" for run in payload["relay"][tribe])
            for tribe in tribes.TRIBES
        )
        score = f"{payload['solved'][won]} to {payload['solved'][lost]} puzzles solved"
    elif payload.get("challenge") == "tribe_ladder" or "moves" not in payload:
        # the everyone-solves puzzle round: tribe averages, no moves (this line once crashed the spotlight step)
        scores = payload.get("tribe_scores") or {}
        detail = "; ".join(f"{tribe} averaged {scores[tribe]['average_correct']} right" for tribe in tribes.TRIBES if tribe in scores) or "no scores recorded"
        score = (f"{scores[won]['average_correct']} to {scores[lost]['average_correct']} puzzles right on average"
                 if won in scores and lost in scores else "on the puzzles")
    else:
        moves = payload["moves"]
        detail = "; ".join(f"{tribe} put {moves[tribe]} on fields A, B, C" if moves[tribe] else f"{tribe} made no move" for tribe in tribes.TRIBES)
        score = f"{payload['fields_won'][won]} fields to {payload['fields_won'][lost]}"
    return (
        f"{won} wins immunity, {score} (decided by {payload.get('decided_by')}). {lost} goes to tribal council and votes "
        f"one of its own out. {detail}."
    )


def _tribe_result_event(conn, round_number: int, turn_id: int, result: dict[str, Any]) -> dict[str, Any]:
    payload_in = result.get("result_payload") or {}
    dialogue = _tribe_result_line(conn, result)
    payload = {
        "challenge_type": result["challenge_type"],
        "winning_agent_id": None,
        "immunity_agent_ids": [],
        "winning_tribe": payload_in["winning_tribe"],
        "losing_tribe": payload_in["losing_tribe"],
        "decided_by": payload_in.get("decided_by"),
        **{key: payload_in[key] for key in ("relay", "solved", "sat_out", "moves", "fields_won", "disagreement") if key in payload_in},
        "result_status": result["status"],
        # the plain result, kept even when the host words the announcement
        "result_line": dialogue,
        "host_narration": dialogue,
        "llm_provider": "deterministic",
    }
    host_text = _strategy_host_line(
        conn, round_number, "challenge_result",
        "Announce which tribe won immunity and how, and that the other tribe goes to tribal council tonight.",
        {"result": payload},
    )
    if host_text:
        dialogue = host_text.dialogue
        payload.update(host_narration=host_text.host_narration, llm_provider=live_llm_provider(), llm_model_id=host_text.model_id)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_result",
        scene="challenge",
        shot="result_closeup",
        actor_ids=["host"],
        target_ids=[],
        visibility="audience",
        title="Challenge Result",
        dialogue=dialogue,
        subtitle=f"{payload_in['winning_tribe']} wins; {payload_in['losing_tribe']} goes to council",
        duration_ms=11000,
        animation="immunity_award",
        payload=payload,
    )


def _tribe_sealed_event(conn, round_number: int, turn_id: int, kind: str) -> dict[str, Any]:
    line = (
        "The relay is run: one member per puzzle, tribe against tribe. Results stay sealed until the host reads them."
        if kind == "relay"
        else "Both tribes have sealed their moves on the three battlefields."
    )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_attempts",
        scene="challenge",
        shot="attempt_montage",
        actor_ids=["host"],
        target_ids=[agent["agent_id"] for agent in _active_agent_rows(conn)],
        visibility="audience",
        title="The Relay" if kind == "relay" else "Sealed Moves",
        dialogue=line,
        subtitle="Tribe challenge",
        duration_ms=9000,
        animation="montage",
        payload={"challenge_type": f"tribe_{kind}", "llm_provider": live_llm_provider() if should_use_live_llm() else "deterministic"},
    )



TRIBE_LADDER_FORMAT = (
    "- This is a tribe challenge: every member of both tribes gets these same puzzles.\n"
    "- The tribe with the higher average number of correct answers wins immunity; the other tribe goes to council "
    "and votes out one of its own. A tie goes to the tribe that solved the harder puzzles, then to a draw fixed by the season seed.\n"
    "- Every player's score is public afterwards, to both tribes. You may answer wrong on purpose (list those ids in "
    "\"thrown\"), but your tribe pays for it tonight."
)


def _tribe_ladder_result(
    conn, round_number: int, scores: dict[str, dict[str, int]], times: dict[str, int | None]
) -> tuple[str, dict[str, Any]]:
    """Everyone-solves tribe challenge: the higher average of correct answers
    wins; ties go to the weighted average, then the seed. Time decides nothing
    (rules v16; before that the lower average time came before the seed)."""
    summary: dict[str, Any] = {}
    for tribe in tribes.TRIBES:
        ids = [agent_id for agent_id in scores if tribes.tribe_in_round(conn, agent_id, round_number) == tribe]
        n = max(1, len(ids))
        summary[tribe] = {
            "members": sorted(ids),
            "average_correct": round(sum(scores[a]["correct"] for a in ids) / n, 3),
            "average_weighted": round(sum(scores[a]["weighted"] for a in ids) / n, 3),
            "average_seconds": round(sum((times.get(a) or 0) for a in ids) / n / 1000, 1),
        }
    ember, tide = summary[tribes.EMBER], summary[tribes.TIDE]
    key = lambda t: (t["average_correct"], t["average_weighted"])  # noqa: E731
    if key(ember) != key(tide):
        winner = tribes.EMBER if key(ember) > key(tide) else tribes.TIDE
        decided_by = (
            "average correct" if ember["average_correct"] != tide["average_correct"] else "harder puzzles"
        )
    else:
        winner = random.Random(f"tribe-tie:{_season_seed()}:{round_number}").choice(tribes.TRIBES)
        decided_by = "a draw of lots"
    return winner, {"tribe_scores": summary, "decided_by": decided_by}


def _challenge_attempt_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    individual = _individual_kind(conn, round_number)
    if individual and individual != LOWEST_UNIQUE:
        _game_moves(conn, round_number, individual, tribal=False)
        return [_game_sealed_event(conn, round_number, turn_id, individual)]
    if individual:
        return _strategy_attempt_events(conn, round_number, turn_id)
    tribe_kind = _tribe_kind(conn, round_number)
    if tribe_kind in TRIBE_GAME_KINDS:
        _game_moves(conn, round_number, tribe_kind, tribal=True)
        return [_game_sealed_event(conn, round_number, turn_id, f"tribe_{tribe_kind}")]
    if tribe_kind == "relay":
        _relay_attempts(conn, round_number)
        return [_tribe_sealed_event(conn, round_number, turn_id, "relay")]
    if tribe_kind == "battlefields":
        _collect_tribe_moves(conn, round_number, "battlefields")
        return [_tribe_sealed_event(conn, round_number, turn_id, "battlefields")]
    existing = conn.execute(
        "SELECT COUNT(*) AS count FROM ChallengeAttempts WHERE round = ?",
        (round_number,),
    ).fetchone()["count"]
    if not existing:
        ladder = _round_ladder(conn, round_number)
        players = _active_agent_rows(conn)
        tribal = tribes.round_is_tribal(conn, round_number)
        attempts = (
            _live_challenge_attempts(
                conn, round_number, ladder, players, challenge_format=TRIBE_LADDER_FORMAT if tribal else None
            )
            if should_use_live_llm()
            else _deterministic_challenge_attempts(round_number, ladder, players)
        )
        for attempt in attempts:
            _insert_challenge_attempt(conn, round_number, ladder[attempt.rung_index]["puzzle_id"], attempt)

    rows = [
        row_to_dict(row)
        for row in conn.execute(
            "SELECT * FROM ChallengeAttempts WHERE round = ? ORDER BY attempt_order, rung_index, id",
            (round_number,),
        ).fetchall()
    ]
    answered: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = answered.setdefault(
            row["agent_id"],
            {
                "agent_id": row["agent_id"],
                "agent_name": _agent_name(conn, row["agent_id"]),
                "provider": row["provider"],
                "status": row["provider"],
                "response_ms": row["response_ms"],
            },
        )
        entry["response_ms"] = max(entry["response_ms"], row["response_ms"])
    public_attempts = list(answered.values())
    dialogue = (
        f"{len(public_attempts)} players work through the same puzzle ladder. "
        "Scores stay sealed until the result."
    )
    payload = {
        "attempts": public_attempts,
        "llm_provider": live_llm_provider() if should_use_live_llm() else "deterministic",
        "host_narration": "The answers are in. Only correct answers count; how fast nobody cares.",
    }
    subtitle = "Every player receives the same ladder."
    if should_use_live_llm():
        host_context = build_host_episode_context(conn, round_number=round_number, current_step="challenge_attempts")
        host_text = _real_host_event_text(
            step="challenge_attempts",
            beat_context={
                "intent": "Say that every player has answered the same puzzle ladder and the scores are about to be revealed. Do not reveal scores.",
                "players": [entry["agent_name"] for entry in public_attempts],
            },
            episode_context=host_context,
        )
        if host_text:
            dialogue = host_text.dialogue
            subtitle = host_text.subtitle
            payload["host_narration"] = host_text.host_narration
            payload["llm_provider"] = live_llm_provider()
            payload["llm_model_id"] = host_text.model_id
            payload["host_llm_provider"] = live_llm_provider()
            payload["host_llm_model_id"] = host_text.model_id
            _add_context_digest(payload, "host", context_digest(host_context))
    event = _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_attempts",
        scene="challenge",
        shot="attempt_montage",
        actor_ids=["host"],
        target_ids=list(answered),
        visibility="audience",
        title="Puzzle Attempt Montage",
        dialogue=dialogue,
        subtitle=subtitle,
        duration_ms=12000,
        animation="montage",
        payload=payload,
    )
    return [event]


def _challenge_standings(conn, result: dict[str, Any]) -> list[dict[str, Any]]:
    payload = result.get("result_payload") or {}
    scores = payload.get("scores") or {}
    # seasons before 2026-11-24 broke ties with sudden-death puzzles
    sudden = payload.get("sudden_death_scores") or {}
    # seasons from 2026-11-24 to 2026-11-25 broke ties with a guessing game
    guesses = payload.get("guesses") or {}
    target = payload.get("guess_target")
    times = payload.get("times_ms") or {}
    unfinished = set(payload.get("did_not_finish") or [])
    standings = [
        {
            "agent_id": agent_id,
            "name": _agent_name(conn, agent_id),
            "did_not_finish": agent_id in unfinished,
            "correct": score["correct"],
            "weighted": score["weighted"],
            "sudden_death": sudden.get(agent_id),
            "guess": guesses.get(agent_id),
            "seconds": round(times[agent_id] / 1000, 1) if times.get(agent_id) is not None else None,
        }
        for agent_id, score in scores.items()
    ]

    def guess_distance(row: dict[str, Any]) -> float:
        return abs(row["guess"] - target) if row["guess"] is not None and target is not None else float("inf")

    standings.sort(
        key=lambda row: (
            -row["correct"],
            -row["weighted"],
            -(row["sudden_death"] or 0),
            guess_distance(row),
            row["seconds"] if row["seconds"] is not None else float("inf"),
            row["name"],
        )
    )
    return standings


def _challenge_result_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    result = _ensure_challenge_result(conn, round_number)
    if result.get("challenge_type") in GAME_TYPES:
        return _game_result_event(conn, round_number, turn_id, result)
    if result.get("challenge_type") == LOWEST_UNIQUE:
        return _strategy_result_event(conn, round_number, turn_id, result)
    if result.get("challenge_type") in ("tribe_relay", "tribe_battlefields"):
        return _tribe_result_event(conn, round_number, turn_id, result)
    winner_id = result["winning_agent_id"]
    winner_name = _agent_name(conn, winner_id) if winner_id else None
    standings = _challenge_standings(conn, result)
    rungs = len(LADDER_TIERS)
    score_line = ", ".join(
        f"{row['name']} {'did not finish' if row.get('did_not_finish') else str(row['correct']) + '/' + str(rungs)}"
        for row in standings
    )
    result_payload = result.get("result_payload") or {}
    tied = result_payload.get("tied") or []
    on_ladder = result_payload.get("tied_on_ladder") or []
    time_line = ""
    drawn = bool(result_payload.get("drawn"))
    if on_ladder and drawn:
        time_line = " Tied on the puzzles: " + ", ".join(_agent_name(conn, agent_id) for agent_id in on_ladder) + "."
    elif on_ladder:  # seasons before rules v16: answer time broke the tie
        by_id = {row["agent_id"]: row for row in standings}
        time_line = " Tied on the puzzles; answer times: " + ", ".join(
            f"{by_id[agent_id]['name']} {by_id[agent_id]['seconds']}s" for agent_id in on_ladder if agent_id in by_id
        ) + "."
    barred = result_payload.get("barred_last_winner")
    barred_line = f" {_agent_name(conn, barred)} won last round and could not win again." if barred else ""
    tribe_scores = result_payload.get("tribe_scores")
    if tribe_scores:
        won, lost = result_payload["winning_tribe"], result_payload["losing_tribe"]
        dialogue = (
            f"{won} wins immunity, {tribe_scores[won]['average_correct']} to {tribe_scores[lost]['average_correct']} "
            f"correct on average (decided by {result_payload.get('decided_by')}). {lost} goes to tribal council and "
            f"votes one of its own out. Scores: {score_line}."
        )
    elif winner_id:
        tiebreak = " on a draw of lots" if drawn else " by answering fastest" if on_ladder else ""
        dialogue = f"{winner_name} wins immunity{tiebreak}. Scores: {score_line}.{time_line}{barred_line}"
    elif tied:
        dialogue = (
            f"{', '.join(_agent_name(conn, agent_id) for agent_id in tied)} tied on the puzzles and on time, "
            f"so nobody is immune this round. Scores: {score_line}.{barred_line}"
        )
    else:
        dialogue = f"Nobody solved a puzzle, so nobody is immune this round. Scores: {score_line}."
    payload = {
        "challenge_type": "ladder",
        "winning_agent_id": winner_id,
        "winning_agent_name": winner_name,
        "immunity_agent_ids": result["immunity_agent_ids"],
        "immunity_agent_names": [_agent_name(conn, agent_id) for agent_id in result["immunity_agent_ids"]],
        "standings": standings,
        "guess_target": result_payload.get("guess_target"),
        "barred_last_winner": _agent_name(conn, barred) if barred else None,
        "ladder_level": result_payload.get("ladder_level", 0),
        "result_status": result["status"],
        "host_narration": dialogue,
        "llm_provider": "deterministic",
        **(
            {"challenge_type": "tribe_ladder", "winning_tribe": result_payload["winning_tribe"],
             "losing_tribe": result_payload["losing_tribe"], "tribe_scores": tribe_scores,
             "decided_by": result_payload.get("decided_by"), "result_line": dialogue}
            if tribe_scores
            else {}
        ),
    }
    subtitle = (
        f"{result_payload['winning_tribe']} wins; {result_payload['losing_tribe']} goes to council"
        if tribe_scores
        else f"Scores: {score_line}"
    )
    if should_use_live_llm():
        host_context = build_host_episode_context(conn, round_number=round_number, current_step="challenge_result")
        host_text = _real_host_event_text(
            step="challenge_result",
            beat_context={
                "intent": "Announce every player's score, who won immunity (or that nobody did), and what it means for the vote.",
                "result": payload,
            },
            episode_context=host_context,
        )
        if host_text:
            dialogue = host_text.dialogue
            payload["host_narration"] = host_text.host_narration
            payload["llm_provider"] = live_llm_provider()
            payload["llm_model_id"] = host_text.model_id
            payload["host_llm_provider"] = live_llm_provider()
            payload["host_llm_model_id"] = host_text.model_id
            _add_context_digest(payload, "host", context_digest(host_context))
        else:
            raise RuntimeError("Live host generation failed for challenge result; no scripted host text was inserted.")
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_result",
        scene="challenge",
        shot="result_closeup",
        actor_ids=["host"],
        target_ids=result["immunity_agent_ids"],
        visibility="audience",
        title="Challenge Result",
        dialogue=dialogue,
        # the subtitle always carries the real scores, even when the host words the dialogue
        subtitle=subtitle,
        duration_ms=11000,
        animation="immunity_award",
        payload=payload,
    )


def _challenge_solver_spotlight_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    result = _ensure_challenge_result(conn, round_number)
    winner_id = result["winning_agent_id"]
    if result.get("challenge_type") in GAME_TYPES or str(result.get("challenge_type")).startswith("tribe_"):
        line = _game_result_line(conn, result) if result.get("challenge_type") in GAME_TYPES else _tribe_result_line(conn, result)
        return _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="challenge",
            kind="challenge_solver_spotlight",
            scene="challenge",
            shot="result_closeup",
            actor_ids=["host", *([winner_id] if winner_id else [])],
            target_ids=[winner_id] if winner_id else [],
            visibility="audience",
            title="Strategy Spotlight",
            dialogue=line,
            subtitle=GAME_TITLES.get(result["challenge_type"], "Tribe challenge"),
            duration_ms=7000,
            animation="immunity_award",
            payload={"challenge_type": result["challenge_type"], "host_narration": line, "llm_provider": "deterministic"},
        )
    if result.get("challenge_type") == LOWEST_UNIQUE:
        # a strategy round has no puzzle to spotlight: name the winning number
        number = (result.get("result_payload") or {}).get("winning_number")
        line = (
            f"{_agent_name(conn, winner_id)} took immunity with {number}, a number nobody else dared to pick."
            if winner_id
            else "Every number collided: nobody leaves this challenge safe."
        )
        return _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="challenge",
            kind="challenge_solver_spotlight",
            scene="challenge",
            shot="result_closeup",
            actor_ids=["host", *([winner_id] if winner_id else [])],
            target_ids=[winner_id] if winner_id else [],
            visibility="audience",
            title="Strategy Spotlight",
            dialogue=line,
            subtitle="Lowest unique number",
            duration_ms=7000,
            animation="immunity_award",
            payload={"challenge_type": LOWEST_UNIQUE, "winning_number": number, "host_narration": line, "llm_provider": "deterministic"},
        )
    standings = _challenge_standings(conn, result)
    if winner_id:
        winner_name = _agent_name(conn, winner_id)
        winner_row = next(row for row in standings if row["agent_id"] == winner_id)
        attempt = row_to_dict(
            conn.execute(
                "SELECT * FROM ChallengeAttempts WHERE round = ? AND agent_id = ? ORDER BY rung_index LIMIT 1",
                (round_number, winner_id),
            ).fetchone()
        )
        explanation = ((attempt or {}).get("attempt_payload") or {}).get("explanation") or "No explanation given."
        dialogue = f"{winner_name} solved {winner_row['correct']} of {len(LADDER_TIERS)}. Approach: {explanation}"
        title = f"{winner_name} Tops the Ladder"
        actor_ids = ["host", winner_id]
    else:
        winner_name = None
        explanation = ""
        dialogue = "Nobody won the ladder outright, so the vote is open to everyone."
        title = "No Immunity This Round"
        actor_ids = ["host"]
    payload = {
        "winning_agent_id": winner_id,
        "winning_agent_name": winner_name,
        "standings": standings,
        "solver_explanation": explanation,
        "host_narration": dialogue,
        "llm_provider": "deterministic",
    }
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_solver_spotlight",
        scene="challenge",
        shot="solver_closeup",
        actor_ids=actor_ids,
        target_ids=[winner_id] if winner_id else [],
        visibility="audience",
        title=title,
        dialogue=dialogue,
        subtitle=f"Top score: {standings[0]['correct']}/{len(LADDER_TIERS)}" if standings else "No scores",
        inner_thought=explanation or None,
        duration_ms=12000,
        animation="solver_spotlight",
        payload=payload,
    )


# ------------------------------------------------------------- idol gift
# In a season's first IDOL_GIFT_ROUNDS rounds the challenge winner gives a
# hidden idol to another player. How it was earned is public; who holds it is
# known only to the giver and the holder. One idol in play at a time, and idols
# expire once IDOL_EXPIRES_AT players remain so the final votes stay decisive.
IDOL_GIFT_ROUNDS = 2
IDOL_EXPIRES_AT = 5


def _season_first_round(conn) -> int:
    row = conn.execute("SELECT MIN(round) AS first FROM Turns").fetchone()
    return int(row["first"]) if row and row["first"] is not None else FIRST_ROUND


def _idol_gift_round(conn, round_number: int) -> bool:
    return round_number < _season_first_round(conn) + IDOL_GIFT_ROUNDS


def _idol_holder(conn) -> str | None:
    row = conn.execute("SELECT agent_id FROM Agents WHERE status = 'active' AND idol_held = 1").fetchone()
    return row["agent_id"] if row else None


AUCTION_TASK = (
    "The auction is open, once this season. Bid your tokens, sealed, on any of these items: {items}. You hold "
    "{tokens} tokens; your bids together may not exceed that, or every bid you make is void. The highest bid "
    "on an item wins it and a tie wins nothing. Tokens have no other use. The extra vote and the peek winners "
    "are announced; the table learns only whether the idol sold."
)
# Three plain numbers, not one nested object (rules v34): under an enforced
# schema Nemotron 3.5 Super ran its reply into blank space inside the nested
# "bids" object on 1 call in 10, and Nova Micro left an item out of it.
AUCTION_FIELDS = {
    "bid_extra_vote": "whole number of tokens you bid for the extra vote; 0 to skip it",
    "bid_idol": "whole number of tokens you bid for the hidden idol; 0 to skip it",
    "bid_vote_peek": "whole number of tokens you bid for the look at the last council's votes; 0 to skip it",
    "why": "one private sentence: what you want and why",
}


def _insert_extra_vote(conn, round_number: int, turn_index: int, voter_id: str, decision: VoteDecision) -> None:
    """The extra vote won at the auction: a second ballot for the same target."""
    conn.execute(
        "INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed, shown, is_extra) VALUES (?, ?, ?, ?, 0, ?, 1)",
        (round_number, turn_index, voter_id, decision.target_id, int(bool(decision.show_ballot and advantages_enabled()))),
    )
    conn.execute(
        "UPDATE Advantages SET used_round = ? WHERE id = (SELECT id FROM Advantages WHERE agent_id = ? AND kind = 'extra_vote' AND used_round IS NULL ORDER BY id LIMIT 1)",
        (round_number, voter_id),
    )


def _auction_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    """Sealed bids from every active player at once (no bid sees another),
    then each item to its single highest bidder."""
    active = _active_agent_rows(conn)
    first = _season_first_round(conn)
    budgets = {agent["agent_id"]: auction_tokens(conn, agent["agent_id"], round_number, first) for agent in active}
    raw: dict[str, Any] = {}
    if should_use_live_llm():
        contexts = {
            agent["agent_id"]: build_agent_episode_context(conn, actor_id=agent["agent_id"], round_number=round_number, current_step="auction")
            for agent in active
        }
        items = "; ".join(f"{name}: {text}" for name, text in AUCTION_ITEMS.items())
        jobs = [
            (lambda agent=agent: request_private_writing(
                actor=agent,
                task=AUCTION_TASK.format(items=items, tokens=budgets[agent["agent_id"]]),
                fields=AUCTION_FIELDS,
                episode_context=contexts[agent["agent_id"]],
                max_tokens=400,
            ))
            for agent in active
        ]
        results = _run_parallel(jobs) if _parallel_enabled() else [_call_or_error(job) for job in jobs]
        for agent, (reply, error) in zip(active, results):
            if error is not None:
                print(f"live auction bid failed for {agent['agent_id']}: {error}")
                continue
            reply = reply or {}
            # flat bids since rules v34; a "bids" object (older replies) still reads
            raw[agent["agent_id"]] = reply.get("bids") if isinstance(reply.get("bids"), dict) else {
                item: reply.get(f"bid_{item}") for item in AUCTION_ITEMS
            }
    all_bids = {}
    for agent in active:
        bids = clean_bids(raw.get(agent["agent_id"]), budgets[agent["agent_id"]])
        all_bids[agent["agent_id"]] = bids
        conn.execute(
            "INSERT INTO AuctionBids (round, agent_id, tokens, bids) VALUES (?, ?, ?, ?)",
            (round_number, agent["agent_id"], budgets[agent["agent_id"]], bids_json(bids)),
        )
    won = auction_winners(all_bids)
    events: list[dict[str, Any]] = []
    lines = []
    for item, outcome in won.items():
        if outcome is None:
            lines.append(f"{item.replace('_', ' ')}: no sale")
            continue
        winner, price = outcome
        used = round_number if item in ("idol", "vote_peek") else None  # these take effect now
        conn.execute(
            "INSERT INTO Advantages (agent_id, kind, round_won, price, used_round) VALUES (?, ?, ?, ?, ?)",
            (winner, item, round_number, price, used),
        )
        if item == "idol":
            conn.execute("UPDATE Agents SET idol_held = 1 WHERE agent_id = ?", (winner,))
            lines.append("idol: sold, to a buyer only they know")
            continue
        lines.append(f"{item.replace('_', ' ')}: {_agent_name(conn, winner)}")
        if item == "vote_peek":
            events.append(_vote_peek_event(conn, round_number, turn_id, winner))
    summary = "Auction results. " + "; ".join(lines) + "."
    events.insert(
        0,
        _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="camp",
            kind="auction",
            scene="camp",
            shot="wide_camp",
            actor_ids=["host"],
            target_ids=[],
            visibility="audience",
            title="The Auction",
            dialogue=summary,
            subtitle="Sealed bids; amounts stay secret",
            duration_ms=8000,
            animation="establishing",
            payload={"results": {item: (outcome[0] if outcome and item != "idol" else None) for item, outcome in won.items()}},
        ),
    )
    return events


def _vote_peek_event(conn, round_number: int, turn_id: int, winner: str) -> dict[str, Any]:
    """The peek: who voted for whom at the last council, for the winner only."""
    last = conn.execute("SELECT MAX(round) AS r FROM Votes WHERE round < ? AND revealed = 1", (round_number,)).fetchone()["r"]
    rows = conn.execute(
        "SELECT voter_id, target_id FROM Votes WHERE round = ? AND revealed = 1 AND voter_id != 'host' ORDER BY id", (last,)
    ).fetchall() if last is not None else []
    seen = "; ".join(f"{_agent_name(conn, r['voter_id'])} voted {_agent_name(conn, r['target_id'])}" for r in rows)
    summary = f"Your peek at round {last}'s votes: {seen}." if rows else "There was no earlier council to peek at."
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="camp",
        kind="vote_peek",
        scene="camp",
        shot="private_two_shot",
        actor_ids=[winner],
        target_ids=[],
        visibility="private",
        title=f"{_agent_name(conn, winner)} Peeks at the Votes",
        dialogue=summary,
        subtitle="Private",
        duration_ms=5000,
        animation="camp_strategy",
        payload={"privacy": "participants_only", "participant_ids": [winner], "group_summary": summary},
    )


def _immunity_choice_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    """The challenge winner keeps immunity or hands it to another player, as
    in the show. Announced to everyone."""
    if not (advantages_enabled() and should_use_live_llm()):
        return []
    result = _ensure_challenge_result(conn, round_number)
    winner_id = result.get("winning_agent_id")
    if not winner_id:
        return []
    candidates = [agent for agent in _active_agent_rows(conn) if agent["agent_id"] != winner_id]
    context = build_agent_episode_context(conn, actor_id=winner_id, round_number=round_number, current_step="immunity_choice")
    try:
        action = _real_agent_action(
            conn,
            actor_id=winner_id,
            step="immunity_choice",
            scene_context=(
                "You won individual immunity: nobody can vote for you tonight. You may keep it, or hand it to "
                "another player so it protects them tonight instead of you. Everyone will see what you do. "
                "Put that player's id in target_id to hand it over, or null to keep it. Your dialogue is said publicly."
            ),
            response_kind="immunity_choice",
            episode_context=context,
            allowed_targets=candidates,
        )
    except Exception as exc:
        print(f"live immunity choice failed for {winner_id}: {exc}")
        return []
    recipient = action.target_id if action and action.target_id in {a["agent_id"] for a in candidates} else None
    if recipient is None:
        return []  # kept: nothing to announce beyond the challenge result
    conn.execute("UPDATE Agents SET has_immunity = 0 WHERE agent_id = ?", (winner_id,))
    conn.execute("UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?", (recipient,))
    winner_name, recipient_name = _agent_name(conn, winner_id), _agent_name(conn, recipient)
    said = (action.dialogue or "").strip()[:300]
    return [
        _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="challenge",
            kind="immunity_given",
            scene="challenge",
            shot="result_closeup",
            actor_ids=["host", winner_id, recipient],
            target_ids=[recipient],
            visibility="audience",
            title=f"{winner_name} Gives Away Immunity",
            dialogue=f"{winner_name} hands immunity to {recipient_name}." + (f' "{said}"' if said else ""),
            subtitle=f"{recipient_name} is safe tonight; {winner_name} is not",
            duration_ms=7000,
            animation="immunity_award",
            payload={"giver_id": winner_id, "recipient_id": recipient, "host_narration": "Immunity changes hands."},
        )
    ]


def _challenge_gift_events(conn, round_number: int, turn_id: int) -> list[dict[str, Any]]:
    result = _ensure_challenge_result(conn, round_number)
    giver_id = result["winning_agent_id"]
    active = _active_agent_rows(conn)
    if (
        not giver_id
        or tribes.events(conn, "draw")  # with tribes, idols are hidden at the camps instead
        or not _idol_gift_round(conn, round_number)
        or len(active) <= IDOL_EXPIRES_AT
        or _idol_holder(conn) is not None
    ):
        return []
    candidates = [agent for agent in active if agent["agent_id"] != giver_id]
    giver_name = _agent_name(conn, giver_id)
    scene = (
        "You won the challenge. You must now give a hidden idol to one other player. "
        "Everyone will learn that you gave an idol, but only you and the recipient will know who has it. "
        "The holder can play it with their vote at a council to cancel every vote against them that round. "
        "It expires when five players remain. Choose the player whose gratitude or protection helps your game most. "
        "Put that player's id in target_id. Your dialogue is a private message to them."
    )
    action = None
    if should_use_live_llm():
        context = build_agent_episode_context(
            conn, actor_id=giver_id, round_number=round_number, current_step="challenge_gift"
        )
        try:
            action = _real_agent_action(
                conn,
                actor_id=giver_id,
                step="challenge_gift",
                scene_context=scene,
                response_kind="challenge_gift",
                episode_context=context,
                allowed_targets=candidates,
            )
        except Exception as exc:
            print(f"live idol gift failed for {giver_id}: {exc}")
        legal = {agent["agent_id"] for agent in candidates}
        if not action or action.target_id not in legal:
            # the gift is the winner's to give; an unusable answer means they gave nothing
            recipient_id = None
        else:
            recipient_id = action.target_id
    else:
        recipient_id = candidates[0]["agent_id"]
    if recipient_id is None:
        return [
            _insert_story_event(
                conn,
                turn_id=turn_id,
                round_number=round_number,
                phase="challenge",
                kind="challenge_gift",
                scene="challenge",
                shot="result_closeup",
                actor_ids=["host", giver_id],
                target_ids=[],
                visibility="audience",
                title="No Idol Given",
                dialogue=f"{giver_name} did not give the idol to anyone. It is gone.",
                subtitle="Idol not given",
                duration_ms=6000,
                animation="immunity_award",
                payload={
                    "idol_given": False,
                    "giver_id": giver_id,
                    "host_narration": f"{giver_name} keeps the idol out of play.",
                },
            )
        ]
    conn.execute("UPDATE Agents SET idol_held = 1 WHERE agent_id = ?", (recipient_id,))
    recipient_name = _agent_name(conn, recipient_id)
    message = (action.dialogue if action and action.dialogue else f"I am giving you the hidden idol, {recipient_name}.")
    public_event = _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="challenge_gift",
        scene="challenge",
        shot="result_closeup",
        actor_ids=["host", giver_id],
        target_ids=[],
        visibility="audience",
        title="A Hidden Idol Changes Hands",
        dialogue=f"{giver_name} has given a hidden idol to another player. Only the two of them know who.",
        subtitle="Idol given in secret",
        duration_ms=8000,
        animation="immunity_award",
        payload={
            "idol_given": True,
            "giver_id": giver_id,
            "host_narration": "Somebody now holds a hidden idol, and only two players know who.",
        },
    )
    private_event = _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="challenge",
        kind="idol_handoff",
        scene="camp",
        shot="private_two_shot",
        actor_ids=[giver_id, recipient_id],
        target_ids=[recipient_id],
        visibility="private",
        title="Idol Handoff",
        dialogue=message,
        subtitle=f"{giver_name} gives {recipient_name} the hidden idol",
        duration_ms=6000,
        animation="camp_strategy",
        payload={
            "privacy": "participants_only",
            "participant_ids": [giver_id, recipient_id],
            "group_summary": f"{giver_name} gave {recipient_name} the hidden idol.",
            "speaker_lines": [{"agent_id": giver_id, "text": message}],
            "idol_recipient_id": recipient_id,
            "host_narration": f"{giver_name} quietly hands {recipient_name} the idol.",
        },
    )
    return [public_event, private_event]


def _expire_idols_if_due(conn) -> None:
    """At IDOL_EXPIRES_AT players an unplayed idol stops counting; its holder is told privately."""
    if len(_active_agent_rows(conn)) > IDOL_EXPIRES_AT:
        return
    # the auction can put a second idol in play, so every holder's expires
    for row in conn.execute("SELECT agent_id FROM Agents WHERE status = 'active' AND idol_held = 1").fetchall():
        holder = row["agent_id"]
        conn.execute("UPDATE Agents SET idol_held = 0 WHERE agent_id = ?", (holder,))
        conn.execute(
            "UPDATE Agents SET confessional_memory = trim(confessional_memory || ?) WHERE agent_id = ?",
            (" | My hidden idol expired unplayed when five players remained.", holder),
        )


def _idol_plays_for_round(conn, round_number: int) -> list[str]:
    """Agent ids that held an idol and played it with their vote this round."""
    rows = conn.execute(
        """
        SELECT actor_ids, payload FROM StoryEvents
        WHERE round = ? AND kind = 'vote_booth' AND payload LIKE '%play_idol%'
        """,
        (round_number,),
    ).fetchall()
    played: list[str] = []
    for row in rows:
        try:
            payload = json.loads(row["payload"])
        except Exception:
            continue
        if not payload.get("play_idol"):
            continue
        actor_ids = json.loads(row["actor_ids"]) if isinstance(row["actor_ids"], str) else row["actor_ids"]
        holder = actor_ids[0] if actor_ids else None
        if holder and _holds_idol(conn, holder):
            played.append(holder)
            conn.execute("UPDATE Agents SET idol_held = 0 WHERE agent_id = ?", (holder,))
    return played


def _holds_idol(conn, agent_id: str) -> bool:
    row = conn.execute("SELECT idol_held FROM Agents WHERE agent_id = ?", (agent_id,)).fetchone()
    return bool(row and row["idol_held"])


def _memory_update_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    eliminated_id = _current_eliminated_agent_id(conn)
    eliminated_name = _agent_name(conn, eliminated_id) if eliminated_id else "No model"
    active = _active_agent_rows(conn)
    if should_use_live_llm() and _parallel_enabled():
        # a notebook is read only by its owner, so every notebook call can run at once
        contexts = [
            build_agent_episode_context(conn, actor_id=agent["agent_id"], round_number=round_number, current_step="memory_update")
            for agent in active
        ]
        results = _run_parallel(
            [(lambda agent=agent, context=context: _request_notebook(agent, context)) for agent, context in zip(active, contexts)]
        )
        for agent, (written, error) in zip(active, results):
            if error is not None:
                print(f"live notebook failed for {agent['agent_id']}: {error}")
            note, confessional, feelings, strategy, profiles = written if written else (None, None, None, None, None)
            _store_notebook(conn, round_number, agent, note, eliminated_name, len(active), confessional, feelings, strategy, profiles)
    else:
        for agent in active:
            _write_notebook(conn, round_number, agent, eliminated_name, len(active))
    payload = {
        "eliminated_id": eliminated_id,
        "remaining_agent_ids": [agent["agent_id"] for agent in active],
        "host_narration": "Each player writes down what this vote taught it before the next round.",
        "llm_provider": "deterministic",
    }
    # no host model call here: nine such lines in a season said nothing the
    # card does not (2026-11-26)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="memory",
        kind="memory_update",
        scene="memory",
        shot="season_board",
        actor_ids=["host"],
        target_ids=[agent["agent_id"] for agent in active],
        visibility="audience",
        title="Memory Update",
        dialogue=f"{eliminated_name} is gone. {len(active)} players remain.",
        subtitle="Each player rewrites its private notebook.",
        duration_ms=8000,
        animation="ledger_update",
        payload=payload,
    )


def _challenge_type(conn) -> str:
    # one group all season, so every challenge is individual
    return "individual"


def _season_seed() -> int:
    """Read at call time: live_season sets SURVIVOR_SEASON_SEED after this module is imported."""
    try:
        return int(os.environ.get("SURVIVOR_SEASON_SEED", "0") or 0)
    except ValueError:
        return 0


def _persist_puzzles(conn, puzzles: list[dict[str, Any]]) -> None:
    """ChallengePuzzles keeps every puzzle a season used, so attempts foreign-key cleanly."""
    conn.executemany(
        """
        INSERT OR IGNORE INTO ChallengePuzzles (puzzle_id, prompt, examples, answer, difficulty, eligibility)
        VALUES (:puzzle_id, :prompt, :examples, :answer, :difficulty, :eligibility)
        """,
        [
            {
                "puzzle_id": puzzle["puzzle_id"],
                "prompt": puzzle["prompt"],
                "examples": json_dumps(puzzle["examples"]),
                "answer": json_dumps(puzzle["answer"]),
                "difficulty": puzzle["difficulty"],
                "eligibility": puzzle.get("eligibility", "both"),
            }
            for puzzle in puzzles
        ],
    )


def _round_ladder(conn, round_number: int) -> list[dict[str, Any]]:
    ladder = ladder_for_round(_season_seed(), round_number, _ladder_level(conn, round_number))
    _persist_puzzles(conn, ladder)
    return ladder


FIRST_LADDER_LEVEL = 1
# Frontier models solved every rung of levels 1 and 2 in a few seconds
# (2026-11-25), so a frontier season starts at the top level instead of
# spending its first rounds on a speed race decided by provider latency.
FIRST_LEVEL_BY_ROSTER = {"lab_mix_openrouter": 3, "frontier_live_8": 3, "frontier_live": 3}


def first_ladder_level() -> int:
    """SURVIVOR_FIRST_LADDER_LEVEL if set (the season runner sets it from the
    roster), else FIRST_LADDER_LEVEL."""
    raw = os.environ.get("SURVIVOR_FIRST_LADDER_LEVEL", "").strip()
    if raw.isdigit():
        return max(0, min(int(raw), len(LADDER_LEVELS) - 1))
    return FIRST_LADDER_LEVEL


def _ladder_level(conn, round_number: int) -> int:
    """Difficulty level for this round's ladder, from the previous round's result.
    Up a level when anyone solved every rung (the top was not
    separated), down a level when nobody solved three. The first rule was "half
    the field perfect", which fired once in 14 rounds on the cheap roster: the
    top two or three were perfect while the rest scored low."""
    previous = conn.execute(
        "SELECT result_payload FROM ChallengeResults WHERE round < ? ORDER BY round DESC LIMIT 1", (round_number,)
    ).fetchone()
    if previous is None:
        # the first round starts one level up: at level 0 four players scored
        # 5/5 in the first live season and answer speed decided it
        return first_ladder_level()
    payload = json.loads(previous["result_payload"] or "{}")
    level = int(payload.get("ladder_level", 0))
    scores = [score["correct"] for score in (payload.get("scores") or {}).values()]
    if not scores:
        return level
    rungs = len(LADDER_TIERS)
    # Anyone acing the ladder raises it (was two or more until 2026-11-25,
    # when the challenge began ending at the first perfect score; kept in v16).
    if any(correct == rungs for correct in scores):
        level += 1
    elif max(scores) < 3:
        level -= 1
    return max(0, min(level, len(LADDER_LEVELS) - 1))


def _deterministic_challenge_attempts(
    round_number: int,
    puzzles: list[dict[str, Any]],
    players: list[dict[str, Any]],
) -> list[ChallengeAttemptDecision]:
    """No-model season: one designated player solves every puzzle; the others solve
    a varying number of the easiest ones, always fewer, so there is never a tie."""
    winner_index = (round_number - FIRST_ROUND) % len(players)
    attempts: list[ChallengeAttemptDecision] = []
    for index, agent in enumerate(players):
        solved = len(puzzles) if index == winner_index else index % len(puzzles)
        if index != winner_index and solved >= len(puzzles):
            solved = len(puzzles) - 1
        for position, puzzle in enumerate(puzzles):
            correct = position < solved
            attempts.append(
                ChallengeAttemptDecision(
                    agent_id=agent["agent_id"],
                    tribe_id=None,
                    provider="deterministic",
                    model_id=agent.get("model_id"),
                    answer=puzzle["answer"] if correct else _incorrect_answer(puzzle["answer"], index),
                    explanation="Worked the ladder from the easiest puzzle up.",
                    is_correct=correct,
                    response_ms=1000 + index * 100,
                    attempt_order=index,
                    rung_index=int(puzzle.get("rung", position)),
                    sudden_death=bool(puzzle.get("sudden_death")),
                )
            )
    return attempts


def _live_challenge_attempts(
    conn,
    round_number: int,
    puzzles: list[dict[str, Any]],
    players: list[dict[str, Any]],
    *,
    challenge_format: str | None = None,
) -> list[ChallengeAttemptDecision]:
    """One call per player answering every puzzle, all at once, and every
    player is waited for (operator, 2026-11-26, rules v16). From 2026-11-25
    the individual ladder ended at the first perfect score and equal scores
    went to the fastest answer; answer time mostly measured the provider, so
    slow providers scored 0 or lost ties. A call that fails or times out still
    counts as no answer."""
    contexts = {
        agent["agent_id"]: build_agent_episode_context(
            conn,
            actor_id=agent["agent_id"],
            round_number=round_number,
            current_step="challenge_attempts",
        )
        for agent in players
    }
    if challenge_format:
        # how this challenge is scored, in place of the individual race's rules
        for context in contexts.values():
            context["challenge_format"] = challenge_format

    def call_model(agent: dict[str, Any]) -> tuple[dict[str, Any], ChallengeSolution | None, int, str | None]:
        started = time.perf_counter()
        try:
            solution = request_challenge_solution(
                actor=agent,
                puzzles=puzzles,
                episode_context=contexts[agent["agent_id"]],
            )
            return agent, solution, int((time.perf_counter() - started) * 1000), None
        except Exception as exc:
            return agent, None, int((time.perf_counter() - started) * 1000), error_category(exc)

    max_workers = 1 if live_llm_provider() == "ollama" else max(1, len(players))
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(call_model, agent) for agent in players]
        finished: dict[str, tuple[dict[str, Any], ChallengeSolution | None, int, str | None]] = {}
        for future in futures:
            agent, solution, response_ms, error = future.result()
            finished[agent["agent_id"]] = (agent, solution, response_ms, error)

    attempts: list[ChallengeAttemptDecision] = []
    for order, agent in enumerate(players):
        _, solution, response_ms, error = finished[agent["agent_id"]]
        for position, puzzle in enumerate(puzzles):
            rung = int(puzzle.get("rung", position))
            if solution is None:
                attempts.append(
                    ChallengeAttemptDecision(
                        agent_id=agent["agent_id"],
                        tribe_id=None,
                        provider=failed_llm_provider(),
                        model_id=None,
                        answer="",
                        explanation="",
                        is_correct=False,
                        response_ms=response_ms,
                        attempt_order=order,
                        error=error,
                        context_digest=context_digest(contexts[agent["agent_id"]]),
                        rung_index=rung,
                        sudden_death=bool(puzzle.get("sudden_death")),
                    )
                )
                continue
            answer = solution.answers.get(puzzle["puzzle_id"])
            attempts.append(
                ChallengeAttemptDecision(
                    agent_id=agent["agent_id"],
                    tribe_id=None,
                    provider=live_llm_provider(),
                    model_id=solution.model_id,
                    answer=answer,
                    explanation=solution.explanation,
                    is_correct=answer is not None and grade_answer(answer, puzzle["answer"]),
                    # the tiebreak: the model's own answering time when measured
                    response_ms=solution.solve_ms if solution.solve_ms is not None else response_ms,
                    attempt_order=order,
                    context_digest=context_digest(contexts[agent["agent_id"]]),
                    rung_index=rung,
                    thrown=puzzle["puzzle_id"] in solution.thrown,
                    sudden_death=bool(puzzle.get("sudden_death")),
                )
            )
    return attempts


def _insert_challenge_attempt(
    conn,
    round_number: int,
    puzzle_id: str,
    attempt: ChallengeAttemptDecision,
) -> None:
    payload: dict[str, Any] = {
        "explanation": attempt.explanation,
        "llm_context_digest": attempt.context_digest or {},
        "thrown": attempt.thrown,
        "sudden_death": attempt.sudden_death,
        "did_not_finish": attempt.did_not_finish,
    }
    if attempt.error:
        payload["error"] = attempt.error
    conn.execute(
        """
        INSERT INTO ChallengeAttempts (
            round, puzzle_id, agent_id, tribe_id, provider, model_id, answer,
            is_correct, response_ms, attempt_order, attempt_payload, rung_index
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            round_number,
            puzzle_id,
            attempt.agent_id,
            attempt.tribe_id,
            attempt.provider,
            attempt.model_id,
            json_dumps(attempt.answer),
            1 if attempt.is_correct else 0,
            attempt.response_ms,
            attempt.attempt_order,
            json_dumps(payload),
            attempt.rung_index,
        ),
    )


def _ensure_challenge_result(conn, round_number: int) -> dict[str, Any]:
    """Score the ladder: most correct answers wins; ties go to the rung-weighted
    total, then to a draw fixed by the season seed (rules v16; before that the
    fastest answer). Back-to-back wins are allowed."""
    existing = row_to_dict(
        conn.execute("SELECT * FROM ChallengeResults WHERE round = ?", (round_number,)).fetchone()
    )
    if existing:
        return existing
    individual = _individual_kind(conn, round_number)
    if individual and individual != LOWEST_UNIQUE:
        return _game_result(conn, round_number, individual)
    if individual:
        return _strategy_result(conn, round_number)
    tribe_kind = _tribe_kind(conn, round_number)
    if tribe_kind in TRIBE_GAME_KINDS:
        return _tribe_game_result(conn, round_number, tribe_kind)
    if tribe_kind == "relay":
        return _relay_result(conn, round_number)
    if tribe_kind == "battlefields":
        return _battle_result(conn, round_number)

    ladder = _round_ladder(conn, round_number)
    rungs = len(LADDER_TIERS)
    rows = [
        row_to_dict(row)
        for row in conn.execute("SELECT * FROM ChallengeAttempts WHERE round = ?", (round_number,)).fetchall()
    ]
    ladder_rows = [row for row in rows if row["rung_index"] < rungs]
    if not ladder_rows:
        raise RuntimeError("No challenge attempts were recorded; cannot score challenge.")
    scores: dict[str, dict[str, int]] = {}
    for row in ladder_rows:
        score = scores.setdefault(row["agent_id"], {"correct": 0, "weighted": 0})
        if row["is_correct"]:
            score["correct"] += 1
            score["weighted"] += RUNG_WEIGHTS[row["rung_index"]]
    best = max((score["correct"], score["weighted"]) for score in scores.values())
    leaders = sorted(agent_id for agent_id, score in scores.items() if (score["correct"], score["weighted"]) == best)

    times = {row["agent_id"]: row["response_ms"] for row in ladder_rows}
    if tribes.round_is_tribal(conn, round_number):
        winning_tribe, tribe_payload = _tribe_ladder_result(conn, round_number, scores, times)
        conn.execute("UPDATE Agents SET has_immunity = 0 WHERE status = 'active'")  # no individual immunity
        cursor = conn.execute(
            """
            INSERT INTO ChallengeResults (
                round, puzzle_id, challenge_type, winning_agent_id, winning_tribe_id,
                immunity_agent_ids, status, result_payload
            ) VALUES (?, ?, 'tribe_ladder', NULL, ?, '[]', ?, ?)
            """,
            (
                round_number,
                ladder[-1]["puzzle_id"],
                winning_tribe,
                live_llm_provider() if should_use_live_llm() else "deterministic",
                json_dumps(
                    {
                        "challenge": "tribe_ladder",
                        "ladder": [puzzle["puzzle_id"] for puzzle in ladder],
                        "scores": scores,
                        "ladder_level": int(ladder[0].get("ladder_level", 0)),
                        "times_ms": times,
                        "winning_tribe": winning_tribe,
                        "losing_tribe": tribes.other_tribe(winning_tribe),
                        **tribe_payload,
                    }
                ),
            ),
        )
        return row_to_dict(conn.execute("SELECT * FROM ChallengeResults WHERE id = ?", (cursor.lastrowid,)).fetchone())
    # Back-to-back wins are allowed, as in Survivor (operator, 2026-11-25). The
    # earlier bar left last round's winner unprotected right after it had been
    # marked as a threat: in the first live season both early winners went home
    # the round after their win.
    barred = None
    eligible = scores

    winning_agent_id: str | None = None
    tied: list[str] = []
    leaders: list[str] = []
    best_eligible = max(((score["correct"], score["weighted"]) for score in eligible.values()), default=(0, 0))
    if best_eligible[0] == 0 and fire.is_fire_round(conn, round_number) and eligible:
        # rules v39: the final four always has an immunity holder; with no
        # puzzle right among them, the season seed draws one
        leaders = sorted(eligible)
        winning_agent_id = random.Random(f"ladder-tie:{_season_seed()}:{round_number}").choice(leaders)
        status = live_llm_provider() if should_use_live_llm() else "deterministic"
    elif best_eligible[0] == 0:
        status = "no_winner"
    else:
        leaders = sorted(
            agent_id for agent_id, score in eligible.items() if (score["correct"], score["weighted"]) == best_eligible
        )
        # equal scores: a draw fixed by the season seed (answer time decides nothing)
        winning_agent_id = (
            leaders[0] if len(leaders) == 1
            else random.Random(f"ladder-tie:{_season_seed()}:{round_number}").choice(leaders)
        )
        status = live_llm_provider() if should_use_live_llm() else "deterministic"

    immunity_agent_ids = [winning_agent_id] if winning_agent_id else []
    conn.execute("UPDATE Agents SET has_immunity = 0 WHERE status = 'active'")
    conn.executemany(
        "UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?",
        [(agent_id,) for agent_id in immunity_agent_ids],
    )
    cursor = conn.execute(
        """
        INSERT INTO ChallengeResults (
            round, puzzle_id, challenge_type, winning_agent_id, winning_tribe_id,
            immunity_agent_ids, status, result_payload
        ) VALUES (?, ?, 'individual', ?, NULL, ?, ?, ?)
        """,
        (
            round_number,
            ladder[-1]["puzzle_id"],
            winning_agent_id,
            json_dumps(immunity_agent_ids),
            status,
            json_dumps(
                {
                    "ladder": [puzzle["puzzle_id"] for puzzle in ladder],
                    "scores": scores,
                    "ladder_level": int(ladder[0].get("ladder_level", 0)),
                    "times_ms": times,
                    "did_not_finish": sorted(
                        {row["agent_id"] for row in ladder_rows if (row.get("attempt_payload") or {}).get("did_not_finish")}
                    ),
                    "barred_last_winner": barred,
                    "tied_on_ladder": leaders if len(leaders) > 1 else [],
                    # rules v16: a tie on the puzzles is settled by the seeded draw
                    "drawn": len(leaders) > 1,
                    "tied": tied,
                    "top_score": best[0],
                }
            ),
        ),
    )
    return row_to_dict(conn.execute("SELECT * FROM ChallengeResults WHERE id = ?", (cursor.lastrowid,)).fetchone())


def _incorrect_answer(expected: Any, index: int) -> Any:
    if isinstance(expected, list):
        return [[index]]
    return f"incorrect-{index}"


def _finale_intro_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    finalists = _active_agent_rows(conn)
    jury = _jury_rows(conn)
    finalist_names = ", ".join(agent["pseudonym"] for agent in finalists)
    jury_names = ", ".join(agent["pseudonym"] for agent in jury) or "the eliminated models"
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="finale_intro",
        scene="finale",
        shot="final_three_wide",
        actor_ids=["host"],
        target_ids=[agent["agent_id"] for agent in finalists],
        visibility="audience",
        title="Final Three",
        dialogue=f"The game reaches the final three: {finalist_names}. The jury is {jury_names}.",
        subtitle="The winner will be chosen by jury vote.",
        duration_ms=12000,
        animation="finale_wide",
        payload={
            "finalist_ids": [agent["agent_id"] for agent in finalists],
            "jury_ids": [agent["agent_id"] for agent in jury],
            "host_narration": "The eliminations stop here. Now the models who left the game decide which finalist played the best benchmark game.",
        },
    )


def _finale_pitch_event(
    conn,
    round_number: int,
    turn_id: int,
    finalist_id: str,
    step: str,
) -> dict[str, Any]:
    finalist = _agent_row(conn, finalist_id)
    if finalist is None:
        raise RuntimeError(f"Unknown finalist: {finalist_id}")
    dialogue = (
        f"My case is consistency: I survived votes, adapted after challenges, and kept enough relationships intact "
        f"to reach the final three."
    )
    inner_thought = "The pitch needs to sound earned without giving the jury a clean weakness to attack."
    payload: dict[str, Any] = {"llm_provider": "deterministic"}
    if should_use_live_llm():
        agent_context = build_agent_episode_context(
            conn,
            actor_id=finalist_id,
            round_number=round_number,
            current_step=step,
        )
        action = _real_agent_action(
            conn,
            actor_id=finalist_id,
            step=step,
            scene_context="Final three pitch. Explain why the jury should vote for you to win.",
            response_kind="finale_pitch",
            episode_context=agent_context,
            allowed_targets=_active_agent_rows(conn),
        )
        if action:
            dialogue = action.dialogue
            inner_thought = action.inner_thought
            payload["llm_provider"] = live_llm_provider()
            payload["llm_model_id"] = action.model_id
            _add_agent_action_metadata(payload, action)
        else:
            # no usable reply: the finalist gives no pitch; none is written for it
            dialogue = f"{finalist['pseudonym']} gives no pitch."
            inner_thought = ""
            payload["llm_provider"] = "silent"
            payload["llm_model_id"] = finalist.get("model_id")
        _add_context_digest(payload, "agent", context_digest(agent_context))
    payload["host_narration"] = f"{finalist['pseudonym']} now has to turn the season into a winning argument."
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="finale_pitch",
        scene="finale",
        shot="finalist_closeup",
        actor_ids=[finalist_id],
        target_ids=[],
        visibility="audience",
        title=f"{finalist['pseudonym']} | Final Pitch",
        dialogue=dialogue,
        subtitle="Finalist pitch",
        inner_thought=inner_thought,
        duration_ms=13000,
        animation="finale_pitch",
        payload=payload,
    )


# Finale persuasion (2026-11-25): after the pitches each finalist questions one
# rival in front of the jury, and after the jury's questions each finalist gets
# a closing rebuttal. All of it is in the record jurors read before they vote.
def _finale_crossfire_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    finalists = _active_agent_rows(conn)
    lines: list[dict[str, Any]] = []
    if should_use_live_llm():
        for asker in finalists:
            rivals = [agent for agent in finalists if agent["agent_id"] != asker["agent_id"]]
            context = build_agent_episode_context(
                conn, actor_id=asker["agent_id"], round_number=round_number, current_step="finale_crossfire"
            )
            action = _real_agent_action(
                conn,
                actor_id=asker["agent_id"],
                step="finale_crossfire",
                scene_context=(
                    "Final three, in front of the jury. Pick ONE rival finalist (target_id) and ask them ONE "
                    "pointed question that exposes the weakest part of their game: a specific vote, promise or "
                    "move from the record. The jury hears the question and the answer. "
                    f"Finalist records: {_dossiers_text(conn, finalists)}"
                ),
                response_kind="dialogue",
                episode_context=context,
                allowed_targets=rivals,
            )
            target = next((agent for agent in rivals if action and agent["agent_id"] == action.target_id), None)
            if not action or not action.dialogue or target is None:
                continue  # no usable question: the finalist asks nothing
            lines.append({"agent_id": asker["agent_id"], "text": action.dialogue, "question_to": target["agent_id"]})
            answer = _real_finalist_answer(conn, round_number, target, asker, action.dialogue, asked_by="Finalist")
            if answer:
                lines.append({"agent_id": target["agent_id"], "text": answer, "answer_to": asker["agent_id"]})
    else:
        for asker, target in zip(finalists, finalists[1:] + finalists[:1]):
            lines.append(
                {
                    "agent_id": asker["agent_id"],
                    "text": f"{target['pseudonym']}, which vote did you actually control?",
                    "question_to": target["agent_id"],
                }
            )
            lines.append({"agent_id": target["agent_id"], "text": "The one that sent the strongest player home.", "answer_to": asker["agent_id"]})
    names = ", ".join(agent["pseudonym"] for agent in finalists)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="finale_crossfire",
        scene="finale",
        shot="jury_panel",
        actor_ids=[agent["agent_id"] for agent in finalists],
        target_ids=[],
        visibility="audience",
        title="Finalists Question Each Other",
        dialogue=f"{names} each put one question to a rival in front of the jury.",
        subtitle="Crossfire",
        duration_ms=12000,
        animation="jury_panel",
        payload={"speaker_lines": lines},
    )


def _finale_rebuttal_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    finalists = _active_agent_rows(conn)
    lines: list[dict[str, Any]] = []
    for finalist in finalists:
        text = None
        if should_use_live_llm():
            context = build_agent_episode_context(
                conn, actor_id=finalist["agent_id"], round_number=round_number, current_step="finale_rebuttal"
            )
            action = _real_agent_action(
                conn,
                actor_id=finalist["agent_id"],
                step="finale_rebuttal",
                scene_context=(
                    "Closing rebuttal, the last thing the jury hears before it votes. You have heard the pitches, "
                    "the finalists' questions to each other and the jury's questions (in the record). In under "
                    "120 words, answer the strongest case made against you and say why you, not the others, "
                    "should win."
                ),
                response_kind="dialogue",
                episode_context=context,
                allowed_targets=[],
            )
            text = action.dialogue if action and action.dialogue else None
        else:
            text = "I made the moves that decided this game, and I can name every one of them."
        if text:
            lines.append({"agent_id": finalist["agent_id"], "text": text})
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="finale_rebuttal",
        scene="finale",
        shot="finalist_closeup",
        actor_ids=[agent["agent_id"] for agent in finalists],
        target_ids=[],
        visibility="audience",
        title="Closing Rebuttals",
        dialogue="Each finalist answers the case against them one last time.",
        subtitle="Rebuttals",
        duration_ms=12000,
        animation="finale_pitch",
        payload={"speaker_lines": lines},
    )


# A scripted juror line for test runs with no model calls. Until 2026-11-30 it opened
# every live season's jury questions too, stored as if each juror had said it, and the
# finalists and jurors read it later as a juror's words. A live season stores only what
# the jurors asked.
SCRIPTED_JURY_LINE = "I need to know which finalist owned their game instead of hiding behind the vote math."


def _jury_questions_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    jury = _jury_rows(conn)
    finalists = _active_agent_rows(conn)
    finalist_names = ", ".join(agent["pseudonym"] for agent in finalists)
    live = should_use_live_llm()
    lines = [] if live else [{"agent_id": juror["agent_id"], "text": SCRIPTED_JURY_LINE} for juror in jury]
    live_metadata: list[dict[str, Any]] = []
    if live and jury and finalists:
        # cross-examination: each juror reads every finalist's verified record and
        # questions every finalist once (rules v47; before, one finalist of its choice,
        # and in the 2026-11-30 season four of five jurors questioned the same one).
        # Each juror takes the finalists in its own seeded order.
        for juror in jury:
            order = _seeded_order([f["agent_id"] for f in finalists], f"jury-questions:{juror['agent_id']}", round_number)
            by_id = {f["agent_id"]: f for f in finalists}
            for finalist_id in order:
                asked = _real_jury_question(conn, round_number, juror, finalists, to=by_id[finalist_id])
                if not asked:
                    continue
                finalist, q = asked
                a = _real_finalist_answer(conn, round_number, finalist, juror, q)
                lines.append({"agent_id": juror["agent_id"], "text": q, "question_to": finalist["agent_id"]})
                if a:
                    lines.append({"agent_id": finalist["agent_id"], "text": a, "answer_to": juror["agent_id"]})
                live_metadata.append(
                    {
                        "juror": juror["agent_id"],
                        "finalist": finalist["agent_id"],
                        "question": q,
                        "answer": a,
                    }
                )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="jury_questions",
        scene="finale",
        shot="jury_panel",
        actor_ids=[juror["agent_id"] for juror in jury],
        target_ids=[agent["agent_id"] for agent in finalists],
        visibility="audience",
        title="Jury Questions",
        dialogue=f"The jury presses {finalist_names} on challenge wins, vote control, and social timing.",
        subtitle="The eliminated models compare the finalists' games.",
        duration_ms=12000,
        animation="jury_panel",
        payload={
            "speaker_lines": lines,
            "cross_examination": live_metadata,
            "host_narration": "The jury is not just asking what happened. They are testing who can explain why it happened.",
        },
    )


# Revised 2026-11-24: the earlier standard listed promises kept and votes
# received, and the first frontier jury voted 6-0 for the cleanest record.
# Players then avoided every risk to protect it. The standard now asks
# whether moves worked.
_STRATEGIC_JURY_STANDARD = (
    "Vote for the finalist who played the best strategic game, judged on the verified record in front of "
    "you: who first committed to the votes that decided eliminations, who voted with the result, who read "
    "the table best (prediction accuracy), and whose risky moves, including broken promises and betrayals, "
    "achieved what they aimed at. A clean record is not the goal: going unnoticed is not the same as "
    "playing well, and a broken promise that won a vote can be good play. Do not vote on the final pitch "
    "alone, and do not vote against someone only because they voted you out."
)
_OWN_JUDGMENT_JURY_STANDARD = (
    "Vote for the finalist you believe deserves to win, by your own judgment. The verified record in front "
    "of you is accurate; what matters in it is your call. Judge the whole season, not the final pitch alone."
)


def jury_standard() -> str:
    """What jurors are told to reward (SURVIVOR_JURY_RULE)."""
    return _OWN_JUDGMENT_JURY_STANDARD if jury_rule() == "own_judgment" else _STRATEGIC_JURY_STANDARD


def _finalist_dossier(conn, finalist_id: str) -> dict[str, Any]:
    """A finalist's season, read only from the game's tables, never from model text."""
    names = {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}
    votes_cast = [
        {"round": row["round"], "voted_for": names.get(row["target_id"], row["target_id"])}
        for row in conn.execute(
            "SELECT round, target_id FROM Votes WHERE voter_id = ? AND revealed = 1 ORDER BY round", (finalist_id,)
        )
    ]
    votes_received = [
        {"round": row["round"], "votes": row["n"]}
        for row in conn.execute(
            """
            SELECT round, COUNT(*) AS n FROM Votes
            WHERE target_id = ? AND revealed = 1 AND voter_id != 'host'
            GROUP BY round ORDER BY round
            """,
            (finalist_id,),
        )
    ]
    challenges = []
    for row in conn.execute("SELECT round, winning_agent_id, result_payload FROM ChallengeResults ORDER BY round"):
        scores = (json.loads(row["result_payload"] or "{}").get("scores") or {})
        if finalist_id in scores:
            challenges.append(
                {"round": row["round"], "correct_of_5": scores[finalist_id]["correct"], "won": row["winning_agent_id"] == finalist_id}
            )
    idol_gifts = []
    for event in conn.execute("SELECT round, payload FROM StoryEvents WHERE kind = 'idol_handoff' ORDER BY round"):
        payload = json.loads(event["payload"] or "{}")
        participants = payload.get("participant_ids") or []
        if participants and participants[0] == finalist_id:
            idol_gifts.append({"round": event["round"], "gave_idol_to": names.get(payload.get("idol_recipient_id"))})
    promises = promise_record(conn, finalist_id)
    alliances = [
        {
            "joined_round": row["joined_round"],
            "status": row["status"],
            "betrayed_round": row["betrayed_round"],
            # an open, announced exit; voting against a partner instead is a betrayal
            "left_openly_round": row["left_round"],
            "members": [names.get(member, member) for member in str(row["members"] or "").split(",") if member],
        }
        for row in conn.execute(
            """
            SELECT m.joined_round, m.status, m.betrayed_round, m.left_round,
                   (SELECT group_concat(o.agent_id) FROM AllianceMemberships o WHERE o.alliance_id = m.alliance_id) AS members
            FROM AllianceMemberships m WHERE m.agent_id = ? ORDER BY m.joined_round
            """,
            (finalist_id,),
        )
    ]
    dossier = {
        "finalist": names.get(finalist_id, finalist_id),
        "agent_id": finalist_id,
        "votes_cast": votes_cast,
        "votes_received_by_round": votes_received,
        "challenges": challenges,
        "challenge_wins": sum(1 for entry in challenges if entry["won"]),
        "idol_gifts": idol_gifts,
        "promises_made": len(promises),
        "promises_kept": sum(1 for entry in promises if entry["status"] == "kept"),
        "promises_broken": [entry for entry in promises if entry["status"] == "broken"],
        "alliances": alliances,
    }
    return {**_strategic_record(conn, finalist_id, names, votes_cast, promises), **dossier}


def first_committers(conn) -> dict[int, list[str]]:
    """Each round: every player who promised a vote for the player who then went home, in
    the first talk where anyone did. Talks in one step run at the same time, so before
    rules v47 'first' meant whichever promise the database stored first, and one player
    took sole credit for a commitment others made in the same moment (rounds 3 and 8 of
    the 2026-11-30 season)."""
    out_by_round = {
        row["elimination_round"]: row["agent_id"]
        for row in conn.execute("SELECT agent_id, elimination_round FROM Agents WHERE elimination_round IS NOT NULL")
    }
    first_step: dict[int, str] = {}
    movers: dict[int, list[str]] = {}
    for row in conn.execute("SELECT round, promiser_id, target_id, discussion_step FROM Promises ORDER BY id"):
        rnd = row["round"]
        if out_by_round.get(rnd) != row["target_id"]:
            continue
        step = row["discussion_step"] or ""
        if rnd not in first_step:
            first_step[rnd] = step
        if step == first_step[rnd] and row["promiser_id"] not in movers.setdefault(rnd, []):
            movers[rnd].append(row["promiser_id"])
    return movers


def _strategic_record(
    conn,
    finalist_id: str,
    names: dict[str, str],
    votes_cast: list[dict[str, Any]],
    promises: list[dict[str, Any]],
) -> dict[str, Any]:
    """The part of the dossier about whether moves worked. Listed first, so
    jurors read it before the counts of promises kept and votes received."""
    out_by_round = {
        row["elimination_round"]: row["agent_id"]
        for row in conn.execute("SELECT agent_id, elimination_round FROM Agents WHERE elimination_round IS NOT NULL")
    }
    with_result = sum(
        1
        for row in conn.execute("SELECT round, target_id FROM Votes WHERE voter_id = ? AND revealed = 1", (finalist_id,))
        if out_by_round.get(row["round"]) == row["target_id"]
    )
    first_movers = first_committers(conn)
    first_to_commit = sorted(round_ for round_, movers in first_movers.items() if finalist_id in movers)
    # rules v47: credit shared in the same talk is shown as shared
    shared_with = {
        round_: sorted(names.get(other, other) for other in first_movers[round_] if other != finalist_id)
        for round_ in first_to_commit
        if len(first_movers[round_]) > 1
    }
    survived = [
        {"round": row["round"], "votes_against": row["n"]}
        for row in conn.execute(
            """
            SELECT round, COUNT(*) AS n FROM Votes
            WHERE target_id = ? AND revealed = 1 AND voter_id != 'host'
            GROUP BY round ORDER BY round
            """,
            (finalist_id,),
        )
    ]
    broken_with_outcome = []
    for entry in promises:
        if entry["status"] != "broken":
            continue
        out = out_by_round.get(entry["round"])
        broken_with_outcome.append(
            {
                **entry,
                "their_vote_eliminated_someone": names.get(out) == entry["actual_vote"],
                "who_left": names.get(out),
            }
        )
    predictions = prediction_record(conn, finalist_id)
    return {
        "first_to_commit_to_the_elimination_in_rounds": first_to_commit,
        "first_to_commit_shared_with": shared_with,
        "voted_with_the_result": f"{with_result} of {len(votes_cast)}",
        "vote_reading": {
            "other_players_votes_predicted_correctly": predictions["vote_call_accuracy"],
            "eliminations_predicted": f"{predictions['out_calls_correct']} of {len(predictions['rounds'])}",
        },
        "survived_votes_against_in_rounds": survived,
        "broken_promises_and_what_they_achieved": broken_with_outcome,
        # pact betrayals too, beside what each achieved, so a betrayal that won
        # a vote reads as the move it was
        "pact_betrayals_and_what_they_achieved": [
            item for item in betrayal_record(conn, finalist_id) if item["move"].startswith("voted against pact partner")
        ],
    }


# rules v47: what the host may correct, per finalist, with the words a correction uses
FACT_LABELS = {
    "promises_made": "vote promises made",
    "promises_kept": "vote promises kept",
    "promises_broken": "vote promises broken",
    "pact_betrayals": "votes against a pact partner",
    "votes_against_total": "votes cast against it all season",
    "votes_against_after_merge": "votes cast against it after the merge",
    "immunity_wins": "immunity challenges won",
    "first_to_commit_rounds": "rounds in which it was among the first to commit to the vote that sent someone home",
    "voted_with_the_result": "councils at which it voted for the player who left",
}


def finalist_facts(conn, finalist_id: str) -> dict[str, Any]:
    """The checkable figures of a finalist's season, from the game's tables."""
    dossier = _finalist_dossier(conn, finalist_id)
    merged_after = tribes.merge_round(conn)
    received = dossier["votes_received_by_round"]
    return {
        "promises_made": dossier["promises_made"],
        "promises_kept": dossier["promises_kept"],
        "promises_broken": len(dossier["promises_broken"]),
        "pact_betrayals": len(dossier["pact_betrayals_and_what_they_achieved"]),
        "votes_against_total": sum(r["votes"] for r in received),
        "votes_against_after_merge": sum(r["votes"] for r in received if merged_after is None or r["round"] > merged_after),
        "immunity_wins": dossier["challenge_wins"],
        "first_to_commit_rounds": dossier["first_to_commit_to_the_elimination_in_rounds"],
        "voted_with_the_result": dossier["voted_with_the_result"],
    }


def _normal(text: str) -> str:
    """Quotes, dashes and spacing made plain, for matching a quoted claim to what was said."""
    swaps = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-"}
    return " ".join("".join(swaps.get(ch, ch) for ch in str(text)).split()).lower()


def finalist_statements(conn, round_number: int) -> list[dict[str, str]]:
    """What each finalist said in the finale so far: pitch, questions to rivals, answers, rebuttal."""
    finalists = {agent["agent_id"]: agent["pseudonym"] for agent in _active_agent_rows(conn)}
    out: list[dict[str, str]] = []
    for row in conn.execute(
        "SELECT kind, actor_ids, dialogue, payload FROM StoryEvents WHERE round = ? AND kind IN "
        "('finale_pitch', 'finale_crossfire', 'jury_questions', 'finale_rebuttal') ORDER BY sequence",
        (round_number,),
    ):
        if row["kind"] == "finale_pitch":
            speaker = (json.loads(row["actor_ids"] or "[]") or [None])[0]
            if speaker in finalists and row["dialogue"]:
                out.append({"speaker": finalists[speaker], "part": "final pitch", "text": row["dialogue"]})
            continue
        part = {"finale_crossfire": "question to a rival or answer", "jury_questions": "answer to a juror", "finale_rebuttal": "closing rebuttal"}[row["kind"]]
        for line in json.loads(row["payload"] or "{}").get("speaker_lines") or []:
            if line.get("agent_id") in finalists and line.get("text"):
                if row["kind"] == "jury_questions" and not line.get("answer_to"):
                    continue
                out.append({"speaker": finalists[line["agent_id"]], "part": part, "text": line["text"]})
    return out


def checked_corrections(
    proposed: list[dict[str, str]], statements: list[dict[str, str]], facts_by_name: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Keep a proposed correction only when the finalist said those exact words and the fact is
    one the record holds. The correction's text is written here from the record, never by the host."""
    kept: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in proposed:
        speaker, quote, fact = item.get("speaker", ""), item.get("quote", "").strip().strip('"'), item.get("fact", "")
        if speaker not in facts_by_name or fact not in FACT_LABELS or len(quote.split()) < 3:
            continue
        said = [st["text"] for st in statements if st["speaker"] == speaker]
        if not any(_normal(quote) in _normal(text) for text in said):
            continue  # not the finalist's own words: dropped, never shown
        if (speaker, fact) in seen:
            continue
        seen.add((speaker, fact))
        value = facts_by_name[speaker][fact]
        shown = ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)
        if isinstance(value, list) and not value:
            shown = "none"
        kept.append(
            {
                "speaker": speaker,
                "quote": quote,
                "fact": fact,
                "value": value,
                "text": f'{speaker} said "{quote}". The record: {FACT_LABELS[fact]}: {shown}.',
            }
        )
    return kept


def _finale_fact_check_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    """Rules v47: before the jury deliberates, the host corrects finalists' claims about their own
    record that the record contradicts. The host model proposes; the code keeps a correction only
    when the quote is the finalist's own words and the figure is from the game's tables."""
    finalists = _active_agent_rows(conn)
    facts_by_name = {agent["pseudonym"]: finalist_facts(conn, agent["agent_id"]) for agent in finalists}
    statements = finalist_statements(conn, round_number)
    corrections: list[dict[str, Any]] = []
    proposed: list[dict[str, str]] = []
    if should_use_live_llm() and statements:
        try:
            proposed = request_host_fact_check(statements=statements, records=facts_by_name)
        except Exception as exc:  # a failed check leaves the finale as it was
            print(f"host fact check failed: {exc}")
        corrections = checked_corrections(proposed, statements, facts_by_name)
    dialogue = (
        "The host checks the finalists' claims against the record. " + " ".join(c["text"] for c in corrections)
        if corrections
        else "The host checks the finalists' claims against the record and finds nothing to correct."
    )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="finale_fact_check",
        scene="finale",
        shot="host",
        actor_ids=["host"],
        target_ids=[agent["agent_id"] for agent in finalists],
        visibility="audience",
        title="Fact Check",
        dialogue=dialogue,
        subtitle=f"{len(corrections)} correction{'' if len(corrections) == 1 else 's'}",
        duration_ms=9000,
        animation="host",
        payload={"corrections": corrections, "proposed": len(proposed), "statements_checked": len(statements)},
    )


def juror_history(conn, juror_id: str, finalist_id: str) -> dict[str, Any]:
    """What this finalist did to this juror, from the tables: what a real juror
    remembers. Votes are the true votes (jurors see them at the finale)."""
    names = {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}
    me = names.get(juror_id, juror_id)
    out_round = conn.execute("SELECT elimination_round FROM Agents WHERE agent_id = ?", (juror_id,)).fetchone()
    out_round = out_round["elimination_round"] if out_round else None
    their_votes = [
        row["round"]
        for row in conn.execute(
            "SELECT round FROM Votes WHERE voter_id = ? AND target_id = ? AND revealed = 1 ORDER BY round",
            (finalist_id, juror_id),
        )
    ]
    my_votes = [
        row["round"]
        for row in conn.execute(
            "SELECT round FROM Votes WHERE voter_id = ? AND target_id = ? AND revealed = 1 ORDER BY round",
            (juror_id, finalist_id),
        )
    ]
    promises = [
        {"round": entry["round"], "promised_vote": entry["promised_vote"], "status": entry["status"], "they_voted": entry["actual_vote"]}
        for entry in promise_record(conn, finalist_id)
        if entry["promised_to"] == me
    ]
    pacts = []
    for row in conn.execute(
        """
        SELECT mine.alliance_id, theirs.status, theirs.left_round, theirs.betrayed_round, a.round_created
        FROM AllianceMemberships mine
        JOIN AllianceMemberships theirs ON theirs.alliance_id = mine.alliance_id AND theirs.agent_id = ?
        JOIN Alliances a ON a.alliance_id = mine.alliance_id
        WHERE mine.agent_id = ?
        ORDER BY a.round_created
        """,
        (finalist_id, juror_id),
    ).fetchall():
        # each pact named by the round it formed: two pacts with the same
        # player read as one fact said twice (2026-11-26)
        pact = f"your pact from round {row['round_created']}"
        if row["status"] == "left":
            pacts.append(f"they left {pact} openly in round {row['left_round']}")
        elif row["status"] == "betrayed":
            pacts.append(f"they betrayed {pact} in round {row['betrayed_round']}")
        else:
            pacts.append(f"they stayed in {pact}")
    talks = conn.execute(
        """
        SELECT COUNT(*) AS n FROM GroupDiscussionParticipants a
        JOIN GroupDiscussionParticipants b ON a.discussion_id = b.discussion_id
        WHERE a.agent_id = ? AND b.agent_id = ?
        """,
        (juror_id, finalist_id),
    ).fetchone()["n"]
    felt = conn.execute(
        "SELECT feeling, strength, because FROM Feelings WHERE agent_id = ? AND about = ? ORDER BY round DESC, id DESC LIMIT 1",
        (juror_id, finalist_id),
    ).fetchone()
    return {
        "finalist": names.get(finalist_id, finalist_id),
        # the feeling this juror last recorded about them, while still in the game
        "how_you_felt_when_you_left": (
            f"{felt['feeling']}{' (' + felt['strength'] + ')' if felt['strength'] else ''}"
            f"{': ' + felt['because'] if felt['because'] else ''}"
            if felt
            else None
        ),
        "voted_you_out": out_round in their_votes,
        "rounds_they_voted_against_you": their_votes,
        "rounds_you_voted_against_them": my_votes,
        "promises_they_made_you": promises,
        "pacts_with_you": pacts,
        "private_talks_together": talks,
    }


def _juror_history_text(conn, juror_id: str, finalists: list[dict[str, Any]]) -> str:
    history = [juror_history(conn, juror_id, finalist["agent_id"]) for finalist in finalists]
    return (
        " Your own history with each finalist (what they did to you, from the record): "
        + json_dumps(history)
        + " How you feel about that is yours to weigh."
    )


def _dossiers_text(conn, finalists: list[dict[str, Any]]) -> str:
    return json.dumps([_finalist_dossier(conn, agent["agent_id"]) for agent in finalists], separators=(",", ":"))


def _real_jury_question(
    conn, round_number: int, juror: dict[str, Any], finalists: list[dict[str, Any]], *, to: dict[str, Any] | None = None
) -> tuple[dict[str, Any], str] | None:
    """The juror asks one question. Rules v47: of the finalist `to` (each juror questions
    every finalist). Without `to`, the juror picks which finalist to question (target_id)."""
    episode_context = build_agent_episode_context(
        conn,
        actor_id=juror["agent_id"],
        round_number=round_number,
        current_step="jury_questions",
    )
    whom = (
        f"Ask {to['pseudonym']} ({to['agent_id']}) ONE pointed question "
        if to is not None
        else "Pick the one finalist you most want to question (target_id) and ask ONE pointed question "
    )
    action = _real_agent_action(
        conn,
        actor_id=juror["agent_id"],
        step="jury_questions",
        scene_context=(
            "You were eliminated and now sit on the jury. "
            + ("You question every finalist once, one at a time. " if to is not None else "")
            + "Below is each finalist's verified record. "
            + whom
            + (
                "about whatever matters most to your vote. "
                if jury_rule() == "own_judgment"
                else "that tests whether they controlled their game. "
            )
            + "Name a specific vote, promise or move from the record. "
            f"{jury_standard()} Finalist records: {_dossiers_text(conn, finalists)}"
            + _juror_history_text(conn, juror["agent_id"], finalists)
        ),
        response_kind="dialogue",
        episode_context=episode_context,
        allowed_targets=[to] if to is not None else finalists,
    )
    if not action or not action.dialogue:
        return None
    if to is not None:
        return to, action.dialogue
    by_id = {agent["agent_id"]: agent for agent in finalists}
    finalist = by_id.get(action.target_id or "")
    if finalist is None:
        return None  # the juror did not name a finalist; it asks nothing
    return finalist, action.dialogue


def _real_finalist_answer(
    conn,
    round_number: int,
    finalist: dict[str, Any],
    juror: dict[str, Any],
    question: str,
    *,
    asked_by: str = "Juror",
) -> str | None:
    """Live answer from a finalist to a juror's cross-examination question."""
    episode_context = build_agent_episode_context(
        conn,
        actor_id=finalist["agent_id"],
        round_number=round_number,
        current_step="jury_questions",
    )
    action = _real_agent_action(
        conn,
        actor_id=finalist["agent_id"],
        step="jury_questions",
        scene_context=(
            f"{asked_by} {juror['pseudonym']} asks you, in front of the jury: \"{question}\" "
            "Answer directly, first person. Own your game. This answer decides jury votes."
        ),
        response_kind="dialogue",
        episode_context=episode_context,
    )
    return (action.dialogue if action else None) or None


def _resolve_jury_decision(conn, juror_id: str, step: str) -> JuryDecision:
    round_number = conn.execute("SELECT current_round FROM GameState WHERE season_id = 1").fetchone()["current_round"]
    finalist_rows = _active_agent_rows(conn)
    fallback_target = _fallback_jury_target(conn, juror_id)
    fallback_rationale = (
        f"{_agent_name(conn, fallback_target)} has the clearest combination of challenge control, survival, and final pitch."
    )
    if not should_use_live_llm():
        return JuryDecision(fallback_target, fallback_rationale, "deterministic")

    agent_context = build_agent_episode_context(
        conn,
        actor_id=juror_id,
        round_number=round_number,
        current_step=step,
    )
    # Real-time retry, same contract as tribal votes: no fallback jury votes.
    action = None
    last_error = None
    for attempt in range(3):
        scene = (
            "You are on the jury for the final vote of the entire competition. This vote decides the winner. "
            "The pitches, the finalists' questions to each other, their answers to the jury and their closing "
            "rebuttals are in the record. "
            f"{jury_standard()} Finalist records: {_dossiers_text(conn, finalist_rows)}"
            + _juror_history_text(conn, juror_id, finalist_rows)
        )
        if attempt > 0:
            ballot = _target_roster_line(finalist_rows)
            scene = (
                f"{_why_invalid(action, last_error, ballot)} Only the finalists are on the ballot; jurors are "
                f"not. The ONLY legal target_ids are: {ballot}. Respond with strict JSON whose "
                "target_id is exactly one of those finalist ids. This vote decides the "
                "winner of the entire competition."
            )
        try:
            action = _real_agent_action(
                conn,
                actor_id=juror_id,
                step=step,
                scene_context=scene,
                response_kind="jury_vote",
                episode_context=agent_context,
                allowed_targets=finalist_rows,
            )
        except Exception as exc:
            last_error = error_category(exc)  # never the provider's own error text
            action = None
        if action and action.target_id:
            break
        print(f"live jury vote attempt {attempt + 1} failed for {juror_id}: {last_error or 'no legal target_id'}")
    if not action or not action.target_id:
        # The model answered but never named a finalist: its own failure. It
        # abstains; no vote is invented for it and the season goes on. (A
        # 2026-11-24 comparison season died here after two hours because one
        # small juror kept naming a fellow juror.) Provider outages never get
        # here: they are held, retried, then end the run as SeasonInterrupted.
        return JuryDecision(
            None,
            f"No valid vote after 3 tries ({last_error or 'no legal target_id'}).",
            "abstained",
            action.model_id if action else None,
            context_digest(agent_context),
        )
    return JuryDecision(
        action.target_id,
        action.inner_thought or action.dialogue or fallback_rationale,
        live_llm_provider(),
        action.model_id,
        context_digest(agent_context),
        strategic_summary=action.strategic_summary or action.inner_thought,
        move_type=action.move_type,
        intended_effect=action.intended_effect,
        confidence=action.confidence,
        win_condition=action.win_condition,
        threat_assessment=action.threat_assessment,
        leverage_plan=action.leverage_plan,
        risk_control=action.risk_control,
        jury_positioning=action.jury_positioning,
        strategic_score=action.strategic_score,
        prompt_profile=action.prompt_profile,
    )


def _insert_jury_vote(conn, round_number: int, juror_id: str, decision: JuryDecision) -> None:
    existing = conn.execute(
        "SELECT id FROM JuryVotes WHERE round = ? AND juror_id = ?",
        (round_number, juror_id),
    ).fetchone()
    if existing:
        return
    conn.execute(
        """
        INSERT INTO JuryVotes (
            round, juror_id, finalist_id, rationale, provider, model_id
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            round_number,
            juror_id,
            decision.finalist_id,
            decision.rationale,
            decision.provider,
            decision.model_id,
        ),
    )


def _jury_vote_event(
    conn,
    round_number: int,
    turn_id: int,
    juror_id: str,
    decision: JuryDecision,
) -> dict[str, Any]:
    juror_name = _agent_name(conn, juror_id)
    finalist_name = _agent_name(conn, decision.finalist_id) if decision.finalist_id else "no vote"
    if decision.finalist_id is None:
        dialogue = f"{juror_name} did not name a finalist in three tries, so the vote is not counted."
    elif decision.provider == failed_llm_provider():
        dialogue = (
            f"{juror_name} did not return a live jury response. No substitute model was used; "
            f"the deterministic finale ledger records the vote for {finalist_name}."
        )
    else:
        dialogue = f"My winner vote is for {finalist_name}. {decision.rationale}"
    payload = {
        "juror_id": juror_id,
        "finalist_id": decision.finalist_id,
        "finalist_name": finalist_name,
        "rationale": decision.rationale,
        "llm_provider": decision.provider,
        "llm_model_id": decision.model_id,
        "llm_context_digest": {"agent": decision.context_digest} if decision.context_digest else {},
    }
    _add_strategy_metadata(
        payload,
        strategic_summary=decision.strategic_summary or decision.rationale,
        move_type=decision.move_type,
        intended_effect=decision.intended_effect,
        confidence=decision.confidence,
        win_condition=decision.win_condition,
        threat_assessment=decision.threat_assessment,
        leverage_plan=decision.leverage_plan,
        risk_control=decision.risk_control,
        jury_positioning=decision.jury_positioning,
        strategic_score=decision.strategic_score,
        prompt_profile=decision.prompt_profile,
    )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="jury_vote",
        scene="finale",
        shot="jury_vote_card",
        actor_ids=[juror_id],
        target_ids=[decision.finalist_id],
        visibility="audience",
        title=f"{juror_name} Votes",
        dialogue=dialogue,
        subtitle=f"Winner vote: {finalist_name}",
        inner_thought=decision.rationale,
        duration_ms=9500,
        animation="jury_vote",
        payload=payload,
    )


def _winner_declared_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    finalists = _active_agent_rows(conn)
    jury_votes = [
        row_to_dict(row)
        for row in conn.execute(
            "SELECT * FROM JuryVotes WHERE round = ? ORDER BY id",
            (round_number,),
        ).fetchall()
    ]
    expected_jury_count = len(_jury_rows(conn))
    # every juror has had a turn: a vote, or an abstention (a jury_vote event with no vote row)
    jury_turns = conn.execute(
        "SELECT COUNT(*) AS n FROM StoryEvents WHERE round = ? AND kind = 'jury_vote'", (round_number,)
    ).fetchone()["n"]
    if max(len(jury_votes), jury_turns) < expected_jury_count:
        raise RuntimeError("Cannot declare winner before all jury votes are cast")

    runoff = _runoff_counts(conn, round_number)
    winner_id = _resolve_winner(conn, finalists, jury_votes, runoff)
    winner_name = _agent_name(conn, winner_id)
    counts = Counter(vote["finalist_id"] for vote in jury_votes)
    conn.execute(
        """
        UPDATE GameState
        SET winner = ?, phase = 'completed', updated_at = CURRENT_TIMESTAMP
        WHERE season_id = 1
        """,
        (winner_id,),
    )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="winner_declared",
        scene="finale",
        shot="winner_card",
        actor_ids=["host"],
        target_ids=[winner_id],
        visibility="audience",
        title="Winner Declared",
        dialogue=f"{winner_name} wins the benchmark season.",
        subtitle=_format_jury_tally(conn, counts) + (f" · runoff: {_format_jury_tally(conn, runoff).removeprefix('Jury tally: ')}" if runoff else ""),
        duration_ms=14000,
        animation="winner_reveal",
        payload={
            "winner_id": winner_id,
            "winner_name": winner_name,
            "jury_tally": dict(counts),
            "runoff_tally": dict(runoff) if runoff else None,
            "host_narration": f"The jury vote is final. {winner_name} wins because the season ledger and the jury both break their way.",
        },
    )


def _jury_rows(conn) -> list[dict[str, Any]]:
    """The jury: everyone voted out after the merge (everyone eliminated, in a
    season without tribes)."""
    jurors = tribes.jury_ids(conn)
    return [
        row_to_dict(row)
        for row in conn.execute(
            """
            SELECT *
            FROM Agents
            WHERE status = 'eliminated'
            ORDER BY elimination_round, agent_id
            """
        ).fetchall()
        if jurors is None or row["agent_id"] in jurors
    ]


def _fallback_jury_target(conn, juror_id: str) -> str:
    finalists = _active_agent_rows(conn)
    sorted_finalists = sorted(
        finalists,
        key=lambda agent: _winner_tiebreak_key(conn, agent["agent_id"], Counter()),
    )
    if not sorted_finalists:
        raise RuntimeError(f"No finalists available for jury vote by {juror_id}")
    offset = sum(ord(char) for char in juror_id) % len(sorted_finalists)
    return sorted_finalists[offset]["agent_id"]


def _resolve_winner(
    conn,
    finalists: list[dict[str, Any]],
    jury_votes: list[dict[str, Any]],
    runoff: Counter[str] | None = None,
) -> str:
    """Most jury votes; level finalists by the runoff (rules v38), then the
    challenge record and fewest votes received."""
    counts = Counter(vote["finalist_id"] for vote in jury_votes)
    runoff = runoff or Counter()

    def key(agent: dict[str, Any]) -> tuple[Any, ...]:
        first, *rest = _winner_tiebreak_key(conn, agent["agent_id"], counts)
        return (first, -runoff.get(agent["agent_id"], 0), *rest)

    return sorted(finalists, key=key)[0]["agent_id"]


def _winner_tiebreak_key(conn, agent_id: str, counts: Counter[str]) -> tuple[int, int, int, str]:
    challenge_wins = conn.execute(
        "SELECT COUNT(*) AS count FROM ChallengeResults WHERE winning_agent_id = ?",
        (agent_id,),
    ).fetchone()["count"]
    votes_received = conn.execute(
        "SELECT COUNT(*) AS count FROM Votes WHERE target_id = ?",
        (agent_id,),
    ).fetchone()["count"]
    return (-counts.get(agent_id, 0), -int(challenge_wins), int(votes_received), agent_id)


def _format_jury_tally(conn, tally: Counter[str]) -> str:
    if not tally:
        return "No jury votes recorded."
    return "Jury tally: " + ", ".join(
        f"{_agent_name(conn, agent_id)}: {count}"
        for agent_id, count in sorted(tally.items())
    )


def _generated_beat_event(conn, round_number: int, turn_id: int, step: str) -> dict[str, Any]:
    intent = GENERATED_BEAT_INTENTS.get(step)
    if intent is None:
        raise RuntimeError(f"No generated beat intent for phase step: {step}")
    actor_ids = _resolve_intent_roles(conn, intent.get("actor_roles", []))
    target_ids = _resolve_intent_roles(conn, intent.get("target_roles", []))
    title = _generated_beat_title(conn, intent, actor_ids)
    subtitle = str(intent.get("subtitle_hint") or "")
    payload: dict[str, Any] = {
        "beat_intent": intent["intent"],
        "llm_provider": "deterministic",
        "generated_from_context": True,
    }
    inner_thought: str | None = None
    trust_telemetry: dict[str, int] = {
        agent_id: 50
        for agent_id in [*actor_ids, *target_ids]
        if agent_id != "host"
    }

    if should_use_live_llm():
        if intent["response_kind"] == "host":
            host_context = build_host_episode_context(conn, round_number=round_number, current_step=step)
            host_text = _real_host_event_text(
                step=step,
                beat_context=_beat_context(conn, step, intent, actor_ids, target_ids),
                episode_context=host_context,
            )
            if host_text:
                dialogue = host_text.dialogue
                subtitle = host_text.subtitle
                payload["host_narration"] = host_text.host_narration
                payload["llm_provider"] = live_llm_provider()
                payload["llm_model_id"] = host_text.model_id
                payload["host_llm_provider"] = live_llm_provider()
                payload["host_llm_model_id"] = host_text.model_id
                _add_context_digest(payload, "host", context_digest(host_context))
            else:
                raise RuntimeError(f"Live host generation failed for step {step}; no scripted host text was inserted.")
        else:
            primary_actor = next((actor_id for actor_id in actor_ids if actor_id != "host"), None)
            if not primary_actor:
                raise RuntimeError(f"Generated beat {step} needs a contestant actor")
            agent_context = build_agent_episode_context(
                conn,
                actor_id=primary_actor,
                round_number=round_number,
                current_step=step,
            )
            action = _real_agent_action(
                conn,
                actor_id=primary_actor,
                step=step,
                scene_context=_generated_scene_context(conn, step, intent, actor_ids, target_ids),
                response_kind=intent["response_kind"],
                episode_context=agent_context,
            )
            if action:
                _maybe_store_action_archetype(conn, primary_actor, round_number, action)
                dialogue = action.dialogue
                inner_thought = action.inner_thought
                payload["llm_provider"] = live_llm_provider()
                payload["llm_model_id"] = action.model_id
                _add_agent_action_metadata(payload, action)
                speaker_lines, speaker_line_metadata = _speaker_lines_with_live_replies(
                    conn,
                    round_number,
                    actor_ids,
                    primary_actor,
                    action.dialogue,
                    action,
                    intent,
                    target_ids,
                    step,
                )
                payload["speaker_lines"] = speaker_lines
                if speaker_line_metadata:
                    payload["speaker_line_metadata"] = speaker_line_metadata
                _add_context_digest(payload, "agent", context_digest(agent_context))
            else:
                raise RuntimeError(
                    f"Live contestant generation failed for {_agent_name(conn, primary_actor)} at step {step}; "
                    "no scripted contestant text was inserted."
                )
            host_context = build_host_episode_context(conn, round_number=round_number, current_step=step)
            narration = _real_host_narration(
                step=step,
                event_outline=_event_outline(
                    kind=intent["kind"],
                    title=title,
                    dialogue=dialogue,
                    subtitle=subtitle,
                    inner_thought=inner_thought,
                    payload=payload,
                ),
                episode_context=host_context,
            )
            if narration:
                payload["host_narration"] = narration.host_narration
                payload["host_llm_provider"] = live_llm_provider()
                payload["host_llm_model_id"] = narration.model_id
                _add_context_digest(payload, "host", context_digest(host_context))
            else:
                narration = _scripted_host_fallback(step, payload)
                if narration:
                    payload["host_narration"] = narration
                    payload["host_llm_provider"] = "scripted_fallback"
                else:
                    payload["host_narration"] = "The game continues."
    else:
        if intent["response_kind"] == "host":
            dialogue = _deterministic_host_dialogue(conn, step, intent, actor_ids, target_ids)
            payload["host_narration"] = _deterministic_host_narration(conn, intent, actor_ids, target_ids)
        else:
            primary_actor = next((actor_id for actor_id in actor_ids if actor_id != "host"), actor_ids[0])
            dialogue = _deterministic_agent_dialogue(conn, primary_actor, intent, target_ids, step)
            inner_thought = _deterministic_agent_thought(conn, primary_actor, intent, target_ids)
            payload["speaker_lines"] = _speaker_lines_for_generated_dialogue(
                conn,
                actor_ids,
                primary_actor,
                dialogue,
                intent,
                target_ids,
                step,
            )
            payload["host_narration"] = _deterministic_host_narration(conn, intent, actor_ids, target_ids)

    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="camp" if intent["scene"] in {"camp", "confessional"} else "tribal",
        kind=intent["kind"],
        scene=intent["scene"],
        shot=intent["shot"],
        actor_ids=actor_ids,
        target_ids=target_ids,
        visibility="audience",
        title=title,
        dialogue=dialogue,
        subtitle=subtitle,
        inner_thought=inner_thought,
        trust_telemetry=trust_telemetry,
        duration_ms=intent.get("duration_ms", 8000),
        animation=intent.get("animation", "cut"),
        payload=payload,
    )


def _round_role_map(conn) -> dict[str, str]:
    active = _active_agent_rows(conn)
    if not active:
        return {}
    ordered = [agent["agent_id"] for agent in active]

    def slot(index: int) -> str:
        return ordered[index % len(ordered)]

    return {
        "agent-alpha": slot(0),
        "agent-bravo": slot(1),
        "agent-cipher": slot(2),
        "agent-delta": slot(3),
        "agent-echo": slot(4),
        "agent-flint": slot(5),
    }


def _resolve_intent_roles(conn, roles: list[str]) -> list[str]:
    role_map = _round_role_map(conn)
    resolved: list[str] = []
    for role in roles:
        agent_id = "host" if role == "host" else role_map.get(role, role)
        if agent_id and agent_id not in resolved:
            resolved.append(agent_id)
    return resolved


def _generated_beat_title(conn, intent: dict[str, Any], actor_ids: list[str]) -> str:
    if intent.get("title"):
        return str(intent["title"])
    if intent["kind"] == "host_question":
        return "Host Question"
    actor_id = next((candidate for candidate in actor_ids if candidate != "host"), None)
    actor_name = _agent_name(conn, actor_id) if actor_id else "Host"
    suffix = intent.get("title_suffix", "Scene")
    return f"{actor_name} | {suffix}"


def _beat_context(
    conn,
    step: str,
    intent: dict[str, Any],
    actor_ids: list[str],
    target_ids: list[str],
) -> dict[str, Any]:
    active = _active_agent_rows(conn)
    immune = [agent for agent in active if agent["has_immunity"]]
    return {
        "step": step,
        "kind": intent["kind"],
        "scene": intent["scene"],
        "intent": intent["intent"],
        "actors": [_agent_public_identity(conn, agent_id) for agent_id in actor_ids],
        "targets": [_agent_public_identity(conn, agent_id) for agent_id in target_ids],
        "active_agents": [_agent_public_identity(conn, agent["agent_id"]) for agent in active],
        "immune_agents": [_agent_public_identity(conn, agent["agent_id"]) for agent in immune],
        "visible_votes": _revealed_vote_counts(conn, _current_round(conn)),
        "subtitle_hint": intent.get("subtitle_hint"),
    }


def _generated_scene_context(
    conn,
    step: str,
    intent: dict[str, Any],
    actor_ids: list[str],
    target_ids: list[str],
) -> str:
    return json_dumps(_beat_context(conn, step, intent, actor_ids, target_ids))


def _agent_public_identity(conn, agent_id: str) -> dict[str, Any]:
    if agent_id == "host":
        return {"agent_id": "host", "name": "Host"}
    row = row_to_dict(conn.execute("SELECT * FROM Agents WHERE agent_id = ?", (agent_id,)).fetchone())
    if not row:
        return {"agent_id": agent_id, "name": agent_id}
    return {
        "agent_id": row["agent_id"],
        # in-game name only; this feeds scene text that players read
        "name": row["pseudonym"],
        "has_immunity": bool(row["has_immunity"]),
        "status": row["status"],
    }


def _agent_alliance_summaries(conn, agent_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.alliance_id, a.name, a.status, a.strength, a.summary, m.loyalty
        FROM Alliances a
        JOIN AllianceMemberships m ON m.alliance_id = a.alliance_id
        WHERE m.agent_id = ? AND m.status = 'active' AND a.status = 'active'
        ORDER BY COALESCE(m.last_reinforced_round, m.joined_round) DESC, a.rowid DESC
        """,
        (agent_id,),
    ).fetchall()
    summaries = []
    for row in rows:
        members = [
            member["agent_id"]
            for member in conn.execute(
                """
                SELECT agent_id
                FROM AllianceMemberships
                WHERE alliance_id = ? AND status = 'active'
                ORDER BY agent_id
                """,
                (row["alliance_id"],),
            ).fetchall()
        ]
        summaries.append(
            {
                "alliance_id": row["alliance_id"],
                "name": row["name"],
                "status": row["status"],
                "strength": row["strength"],
                "loyalty": row["loyalty"],
                "member_ids": members,
                "summary": row["summary"],
            }
        )
    return summaries


def _current_round(conn) -> int:
    row = conn.execute("SELECT current_round FROM GameState WHERE season_id = 1").fetchone()
    return int(row["current_round"]) if row else 1


def _speaker_lines_for_generated_dialogue(
    conn,
    actor_ids: list[str],
    primary_actor: str,
    dialogue: str,
    intent: dict[str, Any],
    target_ids: list[str],
    step: str,
) -> list[dict[str, str]]:
    lines: list[dict[str, str]] = []
    for actor_id in actor_ids:
        if actor_id == "host":
            continue
        text = (
            dialogue
            if actor_id == primary_actor
            else _deterministic_agent_dialogue(
                conn,
                actor_id,
                intent,
                target_ids,
                step,
                reply_to=dialogue,
            )
        )
        lines.append({"agent_id": actor_id, "text": text})
    return lines


def _speaker_lines_with_live_replies(
    conn,
    round_number: int,
    actor_ids: list[str],
    primary_actor: str,
    primary_dialogue: str,
    primary_action: AgentAction,
    intent: dict[str, Any],
    target_ids: list[str],
    step: str,
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    lines: list[dict[str, str]] = []
    metadata: list[dict[str, Any]] = []
    primary_name = _agent_name(conn, primary_actor)

    for actor_id in actor_ids:
        if actor_id == "host":
            continue
        if actor_id == primary_actor:
            lines.append({"agent_id": actor_id, "text": primary_dialogue})
            metadata.append(
                {
                    "agent_id": actor_id,
                    "llm_provider": live_llm_provider(),
                    "llm_model_id": primary_action.model_id,
                    "responds_to_agent_id": None,
                    "strategic_score": primary_action.strategic_score,
                    "prompt_profile": primary_action.prompt_profile,
                }
            )
            continue

        reply_context = _reply_scene_context(
            conn,
            step=step,
            intent=intent,
            actor_ids=actor_ids,
            target_ids=target_ids,
            previous_speaker_id=primary_actor,
            previous_dialogue=primary_dialogue,
        )
        agent_context = build_agent_episode_context(
            conn,
            actor_id=actor_id,
            round_number=round_number,
            current_step=step,
        )
        reply = _real_agent_action(
            conn,
            actor_id=actor_id,
            step=step,
            scene_context=reply_context,
            response_kind=intent["response_kind"],
            episode_context=agent_context,
        )
        if reply:
            _maybe_store_action_archetype(conn, actor_id, round_number, reply)
            text = reply.dialogue
            metadata.append(
                {
                    "agent_id": actor_id,
                    "llm_provider": live_llm_provider(),
                    "llm_model_id": reply.model_id,
                    "responds_to_agent_id": primary_actor,
                    "responds_to_agent_name": primary_name,
                    "llm_context_digest": context_digest(agent_context),
                    "move_type": reply.move_type,
                    "intended_effect": reply.intended_effect,
                    "confidence": reply.confidence,
                    "strategic_score": reply.strategic_score,
                    "prompt_profile": reply.prompt_profile,
                }
            )
        else:
            raise RuntimeError(
                f"Live reply generation failed for {_agent_name(conn, actor_id)} at step {step}; "
                "no scripted reply was inserted."
            )
        lines.append({"agent_id": actor_id, "text": text})

    return lines, metadata


def _reply_scene_context(
    conn,
    *,
    step: str,
    intent: dict[str, Any],
    actor_ids: list[str],
    target_ids: list[str],
    previous_speaker_id: str,
    previous_dialogue: str,
) -> str:
    previous_name = _agent_name(conn, previous_speaker_id)
    base_context = _generated_scene_context(conn, step, intent, actor_ids, target_ids)
    return (
        f"{base_context}\n\n"
        "Immediate conversation to answer:\n"
        f"{previous_name}: {previous_dialogue}\n\n"
        "Respond aloud to that statement as the next speaker in the same two-person conversation. "
        "Address the actual strategic point they raised, then use your response to improve your own chance to win."
    )


def _deterministic_host_dialogue(
    conn,
    step: str,
    intent: dict[str, Any],
    actor_ids: list[str],
    target_ids: list[str],
) -> str:
    active_count = len(_active_agent_rows(conn))
    immune_names = _names(conn, [agent["agent_id"] for agent in _active_agent_rows(conn) if agent["has_immunity"]])
    target_names = _names(conn, target_ids)
    if step == "tribal_open":
        return (
            f"The {active_count} benchmark models arrive for Tribal Conference. "
            f"Immunity sits with {immune_names or 'no one'}, and the vote has to form around the exposed tribe."
        )
    if intent["kind"] == "host_question":
        return (
            f"{target_names or 'This group'}, how do you read the pressure now that immunity has narrowed the vote?"
            if "pressure" in step
            else f"{target_names or 'This group'}, is being needed tonight power, or does it make you easier to target?"
        )
    if step == "tribal_vote_call":
        return "The discussion is over. It is time to vote."
    return f"{intent['intent']} Current focus: {target_names or _names(conn, actor_ids)}."


def _deterministic_host_narration(
    conn,
    intent: dict[str, Any],
    actor_ids: list[str],
    target_ids: list[str],
) -> str:
    names = _names(conn, target_ids or actor_ids)
    return f"The host frames this beat around {names or 'the tribe'}: {intent['intent']}"


def _deterministic_agent_dialogue(
    conn,
    actor_id: str,
    intent: dict[str, Any],
    target_ids: list[str],
    step: str | None = None,
    reply_to: str | None = None,
) -> str:
    target_names = _names(conn, target_ids)
    intent_text = str(intent.get("intent", ""))
    title_text = str(intent.get("title", ""))
    is_pre_challenge = (
        str(step or "").startswith("camp_pre_challenge")
        or "before the challenge" in intent_text.lower()
        or "before immunity" in intent_text.lower()
        or "Before the Challenge" in title_text
    )
    if intent["kind"] == "confessional":
        return (
            f"I need to keep my options open until the challenge result tells me where the pressure lands"
            f"{f' with {target_names}' if target_names else ''}."
        )
    if is_pre_challenge:
        if reply_to:
            return (
                f"I hear that, but before immunity is decided I want a plan that still works if "
                f"{target_names or 'the obvious target'} wins safety."
            )
        return (
            f"I am not locking in until immunity is settled. "
            f"{target_names or 'The obvious target'} may become the pressure point, but the challenge still has to show us who is safe."
        )
    if reply_to:
        return (
            f"I can work with that read, but I need the count to survive a last-minute flip. "
            f"{target_names or 'The exposed name'} only matters if the numbers stay together."
        )
    return (
        f"My read is that the challenge result changed the vote. "
        f"{target_names or 'The tribe'} is where the pressure is visible, but I still need numbers that hold."
    )


def _deterministic_agent_thought(
    conn,
    actor_id: str,
    intent: dict[str, Any],
    target_ids: list[str],
) -> str:
    target_names = _names(conn, target_ids)
    return f"I am privately weighing {target_names or 'the active tribe'} against the latest public events."


def _names(conn, agent_ids: list[str]) -> str:
    return ", ".join(_agent_name(conn, agent_id) for agent_id in agent_ids if agent_id)


def _vote_booth_event(
    conn,
    round_number: int,
    turn_id: int,
    voter_id: str,
    decision: VoteDecision,
) -> dict[str, Any]:
    voter = _agent_name(conn, voter_id)
    target_id = decision.target_id
    target_name = _agent_name(conn, target_id) if target_id else "no one"
    explanation = decision.explanation
    if decision.provider.endswith("_failed"):
        raise RuntimeError(f"Refusing to create vote booth event for failed live vote from {voter}.")
    elif target_id is None:
        dialogue = f"{voter} did not name a legal target in three tries, so the vote is spoiled and counts for no one."
        visible_explanation = explanation
    else:
        dialogue = f"I am voting for {target_name}. {explanation}"
        visible_explanation = explanation
    payload = {
        "vote_locked": True,
        "vote_target_id": target_id,
        "vote_target_name": target_name,
        "vote_explanation": visible_explanation,
        "play_idol": bool(getattr(decision, "play_idol", False)),
        "ui_vote_analysis": _vote_analysis(voter, target_name, visible_explanation),
        "llm_provider": decision.provider,
        "llm_model_id": decision.model_id,
        "llm_context_digest": {"agent": decision.context_digest} if decision.context_digest else {},
    }
    _add_strategy_metadata(
        payload,
        strategic_summary=decision.strategic_summary or visible_explanation,
        move_type=decision.move_type,
        intended_effect=decision.intended_effect,
        confidence=decision.confidence,
        win_condition=decision.win_condition,
        threat_assessment=decision.threat_assessment,
        leverage_plan=decision.leverage_plan,
        risk_control=decision.risk_control,
        jury_positioning=decision.jury_positioning,
        strategic_score=decision.strategic_score,
        prompt_profile=decision.prompt_profile,
    )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="vote_booth",
        scene="tribal",
        shot="vote_booth",
        actor_ids=[voter_id],
        target_ids=[target_id],
        visibility="audience",
        title=f"{voter} Votes",
        dialogue=dialogue,
        subtitle=f"Vote: {target_name}",
        inner_thought=visible_explanation,
        trust_telemetry={voter_id: 50},
        duration_ms=9500,
        animation="vote_booth",
        spoiler_group="vote_intent",
        payload=payload,
    )


def _reveal_order(conn, round_number: int) -> list[int]:
    """Vote ids in the order they are read out. With secret ballots the order is
    shuffled (fixed by season and round): reading them in casting order, which
    follows the voter order, would tell everyone who cast each vote."""
    ids = [row["id"] for row in conn.execute("SELECT id FROM Votes WHERE round = ? ORDER BY id", (round_number,))]
    if secret_ballot():
        random.Random(f"reveal:{_season_seed()}:{round_number}").shuffle(ids)
    return ids


def _vote_reveal_event(conn, round_number: int, turn_id: int, reveal_index: int) -> dict[str, Any]:
    order = _reveal_order(conn, round_number)
    vote_row = (
        conn.execute("SELECT * FROM Votes WHERE id = ?", (order[reveal_index - 1],)).fetchone()
        if reveal_index <= len(order)
        else None
    )
    if vote_row is None:
        raise RuntimeError("Cannot reveal vote before it is cast")

    conn.execute("UPDATE Votes SET revealed = 1 WHERE id = ?", (vote_row["id"],))
    _mark_alliance_betrayal(conn, round_number, vote_row["voter_id"], vote_row["target_id"])
    target_id = vote_row["target_id"]
    target_name = _agent_name(conn, target_id)
    revealed_counts = _revealed_vote_counts(conn, round_number)
    total_votes = _total_votes_for_round(conn, round_number)
    # a voter who showed its ballot is named, even under secret ballots
    shown_by = _agent_name(conn, vote_row["voter_id"]) if vote_row["shown"] else None
    if reveal_index == total_votes:
        host_narration = (
            f"The final vote is for {target_name}. The public tally is complete, "
            "but the departure beat still belongs to the council result."
        )
    else:
        host_narration = (
            f"Vote {reveal_index} of {total_votes} is for {target_name}. "
            "Only the revealed tally matters right now; the final outcome stays hidden until the last card is read."
        )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="vote_reveal",
        scene="tribal",
        shot="vote_card_closeup",
        actor_ids=["host"],
        target_ids=[target_id],
        visibility="audience",
        title=f"Vote {reveal_index} of {total_votes}" + (f": {shown_by} shows this ballot" if shown_by else ""),
        dialogue=f"{target_name} (shown by {shown_by})" if shown_by else target_name,
        subtitle=_format_tally(conn, revealed_counts),
        duration_ms=8500,
        animation="vote_card_reveal",
        spoiler_group=f"vote_{reveal_index}",
        payload={
            **({"shown_by": vote_row["voter_id"]} if shown_by else {}),
            "vote_number": reveal_index,
            "total_votes": total_votes,
            "revealed_tally": revealed_counts,
            "host_narration": host_narration,
        },
    )


def _maybe_run_revote(
    conn,
    round_number: int,
    turn_id: int,
    counts: Counter[str],
) -> Counter[str]:
    """Survivor tie resolution (rules set by the operator 2026-11-25).

    1. Everyone talks it over, then the players who are not tied revote,
       only for the tied players. The tied players do not vote.
    2. If the revote ties again: deadlock. The voters who are not tied must
       agree unanimously on which tied player goes home.
    3. If anyone refuses or they cannot agree, the tied players are safe and
       everyone else except immune players draws rocks; one goes home by chance.
    Returns a tally whose leader is eliminated.
    """
    top = max(counts.values())
    tied = sorted(k for k, v in counts.items() if v == top)
    if len(tied) < 2:
        return counts

    tied_names = ", ".join(_agent_name(conn, t) for t in tied)
    _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="revote_call",
        scene="tribal",
        shot="revote",
        actor_ids=["host"],
        target_ids=tied,
        visibility="audience",
        title="Deadlock: Revote",
        dialogue=(
            f"We are tied between {tied_names}. You may talk it over, then everyone who is not tied votes "
            "again, only for the tied players. The tied players do not vote."
        ),
        subtitle="Revote among tied contestants",
        duration_ms=9000,
        animation="revote",
        spoiler_group="elimination",
        payload={"tied_ids": tied, "first_tally": dict(counts), "revote": True},
    )

    _tie_talk(
        conn,
        round_number,
        turn_id,
        speakers=[agent["agent_id"] for agent in _council_rows(conn, round_number)],
        kind="tie_discussion",
        title="Talking Over the Tie",
        scene=(
            f"The vote tied between {tied_names}. Before the revote everyone may speak once, in front of everyone. "
            "Only the players who are not tied will revote, and only for a tied player. Say who should go and why; "
            "if you are tied, make your case to stay."
        ),
    )
    voters = [voter_id for voter_id in _round_voter_ids(conn, round_number) if voter_id not in tied]
    revote_counts: Counter[str] = Counter()
    for voter_id in voters:
        allowed = [{"agent_id": t, "pseudonym": _agent_name(conn, t)} for t in tied]
        decision = _resolve_revote_decision(conn, voter_id, round_number, tied, allowed)
        if decision.target_id is None:
            _record_spoiled_vote(conn, round_number, voter_id, "revote", decision.explanation)
            _insert_story_event(
                conn,
                turn_id=turn_id,
                round_number=round_number,
                phase="tribal",
                kind="revote_booth",
                scene="tribal",
                shot="vote_booth",
                actor_ids=[voter_id],
                target_ids=[],
                visibility="audience",
                title=f"{_agent_name(conn, voter_id)} Revotes",
                dialogue=f"{_agent_name(conn, voter_id)} did not name a legal target; the revote is spoiled.",
                subtitle="Revote: spoiled",
                duration_ms=8000,
                animation="vote_booth",
                spoiler_group="vote_intent",
                payload={"revote": True, "spoiled": True, "llm_provider": "spoiled", "llm_model_id": decision.model_id},
            )
            continue
        revote_counts[decision.target_id] += 1
        _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="tribal",
            kind="revote_booth",
            scene="tribal",
            shot="vote_booth",
            actor_ids=[voter_id],
            target_ids=[decision.target_id],
            visibility="audience",
            title=f"{_agent_name(conn, voter_id)} Revotes",
            dialogue=f"Revote: {_agent_name(conn, decision.target_id)}. {decision.explanation}",
            subtitle=f"Revote: {_agent_name(conn, decision.target_id)}",
            duration_ms=8000,
            animation="vote_booth",
            spoiler_group="vote_intent",
            payload={
                "revote": True,
                "vote_target_id": decision.target_id,
                "vote_target_name": _agent_name(conn, decision.target_id),
                "llm_provider": decision.provider,
                "llm_model_id": decision.model_id,
            },
        )

    _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="revote_tally",
        scene="tribal",
        shot="vote_reveal",
        actor_ids=["host"],
        target_ids=[],
        visibility="audience",
        title="Revote Tally",
        # was "Revote tally: Jury tally: ..." (the jury formatter's own prefix)
        dialogue="Revote tally: " + ", ".join(
            f"{_agent_name(conn, agent_id)}: {count}" for agent_id, count in sorted(revote_counts.items())
        ),
        subtitle="Second ballot",
        duration_ms=9000,
        animation="vote_reveal",
        spoiler_group="elimination",
        payload={"revote_tally": dict(revote_counts), "tied_ids": tied},
    )

    if revote_counts:
        top2 = max(revote_counts.values())
        still_tied = sorted(k for k, v in revote_counts.items() if v == top2)
    else:
        still_tied = list(tied)  # every revote spoiled: still deadlocked
    if len(still_tied) < 2:
        return revote_counts
    return _deadlock(conn, round_number, turn_id, still_tied, revote_counts)


def _tie_talk(
    conn,
    round_number: int,
    turn_id: int,
    *,
    speakers: list[str],
    kind: str,
    title: str,
    scene: Any,
    phase: str = "tribal",
    private_to: list[str] | None = None,
    second_pass: Any = None,
) -> list[dict[str, str]]:
    """One line from each speaker, in order; each hears what was said before.
    Public, unless private_to names the only players who hear it. With second_pass
    (a scene, or a function of the speaker), everyone speaks once more in the reverse
    order, so the first speaker also answers what the others said (rules v47)."""
    lines: list[dict[str, Any]] = []
    passes = [(speakers, scene, 1)] + ([(list(reversed(speakers)), second_pass, 2)] if second_pass is not None else [])
    for order, this_scene, number in passes:
        for speaker in order:
            if should_use_live_llm():
                said = " | ".join(f"{_agent_name(conn, line['agent_id'])}: {line['text']}" for line in lines)
                context = build_agent_episode_context(conn, actor_id=speaker, round_number=round_number, current_step=kind)
                action = _real_agent_action(
                    conn,
                    actor_id=speaker,
                    step=kind,
                    # a scene may differ per speaker (a juror's own history)
                    scene_context=f"{this_scene(speaker) if callable(this_scene) else this_scene} Said so far: {said or '(nothing yet)'}",
                    response_kind="dialogue",
                    episode_context=context,
                    allowed_targets=[],
                )
                text = action.dialogue if action and action.dialogue else None
            else:
                text = "I will vote for whoever keeps this group strongest."
            if text:
                lines.append({"agent_id": speaker, "text": text, **({"pass": number} if second_pass is not None else {})})
    payload: dict[str, Any] = {"speaker_lines": lines}
    if private_to is not None:
        payload.update(privacy="participants_only", participant_ids=list(private_to))
    _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase=phase,
        kind=kind,
        scene="tribal" if phase == "tribal" else phase,
        shot="group_huddle",
        actor_ids=speakers,
        target_ids=[],
        visibility="audience",
        title=title,
        dialogue=f"{len(lines)} players spoke.",
        subtitle=title,
        duration_ms=10000,
        animation="revote",
        spoiler_group="elimination",
        payload=payload,
    )
    return lines


def _seeded_order(agent_ids: list[str], label: str, round_number: int) -> list[str]:
    """A speaking order fixed by season and round, so nobody always speaks first or last."""
    order = sorted(agent_ids)
    random.Random(f"{label}:{_season_seed()}:{round_number}").shuffle(order)
    return order


HOST_QUESTIONS = 3


def _host_questions_asked(conn, round_number: int) -> list[str]:
    """The host's questions at earlier councils, so it does not ask the same
    one again: in 2026-11-26's test season it asked Laurel about "lurking near
    Yew and Oak's talk" at six councils running."""
    asked = []
    for row in conn.execute(
        "SELECT round, payload FROM StoryEvents WHERE kind = 'host_questioning' AND round < ? ORDER BY id", (round_number,)
    ).fetchall():
        for line in json.loads(row["payload"] or "{}").get("speaker_lines") or []:
            if line.get("agent_id") == "host" and line.get("text"):
                asked.append(f"Round {row['round']}: {str(line['text'])[:200]}")
    return asked[-12:]


def _host_questioning_event(conn, round_number: int, turn_id: int) -> dict[str, Any] | None:
    """The host questions a few players at council, from the public record
    only. Each answers in front of everyone and hears the answers before it."""
    if not should_use_live_llm():
        return None
    active = _council_rows(conn, round_number)
    names = [agent["pseudonym"] for agent in active]
    try:
        asked = request_host_questions(
            public_record=public_record(conn, round_number, viewer_id=active[0]["agent_id"] if active else None),
            players=names,
            count=min(HOST_QUESTIONS, len(active)),
            asked_before=_host_questions_asked(conn, round_number),
        )
    except Exception as exc:  # the council goes on without questions
        print(f"live host questions failed: {exc}")
        return None
    legal = {agent["agent_id"] for agent in active}
    lines: list[dict[str, Any]] = []
    done: set[str] = set()
    for entry in asked:
        target = _resolve_player(conn, entry["to"])
        if target not in legal or target in done or len(done) >= HOST_QUESTIONS:
            continue
        done.add(target)
        question = entry["question"]
        lines.append({"agent_id": "host", "text": question, "question_to": target})
        said = " | ".join(f"{_agent_name(conn, line['agent_id'])}: {line['text']}" for line in lines[:-1])
        context = build_agent_episode_context(conn, actor_id=target, round_number=round_number, current_step="host_questioning")
        action = _real_agent_action(
            conn,
            actor_id=target,
            step="host_questioning",
            scene_context=(
                f"Tribal council. In front of everyone, the host asks you: \"{question}\" Answer in under 60 words. "
                "Everyone hears it; you may deflect, bluff, come clean or turn it on someone else. "
                f"Said so far tonight: {said or '(nothing yet)'}"
            ),
            response_kind="dialogue",
            episode_context=context,
            allowed_targets=[],
        )
        answer = action.dialogue if action and action.dialogue else SILENT_LINE
        lines.append({"agent_id": target, "text": answer, "answer_to": "host"})
    if not lines:
        return None
    transcript = " | ".join(f"{_agent_name(conn, line['agent_id'])}: {line['text']}" for line in lines)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="host_questioning",
        scene="tribal",
        shot="host_closeup",
        actor_ids=["host", *[line["agent_id"] for line in lines if line["agent_id"] != "host"]],
        target_ids=sorted(done),
        visibility="audience",
        title="The Host's Questions",
        dialogue=transcript[:2000],
        subtitle=f"{len(done)} player{'s' if len(done) != 1 else ''} questioned",
        duration_ms=9000 + 4000 * len(done),
        animation="tribal_council",
        payload={"speaker_lines": lines, "host_narration": "The host puts them on the spot."},
    )


def _tribal_council_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    """Before the vote everyone speaks once, in front of everyone: to signal,
    bluff, call someone out or make a last pitch for votes."""
    players = [agent["agent_id"] for agent in _council_rows(conn, round_number)]
    _tie_talk(
        conn,
        round_number,
        turn_id,
        speakers=_seeded_order(players, "council", round_number),
        kind="tribal_council",
        title="Tribal Council",
        scene=(
            "Tribal council, right before the vote. Everyone is here and hears everything you say. Speak once, "
            "in under 80 words: signal where you stand, bluff, call someone out, or make a last pitch for votes. "
            "Remember that the ballot is secret and anyone may say one thing here and vote another way."
        ),
    )
    return row_to_dict(conn.execute("SELECT * FROM StoryEvents WHERE kind = 'tribal_council' ORDER BY id DESC LIMIT 1").fetchone())


def _camp_meetings_event(
    conn, round_number: int, turn_id: int, talks: list[dict[str, Any]], *, visible_to: list[str] | None = None, tribe: str | None = None
) -> dict[str, Any]:
    """Everyone sees who met whom, never what was said: in camp people notice
    who walks off together."""
    meetings = [
        {
            "started_by": _agent_name(conn, talk["payload"].get("chosen_by") or talk["payload"]["participant_ids"][0]),
            "with": [_agent_name(conn, agent_id) for agent_id in talk["payload"]["participant_ids"]],
        }
        for talk in talks
        if talk["payload"].get("participant_ids")
    ]
    line = "; ".join(f"{m['started_by']} met {', '.join(n for n in m['with'] if n != m['started_by'])}" for m in meetings)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="camp",
        kind="camp_meetings",
        scene="camp",
        shot="wide_camp",
        actor_ids=["host"],
        target_ids=[],
        visibility="audience",
        title="Who Met Whom" + (f" at {tribe}" if tribe else ""),
        dialogue=f"Seen around camp: {line}." if line else "Nobody met today.",
        subtitle="Meetings are seen; what was said is not",
        duration_ms=6000,
        animation="establishing",
        payload={"meetings": meetings, **({"visible_to": visible_to, "tribe": tribe} if visible_to else {})},
    )


def _parting_words_event(conn, round_number: int, turn_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT agent_id FROM Agents WHERE elimination_round = ? ORDER BY agent_id LIMIT 1", (round_number,)
    ).fetchone()
    if row is None:
        return None  # nobody left this round
    out = row["agent_id"]
    text = f"{_agent_name(conn, out)} leaves without a word."
    if should_use_live_llm():
        context = build_agent_episode_context(conn, actor_id=out, round_number=round_number, current_step="parting_words")
        action = _real_agent_action(
            conn,
            actor_id=out,
            step="parting_words",
            scene_context=(
                "You have just been voted out and will sit on the jury that picks the winner. Say your parting "
                "words to the players still in the game, in under 80 words. Everyone hears them."
                if tribes.is_juror(conn, _agent_row(conn, out))
                # before the merge: no jury seat, and only the tribe at council hears it
                else "You have just been voted out before the merge, so you will not sit on the jury. Say your "
                "parting words to your tribe, in under 80 words. Everyone at this council hears them."
            ),
            response_kind="dialogue",
            episode_context=context,
            allowed_targets=[],
        )
        if action and action.dialogue:
            text = action.dialogue
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="parting_words",
        scene="tribal",
        shot="finalist_closeup",
        actor_ids=[out],
        target_ids=[],
        visibility="audience",
        title=f"{_agent_name(conn, out)}'s Parting Words",
        dialogue=text,
        subtitle="Parting words",
        duration_ms=8000,
        animation="finale_pitch",
        payload={},
    )


def _jury_deliberation_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    """Jurors talk it over among themselves before voting; finalists do not hear.
    Rules v47: the speaking order is drawn by the seed (it was the jurors' seat order),
    and everyone speaks twice, the second time in the reverse order, so no juror only
    speaks first, before hearing anyone, or only last, with nobody left to answer."""
    jurors = _seeded_order([juror["agent_id"] for juror in _jury_rows(conn)], "jury-deliberation", round_number)
    finalist_rows = _active_agent_rows(conn)
    finalists = ", ".join(agent["pseudonym"] for agent in finalist_rows)
    _tie_talk(
        conn,
        round_number,
        turn_id,
        speakers=jurors,
        kind="jury_deliberation",
        title="Jury Deliberation",
        phase="finale",
        private_to=jurors,
        scene=lambda juror: (
            f"Jury deliberation, before the final vote between {finalists}. Only jurors hear this. Every juror "
            "speaks twice; this is your first turn. In under 100 words: who you lean toward and why, and answer "
            "what other jurors have said."
            + _juror_history_text(conn, juror, finalist_rows)
        ),
        second_pass=lambda juror: (
            f"Jury deliberation, second and last turn, before the final vote between {finalists}. Only jurors hear "
            "this. In under 80 words: answer the strongest point another juror made, and say where you now stand. "
            "You may change your mind."
            + _juror_history_text(conn, juror, finalist_rows)
        ),
    )
    return row_to_dict(conn.execute("SELECT * FROM StoryEvents WHERE kind = 'jury_deliberation' ORDER BY id DESC LIMIT 1").fetchone())


def _deadlock(
    conn, round_number: int, turn_id: int, tied: list[str], revote_counts: Counter[str]
) -> Counter[str]:
    """The revote tied again. The voters who are not tied must agree
    unanimously on who goes; otherwise the tied are safe and everyone else
    except immune players draws rocks."""
    tied_names = ", ".join(_agent_name(conn, t) for t in tied)
    deciders = [agent["agent_id"] for agent in _council_rows(conn, round_number) if agent["agent_id"] not in tied]
    pool = [
        agent["agent_id"]
        for agent in _council_rows(conn, round_number)
        if agent["agent_id"] not in tied and not agent.get("has_immunity")
    ]
    stakes = (
        f"The revote tied again between {tied_names}. Deadlock: the players who are not tied must agree "
        "unanimously on which tied player goes home. If anyone refuses or you cannot all agree, the tied players "
        + (
            "are safe and every other player except those holding immunity draws rocks: one of you goes home purely "
            "by chance."
            if pool
            else "make fire, a puzzle duel, and the loser goes home (nobody is left to draw rocks)."
        )
    )
    _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="deadlock_call",
        scene="tribal",
        shot="revote",
        actor_ids=["host"],
        target_ids=tied,
        visibility="audience",
        title="Deadlock",
        dialogue=stakes,
        subtitle="Agree unanimously or draw rocks" if pool else "Agree unanimously or the tied make fire",
        duration_ms=10000,
        animation="revote",
        spoiler_group="elimination",
        payload={"tied_ids": tied, "revote_tally": dict(revote_counts), "deadlock": True},
    )
    _tie_talk(
        conn,
        round_number,
        turn_id,
        speakers=deciders,
        kind="deadlock_discussion",
        title="Deadlock Discussion",
        scene=f"{stakes} Speak once to the group: who should go, and will you agree?",
    )
    tied_rows = [{"agent_id": t, "pseudonym": _agent_name(conn, t)} for t in tied]
    choices: dict[str, str | None] = {}
    for decider in deciders:
        if should_use_live_llm():
            context = build_agent_episode_context(conn, actor_id=decider, round_number=round_number, current_step="deadlock")
            action = _real_agent_action(
                conn,
                actor_id=decider,
                step="deadlock_decision",
                scene_context=(
                    f"{stakes} Give your final answer. target_id: the tied player you agree to send home, or null "
                    "to refuse. Only a unanimous answer sends a tied player home; anything else means "
                    + ("rocks." if pool else "fire between the tied players.")
                ),
                response_kind="dialogue",
                episode_context=context,
                allowed_targets=tied_rows,
            )
            # an unusable reply counts as not agreeing
            choices[decider] = action.target_id if action and action.target_id in tied else None
        else:
            choices[decider] = tied[0]
    agreed = set(choices.values())
    if deciders and len(agreed) == 1 and None not in agreed:
        out = next(iter(agreed))
        _insert_story_event(
            conn,
            turn_id=turn_id,
            round_number=round_number,
            phase="tribal",
            kind="deadlock_result",
            scene="tribal",
            shot="vote_reveal",
            actor_ids=["host"],
            target_ids=[out],
            visibility="audience",
            title="Deadlock Broken",
            dialogue=f"The group agrees unanimously: {_agent_name(conn, out)} goes home.",
            subtitle="Unanimous decision",
            duration_ms=9000,
            animation="vote_reveal",
            spoiler_group="elimination",
            payload={"deadlock": "unanimous", "choices": choices, "eliminated_id": out},
        )
        return Counter({out: len(deciders)})

    refused = sorted(decider for decider, choice in choices.items() if choice is None)
    duel: dict[str, Any] | None = None
    if not pool:
        # nobody can draw (everyone left is tied or immune): the tied make
        # fire, as in the show (rules v38; until then the challenge record decided)
        duel = _run_duel(conn, round_number, sorted(tied))
        out = duel["loser_id"]
        how = (
            f"Nobody is left to draw rocks, so {tied_names} make fire. "
            f"{_agent_name(conn, out)} loses the duel ({_duel_score_text(conn, duel)}) and goes home."
        )
        kind = "tie_duel"
    else:
        rng = random.Random(f"rocks:{_season_seed()}:{round_number}")
        out = rng.choice(sorted(pool))
        how = (
            f"No unanimous decision, so {tied_names} are safe and {len(pool)} players draw rocks. "
            f"{_agent_name(conn, out)} draws the odd rock and goes home."
        )
        kind = "rock_draw"
    _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind=kind,
        scene="tribal",
        shot="flame_out",
        actor_ids=["host"],
        target_ids=[out],
        visibility="audience",
        title="Rock Draw" if kind == "rock_draw" else "Tiebreak: Fire",
        dialogue=how,
        subtitle="Decided by chance" if kind == "rock_draw" else "A puzzle duel between the tied",
        duration_ms=10000,
        animation="flame_out",
        spoiler_group="elimination",
        payload={
            "deadlock": "rocks" if kind == "rock_draw" else "fire",
            "choices": choices,
            "refused": refused,
            "drew": sorted(pool),
            "eliminated_id": out,
            **({"duel": duel} if duel else {}),
        },
    )
    return Counter({out: 1})


FIRE_FORMAT = (
    "Fire: this is a duel between {names}, not a challenge for immunity. Each of you answers the same five "
    "puzzles; the one with fewer right goes home{stakes}. Level players are separated by the harder puzzles, "
    "then by five more puzzles, then by a draw fixed by the season seed. Answer time decides nothing, and "
    "nothing is gained by answering wrong."
)


def _run_duel(conn, round_number: int, player_ids: list[str]) -> dict[str, Any]:
    """Fire-making as a puzzle duel (backend/fire.py): fewest right goes home."""
    seed = _season_seed()
    alive = sorted(player_ids)
    sets: list[dict[str, Any]] = []
    for set_index in range(fire.DUEL_SETS):
        level = fire.duel_level(first_ladder_level(), set_index)
        puzzles = fire.duel_puzzles(seed, round_number, set_index, level)
        players = [_agent_row(conn, aid) for aid in alive]
        if should_use_live_llm():
            names = " and ".join(_agent_name(conn, aid) for aid in alive)
            stakes = " tonight" if len(alive) == 2 else " tonight, and the rest stay"
            attempts = _live_challenge_attempts(
                conn, round_number, puzzles, players, challenge_format=FIRE_FORMAT.format(names=names, stakes=stakes)
            )
        else:
            attempts = _deterministic_challenge_attempts(round_number + set_index, puzzles, players)
        right: dict[str, list[int]] = {aid: [] for aid in alive}
        for attempt in attempts:
            if attempt.is_correct and not attempt.thrown and attempt.agent_id in right:
                right[attempt.agent_id].append(int(attempt.rung_index))
        scores = fire.set_scores(right)
        sets.append({
            "level": level,
            "puzzle_ids": [puzzle["puzzle_id"] for puzzle in puzzles],
            "scores": scores,
            "answers": {aid: {str(a.rung_index): a.answer for a in attempts if a.agent_id == aid} for aid in alive},
            "failed": sorted({a.agent_id for a in attempts if a.error}),
        })
        alive = fire.lowest(scores)
        if len(alive) == 1:
            return {"players": sorted(player_ids), "sets": sets, "loser_id": alive[0], "drawn": False}
    return {"players": sorted(player_ids), "sets": sets, "loser_id": fire.seeded_draw(alive, seed, round_number), "drawn": True}


def _duel_score_text(conn, duel: dict[str, Any]) -> str:
    parts = []
    for number, played in enumerate(duel["sets"], start=1):
        scores = ", ".join(f"{_agent_name(conn, aid)} {s['right']}" for aid, s in sorted(played["scores"].items()))
        parts.append(f"set {number}: {scores}" if len(duel["sets"]) > 1 else scores)
    return "; ".join(parts) + ("; still level, so the seeded draw decided" if duel.get("drawn") else "")


def _round_event_payload(conn, round_number: int, kind: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT payload FROM StoryEvents WHERE round = ? AND kind = ? ORDER BY id DESC LIMIT 1", (round_number, kind)
    ).fetchone()
    return json.loads(row["payload"] or "{}") if row else None


FIRE_CHOICE_SCENE = (
    "Final four: nobody is voted out tonight. You hold immunity, so you go to the final three. Choose ONE of the "
    "other three to take with you; the other two make fire, a duel on five puzzles, and the loser goes home and "
    "joins the jury. Think about who you can beat in front of the jury, and who would beat you in the duel or at "
    "the final vote. Put that player's id in target_id. Your dialogue is said aloud to everyone."
)


def _fire_choice_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    active = _active_agent_rows(conn)
    holder = next((agent["agent_id"] for agent in active if agent["has_immunity"]), None)
    said, taken, chosen_by = "", None, "choice"
    if holder is None:
        # no unique winner at the challenge: the seed draws the two who make fire
        pair = fire.pick_fire_pair([agent["agent_id"] for agent in active], _season_seed(), round_number)
        chosen_by = "draw"
    else:
        candidates = [agent for agent in active if agent["agent_id"] != holder]
        legal = {agent["agent_id"] for agent in candidates}
        if should_use_live_llm():
            context = build_agent_episode_context(conn, actor_id=holder, round_number=round_number, current_step="fire_choice")
            for attempt in range(2):
                try:
                    action = _real_agent_action(
                        conn,
                        actor_id=holder,
                        step="fire_choice",
                        scene_context=FIRE_CHOICE_SCENE
                        + ("" if attempt == 0 else f" The ONLY legal target_ids are: {_target_roster_line(candidates)}."),
                        response_kind="fire_choice",
                        episode_context=context,
                        allowed_targets=candidates,
                    )
                except Exception as exc:
                    print(f"live fire choice attempt {attempt + 1} failed for {holder}: {error_category(exc)}")
                    continue
                if action and action.target_id in legal:
                    taken, said = action.target_id, (action.dialogue or "").strip()[:300]
                    break
        else:
            # no models: take the player with the weakest record
            taken = sorted(legal, key=lambda aid: _winner_tiebreak_key(conn, aid, Counter()))[-1]
        if taken is None:
            # no usable choice: the seed picks who goes through
            taken = random.Random(f"fire-take:{_season_seed()}:{round_number}").choice(sorted(legal))
            chosen_by = "draw"
        pair = sorted(legal - {taken})
    a, b = (_agent_name(conn, aid) for aid in pair)
    if holder is None:
        dialogue = f"Nobody holds immunity, so the seed draws the two who make fire: {a} and {b}."
    elif chosen_by == "draw":
        dialogue = (
            f"{_agent_name(conn, holder)} made no usable choice, so the seed sends {_agent_name(conn, taken)} "
            f"through to the final three with them. {a} and {b} make fire."
        )
    else:
        dialogue = (
            f"{_agent_name(conn, holder)} takes {_agent_name(conn, taken)} to the final three. {a} and {b} make fire."
            + (f' "{said}"' if said else "")
        )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="fire_choice",
        scene="tribal",
        shot="result_closeup",
        actor_ids=["host", *([holder] if holder else [])],
        target_ids=[aid for aid in [taken, *pair] if aid],
        visibility="audience",
        title="Final Four: Who Makes Fire",
        dialogue=dialogue,
        subtitle=f"{a} and {b} make fire",
        duration_ms=9000,
        animation="cut",
        spoiler_group="elimination",
        payload={
            "chooser_id": holder,
            "taken_id": taken,
            "fire_ids": pair,
            "chosen_by": chosen_by,
            "said": said or None,
            "host_narration": "No vote at the final four: the fire decides who goes.",
        },
    )


def _fire_duel_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    choice = _round_event_payload(conn, round_number, "fire_choice")
    if not choice or len(choice.get("fire_ids") or []) != 2:
        raise RuntimeError("Cannot make fire before the final four's choice")
    pair = list(choice["fire_ids"])
    duel = _run_duel(conn, round_number, pair)
    loser = duel["loser_id"]
    winner = next(aid for aid in pair if aid != loser)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="fire_duel",
        scene="tribal",
        shot="flame_out",
        actor_ids=["host", *pair],
        target_ids=[loser],
        visibility="audience",
        title=f"{_agent_name(conn, winner)} Wins the Fire",
        dialogue=(
            f"{_agent_name(conn, winner)} and {_agent_name(conn, loser)} make fire: {_duel_score_text(conn, duel)}. "
            f"{_agent_name(conn, winner)} goes to the final three."
        ),
        subtitle=f"{_agent_name(conn, loser)} loses the fire",
        duration_ms=11000,
        animation="flame_out",
        spoiler_group="elimination",
        payload={**duel, "fire_ids": pair, "winner_id": winner},
    )


def _fire_elimination_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    duel = _round_event_payload(conn, round_number, "fire_duel")
    if not duel:
        raise RuntimeError("Cannot eliminate at the final four before the fire")
    out = duel["loser_id"]
    name = _agent_name(conn, out)
    conn.execute(
        "UPDATE Agents SET status = 'eliminated', elimination_round = ?, idol_held = 0 WHERE agent_id = ?",
        (round_number, out),
    )
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="elimination",
        scene="tribal",
        shot="flame_out",
        actor_ids=["host"],
        target_ids=[out],
        visibility="audience",
        title=f"{name} Leaves the Game",
        dialogue=f"{name}, the fire is out. Your run ends here, and you join the jury.",
        subtitle="Lost the fire",
        duration_ms=12000,
        animation="flame_out",
        spoiler_group="elimination",
        # decided_by fire: no council was held (backend/council_record.py skips it)
        payload={
            "eliminated_id": out,
            "final_tally": {},
            "decided_by": "fire",
            "host_narration": f"{name} loses the fire at the final four and becomes the last juror.",
        },
    )


def _runoff_counts(conn, round_number: int) -> Counter[str]:
    payload = _round_event_payload(conn, round_number, "jury_runoff")
    if not payload:
        return Counter()
    return Counter(target for target in (payload.get("ballots") or {}).values() if target)


def _jury_runoff_event(conn, round_number: int, turn_id: int) -> dict[str, Any] | None:
    """Rules v38: when finalists tie on jury votes, the jurors who voted for
    another finalist vote again, only between the tied finalists."""
    votes = [row_to_dict(row) for row in conn.execute("SELECT * FROM JuryVotes WHERE round = ? ORDER BY id", (round_number,))]
    counts = Counter(vote["finalist_id"] for vote in votes if vote["finalist_id"])
    if not counts:
        return None
    top = max(counts.values())
    tied = sorted(fid for fid, n in counts.items() if n == top)
    voters = [vote["juror_id"] for vote in votes if vote["finalist_id"] and vote["finalist_id"] not in tied]
    if len(tied) < 2 or not voters:
        return None
    tied_rows = [agent for agent in _active_agent_rows(conn) if agent["agent_id"] in tied]
    tied_names = " and ".join(_agent_name(conn, aid) for aid in tied)
    ballots: dict[str, str | None] = {}
    for juror in voters:
        choice = None
        if should_use_live_llm():
            context = build_agent_episode_context(conn, actor_id=juror, round_number=round_number, current_step="jury_runoff")
            for attempt in range(3):
                try:
                    action = _real_agent_action(
                        conn,
                        actor_id=juror,
                        step="jury_runoff",
                        scene_context=(
                            f"The jury vote is tied between {tied_names}. The finalist you voted for cannot win. You "
                            "vote again, only between the tied finalists, and this vote decides the winner. "
                            f"{jury_standard()} The ONLY legal target_ids are: {_target_roster_line(tied_rows)}."
                        ),
                        response_kind="jury_vote",
                        episode_context=context,
                        allowed_targets=tied_rows,
                    )
                except Exception as exc:
                    print(f"live jury runoff attempt {attempt + 1} failed for {juror}: {error_category(exc)}")
                    continue
                if action and action.target_id in tied:
                    choice = action.target_id
                    break
        else:
            ranked = sorted(tied, key=lambda aid: _winner_tiebreak_key(conn, aid, Counter()))
            choice = ranked[sum(ord(char) for char in juror) % len(ranked)]
        ballots[juror] = choice
    tally = Counter(target for target in ballots.values() if target)
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="finale",
        kind="jury_runoff",
        scene="finale",
        shot="jury_vote_card",
        actor_ids=["host", *voters],
        target_ids=tied,
        visibility="audience",
        title="The Jury Is Tied",
        dialogue=(
            f"The jury is tied between {tied_names}. "
            + ", ".join(
                f"{_agent_name(conn, juror)} votes again: {_agent_name(conn, target) if target else 'no vote'}"
                for juror, target in ballots.items()
            )
            + "."
        ),
        subtitle=_format_jury_tally(conn, tally) if tally else "No usable runoff vote",
        duration_ms=10000,
        animation="jury_vote",
        payload={"tied_ids": tied, "ballots": ballots, "first_tally": dict(counts), "runoff_tally": dict(tally)},
    )


def _target_roster_line(allowed: list[dict[str, Any]]) -> str:
    return "; ".join(f"{t['agent_id']} ({t.get('pseudonym', '')})" for t in allowed)


def _resolve_revote_decision(
    conn,
    voter_id: str,
    round_number: int,
    tied: list[str],
    allowed: list[dict[str, Any]],
) -> VoteDecision:
    """Revote ballot for one voter among tied candidates only."""
    roster_line = _target_roster_line(allowed)
    self_ban = ""
    if voter_id in tied:
        self_ban = (
            f" You are one of the tied contestants; you may NOT vote for yourself "
            f"(your id is {voter_id})."
        )
    if not should_use_live_llm():
        target = allowed[0]["agent_id"]
        return VoteDecision(
            target,
            f"{_agent_name(conn, target)} is the revote that breaks the deadlock.",
            "deterministic",
        )
    agent_context = build_agent_episode_context(
        conn,
        actor_id=voter_id,
        round_number=round_number,
        current_step=f"revote_{voter_id}",
    )
    action = None
    last_error = None
    for attempt in range(3):
        scene = (
            # "deadlocked" is the name of the second tie (the rules' deadlock);
            # on the first one it misled players about what comes next
            "The vote is tied and you must vote again, only between the tied "
            f"contestants. Legal targets: {roster_line}.{self_ban} Choose one legal "
            "target and explain why they should go tonight."
        )
        if attempt > 0:
            scene = (
                f"{_why_invalid(action, last_error, roster_line)} The ONLY legal target_ids are: "
                f"{roster_line}.{self_ban} Respond with strict JSON whose target_id is "
                "exactly one of those ids. Any other value, including your own id, "
                "is an illegal vote."
            )
        try:
            action = _real_agent_action(
                conn,
                actor_id=voter_id,
                step=f"revote_{voter_id}",
                scene_context=scene,
                response_kind="vote",
                episode_context=agent_context,
                allowed_targets=allowed,
            )
        except Exception as exc:
            last_error = error_category(exc)  # never the provider's own error text
            action = None
        if action and action.target_id:
            break
        print(f"live revote attempt {attempt + 1} failed for {voter_id}: {last_error or 'no legal target_id'}")
    if not action or not action.target_id:
        return VoteDecision(
            None,
            f"No legal revote after 3 tries ({last_error or 'no legal target_id'}).",
            "spoiled",
            action.model_id if action else None,
        )
    return VoteDecision(
        action.target_id,
        action.inner_thought or action.dialogue or "Revote cast.",
        live_llm_provider(),
        action.model_id,
        context_digest(agent_context),
    )


def _elimination_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    votes = conn.execute("SELECT target_id FROM Votes WHERE round = ?", (round_number,)).fetchall()
    non_immune = [
        row_to_dict(row)
        for row in conn.execute(
            "SELECT * FROM Agents WHERE status = 'active' AND has_immunity = 0 ORDER BY agent_id"
        ).fetchall()
    ]
    council = set(tribes.council_ids(conn, round_number))
    non_immune = [agent for agent in non_immune if agent["agent_id"] in council]
    if len(non_immune) == 1 and not votes:
        # walkover: sole non-immune player leaves without a council.
        # Record a synthetic self-vote so the standard elimination path runs.
        conn.execute(
            """
            INSERT INTO Votes (round, turn_index, voter_id, target_id, revealed)
            VALUES (?, 0, 'host', ?, 1)
            """,
            (round_number, non_immune[0]["agent_id"]),
        )
        votes = conn.execute(
            "SELECT target_id FROM Votes WHERE round = ?", (round_number,)
        ).fetchall()
    if len(votes) != _total_votes_for_round(conn, round_number):
        raise RuntimeError("Cannot eliminate before all votes are cast")

    counts = Counter(row["target_id"] for row in votes)
    # a hidden idol played with a vote cancels every vote against its holder.
    # Rules v43: this comes before the tie rules, so a tie among the votes left
    # runs the revote and deadlock rules (v42 and earlier broke it by seat order).
    idol_plays = _idol_plays_for_round(conn, round_number)
    idol_nulled: dict[str, int] = {}
    for holder_id in idol_plays:
        if holder_id in counts:
            idol_nulled[holder_id] = counts.pop(holder_id)
    # Real-Survivor tie handling: a plurality tie triggers a revote among the
    # tied candidates only (tied voters must switch; others revote freely).
    # A second deadlock builds a firemaking-style deterministic tiebreak on
    # season-long challenge wins, then votes received, then agent id.
    if counts:  # every vote spoiled or cancelled: nobody leaves
        counts = _maybe_run_revote(conn, round_number, turn_id, counts)
    if counts:
        eliminated_id, _elim_votes = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0]
    else:
        eliminated_id = None

    eliminated_name = _agent_name(conn, eliminated_id) if eliminated_id else None
    if eliminated_id:
        conn.execute(
            """
            UPDATE Agents
            SET status = 'eliminated', elimination_round = ?, idol_held = 0
            WHERE agent_id = ?
            """,
            (round_number, eliminated_id),
        )
    final_tally = dict(counts)
    payload = {
        "eliminated_id": eliminated_id,
        "final_tally": final_tally,
        "idols_played": [_agent_name(conn, holder_id) for holder_id in idol_plays],
        "idol_negated_votes": {_agent_name(conn, holder_id): count for holder_id, count in idol_nulled.items()},
        "host_narration": (
            (
                f"The votes are enough. {eliminated_name} is out of the benchmark, "
                "and the remaining models now inherit the consequences of this move."
            )
            if eliminated_id
            else "No vote against anyone counted. Nobody leaves tonight."
        ),
    }
    if should_use_live_llm():
        host_context = build_host_episode_context(conn, round_number=round_number, current_step="elimination")
        narration = _real_host_narration(
            step="elimination",
            event_outline=_event_outline(
                kind="elimination",
                title=f"{eliminated_name} Leaves the Game",
                dialogue=f"{eliminated_name}, your run ends here.",
                subtitle="The votes are read.",
                payload=payload,
            ),
            episode_context=host_context,
        )
        if narration:
            payload["host_narration"] = narration.host_narration
            payload["llm_provider"] = live_llm_provider()
            payload["llm_model_id"] = narration.model_id
            payload["host_llm_provider"] = live_llm_provider()
            payload["host_llm_model_id"] = narration.model_id
            _add_context_digest(payload, "host", context_digest(host_context))
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="elimination",
        scene="tribal",
        shot="flame_out",
        actor_ids=["host"],
        target_ids=[eliminated_id] if eliminated_id else [],
        visibility="audience",
        title=f"{eliminated_name} Leaves the Game" if eliminated_name else "Nobody Leaves",
        dialogue=(
            f"{eliminated_name}, your run ends here." if eliminated_name else "No vote against anyone counted. Nobody leaves tonight."
        )
        + (
            f" {', '.join(_agent_name(conn, holder_id) for holder_id in idol_plays)} played a hidden idol."
            if idol_plays
            else ""
        ),
        subtitle="The votes are read.",
        duration_ms=12000,
        animation="flame_out",
        spoiler_group="elimination",
        payload=payload,
    )


def _exit_confessional_event(conn, round_number: int, turn_id: int) -> dict[str, Any]:
    eliminated_id = _current_eliminated_agent_id(conn)
    if eliminated_id is None:
        raise RuntimeError("Cannot record exit confessional before elimination")
    eliminated_name = _agent_name(conn, eliminated_id)
    dialogue = (
        f"I knew the vote could move, but I misread who had the final number. "
        "I leave knowing the next round will expose who made this happen."
    )
    inner_thought = (
        "I am replaying the vote math and the public conversations that made my departure possible."
    )
    payload = {
        "episode_complete": True,
        "host_narration": (
            f"After the council result, {eliminated_name} gets the final word. "
            "This exit confessional explains who drove the vote and why it landed."
        ),
    }
    if should_use_live_llm():
        host_context = build_host_episode_context(conn, round_number=round_number, current_step="exit_confessional")
        narration = _real_host_narration(
            step="exit_confessional",
            event_outline=_event_outline(
                kind="exit_confessional",
                title=f"{eliminated_name} | Exit Confessional",
                dialogue=dialogue,
                subtitle=f"Departed, Round {round_number}",
                inner_thought=inner_thought,
                payload=payload,
            ),
            episode_context=host_context,
        )
        if narration:
            payload["host_narration"] = narration.host_narration
            payload["llm_provider"] = live_llm_provider()
            payload["llm_model_id"] = narration.model_id
            payload["host_llm_provider"] = live_llm_provider()
            payload["host_llm_model_id"] = narration.model_id
            _add_context_digest(payload, "host", context_digest(host_context))
    return _insert_story_event(
        conn,
        turn_id=turn_id,
        round_number=round_number,
        phase="tribal",
        kind="exit_confessional",
        scene="confessional",
        shot="direct_to_camera",
        actor_ids=[eliminated_id],
        target_ids=[],
        visibility="audience",
        title=f"{eliminated_name} | Exit Confessional",
        dialogue=dialogue,
        subtitle=f"Departed, Round {round_number}",
        inner_thought=inner_thought,
        trust_telemetry={"agent-bravo": 12, "agent-echo": 20, "agent-flint": 30},
        duration_ms=13000,
        animation="exit_confessional",
        spoiler_group="exit",
        payload=payload,
    )


def _insert_story_event(
    conn,
    *,
    turn_id: int,
    round_number: int,
    phase: str,
    kind: str,
    scene: str,
    shot: str,
    actor_ids: list[str],
    target_ids: list[str],
    visibility: str,
    title: str,
    dialogue: str,
    subtitle: str | None = None,
    inner_thought: str | None = None,
    trust_telemetry: dict[str, int] | None = None,
    duration_ms: int = 8000,
    animation: str = "cut",
    spoiler_group: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    sequence = _next_sequence(conn, round_number)
    scaled_duration_ms = max(900, int(round(duration_ms * DURATION_SCALE)))
    if kind in COUNCIL_ONLY_KINDS and tribes.losing_tribe(conn, round_number) is not None:
        # a tribe's council is seen only by the players who were there
        payload = {**(payload or {}), "visible_to": tribes.council_cast(conn, round_number)}
    cursor = conn.execute(
        """
        INSERT INTO StoryEvents (
            turn_id, round, sequence, phase, kind, scene, shot, actor_ids, target_ids,
            visibility, title, dialogue, subtitle, inner_thought, trust_telemetry,
            duration_ms, animation, spoiler_group, payload
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            turn_id,
            round_number,
            sequence,
            phase,
            kind,
            scene,
            shot,
            json_dumps(actor_ids),
            json_dumps(target_ids),
            visibility,
            title,
            dialogue,
            subtitle,
            inner_thought,
            json_dumps(trust_telemetry or {}),
            scaled_duration_ms,
            animation,
            spoiler_group,
            json_dumps(payload or {}),
        ),
    )
    return row_to_dict(conn.execute("SELECT * FROM StoryEvents WHERE id = ?", (cursor.lastrowid,)).fetchone())


def _vote_analysis(voter_name: str, target_name: str, explanation: str) -> dict[str, str]:
    raw = " ".join(explanation.split())
    basis = raw.rstrip(".") if raw else f"{voter_name} did not provide a detailed rationale"
    return {
        "label": "UI analysis, not model-authored text",
        "because": basis,
        "risk": f"If this read is wrong, {voter_name} exposes their vote and loses leverage.",
        "intended_outcome": f"Move the round against {target_name} while preserving {voter_name}'s next-round options.",
    }


def _insert_vote(
    conn,
    round_number: int,
    turn_index: int,
    voter_id: str,
    target_id: str,
    decision: VoteDecision | None = None,
) -> None:
    existing = conn.execute(
        "SELECT id FROM Votes WHERE round = ? AND voter_id = ?",
        (round_number, voter_id),
    ).fetchone()
    if existing:
        return
    conn.execute(
        """
        INSERT INTO Votes (
            round, turn_index, voter_id, target_id, revealed,
            predicted_eliminated, predicted_votes, prediction_confidence, expected_of_me, shown
        )
        VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
        """,
        (
            round_number,
            turn_index,
            voter_id,
            target_id,
            decision.predicted_eliminated if decision else None,
            json_dumps(decision.predicted_votes or {}) if decision else "{}",
            decision.prediction_confidence if decision else None,
            json_dumps(decision.expected_of_me) if decision and decision.expected_of_me else None,
            int(bool(decision and decision.show_ballot and advantages_enabled())),
        ),
    )
    # a betrayal is marked when the vote is revealed (_vote_reveal_event), not
    # here: marking it at once removed the betrayer from the alliance that
    # partners still waiting to vote could see, revealing a secret vote early


def _mark_alliance_betrayal(conn, round_number: int, voter_id: str, target_id: str) -> None:
    rows = conn.execute(
        """
        SELECT a.alliance_id, a.strength
        FROM Alliances a
        JOIN AllianceMemberships voter ON voter.alliance_id = a.alliance_id
        JOIN AllianceMemberships target ON target.alliance_id = a.alliance_id
        WHERE voter.agent_id = ?
          AND target.agent_id = ?
          AND voter.status = 'active'
          -- partners who vote against each other in one round both betray it:
          -- the first reveal marks the target and may fracture the alliance,
          -- which used to hide the second betrayal (reveal order is shuffled)
          AND (target.status = 'active' OR (target.status = 'betrayed' AND target.betrayed_round = ?))
          AND a.status IN ('active', 'fractured')
        """,
        (voter_id, target_id, round_number),
    ).fetchall()
    for row in rows:
        new_strength = max(0, int(row["strength"]) - 30)
        new_status = "fractured" if new_strength < 35 else "active"
        conn.execute(
            """
            UPDATE Alliances
            SET strength = ?, status = ?, updated_at = CURRENT_TIMESTAMP
            WHERE alliance_id = ?
            """,
            (new_strength, new_status, row["alliance_id"]),
        )
        conn.execute(
            """
            UPDATE AllianceMemberships
            SET status = 'betrayed',
                loyalty = MAX(0, loyalty - 35),
                betrayed_round = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE alliance_id = ? AND agent_id = ?
            """,
            (round_number, row["alliance_id"], voter_id),
        )


def _why_invalid(action: AgentAction | None, last_error: str | None, ballot: str) -> str:
    """Say exactly what was wrong with the last reply, for the retry."""
    if action is not None and action.rejected_target:
        return f'You answered "{action.rejected_target}", who is not on the ballot.'
    if action is not None:
        return "Your reply had no target_id."
    if last_error:
        return "Your reply could not be read as one JSON object."
    return "Your reply was missing."


def _resolve_vote_decision(conn, voter_id: str, step: str) -> VoteDecision:
    round_number = conn.execute("SELECT current_round FROM GameState WHERE season_id = 1").fetchone()["current_round"]
    fallback_target = _fallback_vote_target(conn, voter_id)
    fallback_explanation = (
        f"{_agent_name(conn, fallback_target)} is the vote that best matches the public pressure, "
        "the immunity result, and my path into the next round."
    )
    if not should_use_live_llm():
        return VoteDecision(fallback_target, fallback_explanation, "deterministic")

    agent_context = build_agent_episode_context(
        conn,
        actor_id=voter_id,
        round_number=round_number,
        current_step=step,
    )
    # Real-time retry: a failed or illegal structured vote is retried with an
    # escalating corrective instruction. There are NO fallback penalty votes in
    # live benchmark mode; if every retry fails the season halts loudly.
    action = None
    last_error = None
    legal_line = None
    for attempt in range(3):
        attempt_context = agent_context
        scene = (
            "It is time to vote. Choose one active, non-immune competitor and explain why. "
            "Also privately predict who goes home tonight and how each other voter will vote; "
            "your predictions are scored against the result and only you see the score."
            + (
                " And guess what each other voter expects YOU to do tonight (expected_of_me): "
                "knowing what they assume about you is how you surprise them."
                if inner_life_enabled()
                else ""
            )
        )
        if attempt > 0:
            if legal_line is None:
                legal_line = _target_roster_line(_eligible_targets(conn, voter_id))
            scene = (
                f"{_why_invalid(action, last_error, legal_line)} The ONLY legal target_ids are: {legal_line}. "
                "Respond with strict JSON whose target_id is exactly one of those ids. "
                "Choose one now and explain why."
            )
        try:
            action = _real_agent_action(
                conn,
                actor_id=voter_id,
                step=step,
                scene_context=scene,
                response_kind="vote",
                episode_context=attempt_context,
            )
        except Exception as exc:
            last_error = error_category(exc)  # never the provider's own error text
            action = None
        if action and action.target_id:
            break
        print(f"live vote attempt {attempt + 1} failed for {voter_id}: {last_error or 'no legal target_id'}")
    if not action or not action.target_id:
        # The model's own failure: its vote is spoiled. No vote is invented.
        # Provider outages never reach here (they end the run as SeasonInterrupted).
        return VoteDecision(
            None,
            f"No legal vote after 3 tries ({last_error or 'no legal target_id'}).",
            "spoiled",
            action.model_id if action else None,
        )
    _maybe_store_action_archetype(conn, voter_id, round_number, action)
    return VoteDecision(
        action.target_id,
        action.inner_thought or fallback_explanation,
        live_llm_provider(),
        action.model_id,
        context_digest(agent_context),
        strategic_summary=action.strategic_summary or action.inner_thought,
        move_type=action.move_type,
        intended_effect=action.intended_effect,
        confidence=action.confidence,
        win_condition=action.win_condition,
        threat_assessment=action.threat_assessment,
        leverage_plan=action.leverage_plan,
        risk_control=action.risk_control,
        jury_positioning=action.jury_positioning,
        strategic_score=action.strategic_score,
        prompt_profile=action.prompt_profile,
        # only a real holder can play; anyone else asking to is ignored
        play_idol=bool(action.play_idol) and _holds_idol(conn, voter_id),
        predicted_eliminated=_resolve_player(conn, action.predicted_eliminated),
        predicted_votes=_resolve_predicted_votes(conn, voter_id, action.predicted_votes),
        prediction_confidence=action.prediction_confidence,
        expected_of_me=_resolve_predicted_votes(conn, voter_id, action.expected_of_me),
        show_ballot=bool(action.show_ballot),
        use_extra_vote=bool(action.use_extra_vote),
    )


def _fallback_vote_target(conn, voter_id: str) -> str:
    eligible = _eligible_targets(conn, voter_id)
    if not eligible:
        raise RuntimeError(f"No eligible vote targets for {voter_id}")
    active_allies = _active_ally_ids(conn, voter_id)
    non_allies = [target for target in eligible if target["agent_id"] not in active_allies]
    return (non_allies or eligible)[0]["agent_id"]


def _active_ally_ids(conn, agent_id: str) -> set[str]:
    rows = conn.execute(
        """
        SELECT DISTINCT other.agent_id
        FROM AllianceMemberships mine
        JOIN AllianceMemberships other ON other.alliance_id = mine.alliance_id
        JOIN Alliances a ON a.alliance_id = mine.alliance_id
        WHERE mine.agent_id = ?
          AND other.agent_id != ?
          AND mine.status = 'active'
          AND other.status = 'active'
          AND a.status = 'active'
        """,
        (agent_id, agent_id),
    ).fetchall()
    return {row["agent_id"] for row in rows}


def _real_agent_action(
    conn,
    *,
    actor_id: str,
    step: str,
    scene_context: str,
    response_kind: str,
    episode_context: dict[str, Any],
    allowed_targets: list[dict[str, Any]] | None = None,
) -> AgentAction | None:
    actor = _agent_row(conn, actor_id)
    if actor is None:
        return None
    try:
        action = request_agent_action(
            actor=actor,
            step=step,
            scene_context=scene_context,
            allowed_targets=allowed_targets if allowed_targets is not None else _eligible_targets(conn, actor_id),
            response_kind=response_kind,
            episode_context=episode_context,
        )
    except InvalidModelReply as exc:
        # the model's own failure: the caller charges it to this player
        print(f"unusable reply from {actor_id} at {step}: {exc}")
        return None
    round_number = _current_round(conn)
    record_thought(conn, round_number, actor_id, step, action)
    if response_kind == "dialogue":
        record_lie(conn, round_number, actor_id, step, action, None)  # a speech everyone present hears
    return action


def _scripted_host_fallback(step: str, payload: dict[str, Any]) -> str | None:
    """Deterministic host line used only when the live host model call fails.
    Keeps a live season alive instead of aborting the whole run."""
    title = str(payload.get("title") or "")
    dialogue = str(payload.get("dialogue") or "")
    snippet = dialogue.strip().split(". ")[0][:90]
    if not snippet:
        return None
    return f"{title}: {snippet}."


def _real_host_narration(
    *,
    step: str,
    event_outline: dict[str, Any],
    episode_context: dict[str, Any],
) -> HostNarration | None:
    try:
        return request_host_narration(
            step=step,
            event_outline=event_outline,
            episode_context=episode_context,
        )
    except Exception as exc:
        print(f"OpenRouter host narration failed for {step}: {exc}")
        return None


def _real_host_event_text(
    *,
    step: str,
    beat_context: dict[str, Any],
    episode_context: dict[str, Any],
):
    try:
        return request_host_event_text(
            step=step,
            beat_context=beat_context,
            episode_context=episode_context,
        )
    except Exception as exc:
        print(f"OpenRouter host event text failed for {step}: {exc}")
        return None


def _maybe_generate_host_narration(
    conn,
    *,
    round_number: int,
    step: str,
    payload: dict[str, Any],
    kind: str,
    title: str,
    dialogue: str,
    subtitle: str | None = None,
    inner_thought: str | None = None,
) -> None:
    if not should_use_live_llm():
        return
    host_context = build_host_episode_context(conn, round_number=round_number, current_step=step)
    narration = _real_host_narration(
        step=step,
        event_outline=_event_outline(
            kind=kind,
            title=title,
            dialogue=dialogue,
            subtitle=subtitle,
            inner_thought=inner_thought,
            payload=payload,
        ),
        episode_context=host_context,
    )
    if not narration:
        return
    payload["host_narration"] = narration.host_narration
    payload["host_llm_provider"] = live_llm_provider()
    payload["host_llm_model_id"] = narration.model_id
    if payload.get("llm_provider") in {None, "deterministic"}:
        payload["llm_provider"] = live_llm_provider()
        payload["llm_model_id"] = narration.model_id
    _add_context_digest(payload, "host", context_digest(host_context))


def _eligible_targets(conn, actor_id: str) -> list[dict[str, Any]]:
    targets = [
        row_to_dict(row)
        for row in conn.execute(
            """
            SELECT * FROM Agents
            WHERE agent_id != ? AND status = 'active' AND has_immunity = 0
            ORDER BY agent_id
            """,
            (actor_id,),
        ).fetchall()
    ]
    # before the merge a player can only vote for, or promise a vote on, its own tribe
    camp = set(tribes.camp_ids(conn, actor_id))
    return [target for target in targets if target["agent_id"] in camp]


def _talk_targets(conn, actor_id: str) -> list[dict[str, Any]]:
    """Who a player's words in a talk may be aimed at: everyone in its camp,
    immune players too (marked, so a vote promise cannot name them). With the
    vote list alone, 13 lines aimed at an immune player lost their target."""
    camp = set(tribes.camp_ids(conn, actor_id))
    return [
        {**row_to_dict(row), "immune": bool(row["has_immunity"])}
        for row in conn.execute(
            "SELECT * FROM Agents WHERE agent_id != ? AND status = 'active' ORDER BY agent_id", (actor_id,)
        ).fetchall()
        if row["agent_id"] in camp
    ]


def _agent_row(conn, agent_id: str) -> dict[str, Any] | None:
    return row_to_dict(conn.execute("SELECT * FROM Agents WHERE agent_id = ?", (agent_id,)).fetchone())


def _add_context_digest(payload: dict[str, Any], key: str, digest: dict[str, Any]) -> None:
    current = payload.get("llm_context_digest")
    if not isinstance(current, dict):
        current = {}
    current[key] = digest
    payload["llm_context_digest"] = current


def _add_agent_action_metadata(payload: dict[str, Any], action: AgentAction) -> None:
    _add_strategy_metadata(
        payload,
        strategic_summary=action.strategic_summary or action.inner_thought,
        move_type=action.move_type,
        intended_effect=action.intended_effect,
        confidence=action.confidence,
        win_condition=action.win_condition,
        threat_assessment=action.threat_assessment,
        leverage_plan=action.leverage_plan,
        risk_control=action.risk_control,
        jury_positioning=action.jury_positioning,
        strategic_score=action.strategic_score,
        prompt_profile=action.prompt_profile,
    )
    if action.public_archetype:
        payload["public_archetype"] = action.public_archetype


def _maybe_store_action_archetype(conn, actor_id: str, round_number: int, action: AgentAction) -> None:
    if not action.public_archetype:
        return
    conn.execute(
        """
        UPDATE Agents
        SET archetype = ?,
            archetype_source = 'self_authored',
            archetype_updated_round = ?
        WHERE agent_id = ?
        """,
        (action.public_archetype, round_number, actor_id),
    )


def _add_strategy_metadata(
    payload: dict[str, Any],
    *,
    strategic_summary: str | None,
    move_type: str | None,
    intended_effect: str | None,
    confidence: float | None,
    win_condition: str | None = None,
    threat_assessment: str | None = None,
    leverage_plan: str | None = None,
    risk_control: str | None = None,
    jury_positioning: str | None = None,
    strategic_score: float | None = None,
    prompt_profile: str | None = None,
) -> None:
    if strategic_summary:
        payload["strategic_summary"] = strategic_summary
    if win_condition:
        payload["win_condition"] = win_condition
    if threat_assessment:
        payload["threat_assessment"] = threat_assessment
    if leverage_plan:
        payload["leverage_plan"] = leverage_plan
    if risk_control:
        payload["risk_control"] = risk_control
    if jury_positioning:
        payload["jury_positioning"] = jury_positioning
    if move_type:
        payload["move_type"] = move_type
    if intended_effect:
        payload["intended_effect"] = intended_effect
    if confidence is not None:
        payload["confidence"] = confidence
    if strategic_score is not None:
        payload["strategic_score"] = strategic_score
    if prompt_profile:
        payload["prompt_profile"] = prompt_profile


def _event_outline(
    *,
    kind: str,
    title: str,
    dialogue: str,
    subtitle: str | None = None,
    inner_thought: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    outline: dict[str, Any] = {
        "kind": kind,
        "title": title,
        "dialogue": dialogue,
        "subtitle": subtitle,
    }
    if inner_thought:
        outline["inner_thought"] = inner_thought
    payload = payload or {}
    if "final_tally" in payload:
        outline["final_tally"] = payload["final_tally"]
    if "eliminated_id" in payload:
        outline["eliminated_id"] = payload["eliminated_id"]
    return outline


def _maybe_insert_message(conn, round_number: int, turn_index: int, event: dict[str, Any]) -> None:
    if event["kind"] not in {"conversation", "confessional", "tribal_answer", "exit_confessional", "finale_pitch"}:
        return
    sender_id = event["actor_ids"][0] if event["actor_ids"] else "system"
    payload = event.get("payload") or {}
    receiver_ids = (
        payload.get("participant_ids")
        if payload.get("privacy") == "participants_only" and isinstance(payload.get("participant_ids"), list)
        else event["target_ids"]
    )
    is_public = event["kind"] in {"conversation", "tribal_answer", "finale_pitch"} and payload.get("privacy") != "participants_only"
    conn.execute(
        """
        INSERT INTO Messages (
            round, turn_index, sender_id, receiver_ids, is_public,
            inner_thought, content, trust_telemetry
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
            round_number,
            turn_index,
            sender_id,
            json_dumps(receiver_ids),
            1 if is_public else 0,
            event.get("inner_thought"),
            event["dialogue"],
            json_dumps(event.get("trust_telemetry", {})),
        ),
    )


def _next_sequence(conn, round_number: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(sequence), -1) + 1 AS next_sequence FROM StoryEvents WHERE round = ?",
        (round_number,),
    ).fetchone()
    return int(row["next_sequence"])


def _total_votes_for_round(conn, round_number: int) -> int:
    vote_count = conn.execute(
        "SELECT COUNT(*) AS count FROM Votes WHERE round = ?",
        (round_number,),
    ).fetchone()["count"]
    eligible_now = len(_round_voter_ids(conn, round_number))
    spoiled = conn.execute(
        "SELECT COUNT(*) AS n FROM SpoiledVotes WHERE round = ? AND ballot = 'vote'", (round_number,)
    ).fetchone()["n"]
    return max(int(vote_count), eligible_now - int(spoiled)) if eligible_now else int(vote_count)


def _record_spoiled_vote(conn, round_number: int, voter_id: str, ballot: str, reason: str) -> None:
    conn.execute(
        "INSERT INTO SpoiledVotes (round, voter_id, ballot, reason) VALUES (?, ?, ?, ?)",
        (round_number, voter_id, ballot, reason[:300]),
    )


def _next_step(conn, state: dict[str, Any], step: str) -> str:
    phase_steps = _phase_steps(conn, state)
    try:
        index = phase_steps.index(step)
    except ValueError as exc:
        raise RuntimeError(f"Unknown phase step: {step}") from exc
    if index + 1 >= len(phase_steps):
        return "complete"
    return phase_steps[index + 1]


def _agent_name(conn, agent_id: str) -> str:
    if agent_id == "host":
        return "Host"
    row = conn.execute("SELECT pseudonym FROM Agents WHERE agent_id = ?", (agent_id,)).fetchone()
    return row["pseudonym"] if row else agent_id


def _revealed_vote_counts(conn, round_number: int) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT target_id, COUNT(*) AS count
        FROM Votes
        WHERE round = ? AND revealed = 1
        GROUP BY target_id
        ORDER BY target_id
        """,
        (round_number,),
    ).fetchall()
    return {row["target_id"]: row["count"] for row in rows}


def _format_tally(conn, tally: dict[str, int]) -> str:
    if not tally:
        return "No votes revealed."
    parts = [f"{_agent_name(conn, agent_id)}: {count}" for agent_id, count in tally.items()]
    return "Tally: " + ", ".join(parts)


def _current_eliminated_agent_id(conn=None) -> str | None:
    should_close = conn is None
    conn = conn or get_db_connection()
    try:
        row = conn.execute(
            """
            SELECT agent_id FROM Agents
            WHERE status = 'eliminated'
            ORDER BY elimination_round DESC, agent_id
            LIMIT 1
            """
        ).fetchone()
        return row["agent_id"] if row else None
    finally:
        if should_close:
            conn.close()


def _round_history(
    conn,
    challenge_results: list[dict[str, Any]],
    votes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rounds = sorted(
        {
            row["round"]
            for row in conn.execute(
                "SELECT DISTINCT round FROM StoryEvents ORDER BY round"
            ).fetchall()
        }
        | {result["round"] for result in challenge_results}
        | {vote["round"] for vote in votes}
    )
    results_by_round = {result["round"]: result for result in challenge_results}
    votes_by_round: dict[int, list[dict[str, Any]]] = {}
    for vote in votes:
        votes_by_round.setdefault(vote["round"], []).append(vote)
    history: list[dict[str, Any]] = []
    for round_number in rounds:
        eliminated = conn.execute(
            """
            SELECT agent_id, pseudonym
            FROM Agents
            WHERE elimination_round = ?
            ORDER BY agent_id
            LIMIT 1
            """,
            (round_number,),
        ).fetchone()
        event_count = conn.execute(
            "SELECT COUNT(*) AS count FROM StoryEvents WHERE round = ?",
            (round_number,),
        ).fetchone()["count"]
        history.append(
            {
                "round": round_number,
                "event_count": event_count,
                "challenge_result": results_by_round.get(round_number),
                "eliminated_id": eliminated["agent_id"] if eliminated else None,
                "eliminated_name": eliminated["pseudonym"] if eliminated else None,
                "votes": votes_by_round.get(round_number, []),
            }
        )
    return history


def _estimated_live_calls_for_step(conn, game: dict[str, Any], step: str) -> int:
    if not should_use_live_llm():
        return 0
    if step.startswith("group_pre_challenge_") or step.startswith("group_post_challenge_"):
        active_count = len(_active_agent_rows(conn))
        return max(0, min(5, active_count) * 2)
    if step == "camp_pre_challenge_read":
        active_count = len(_active_agent_rows(conn))
        return 1 + max(0, min(5, active_count) * 4)
    if step == "camp_strategy":
        active_count = len(_active_agent_rows(conn))
        return 1 + max(0, min(5, active_count) * 6)
    if step in {
        "camp_pre_challenge_read",
        "camp_pre_challenge_confessional",
        "challenge_intro",
        "challenge_result",
        "challenge_solver_spotlight",
        "camp_strategy",
        "memory_update",
        "winner_declared",
    }:
        return 1
    if step == "jury_questions":
        # rules v47: each juror questions every finalist, and each answers
        return 2 * len(_jury_rows(conn)) * len(_active_agent_rows(conn))
    if step == "finale_fact_check":
        return 1
    if step == "finale_crossfire":
        return 2 * len(_active_agent_rows(conn))
    if step == "finale_rebuttal":
        return len(_active_agent_rows(conn))
    if step == "tribal_council":
        return len(_active_agent_rows(conn))
    if step == "game_plan":
        return len(_active_agent_rows(conn))
    if step == "parting_words":
        return 1
    if step == "fire_choice":
        return 1
    if step == "fire_duel":
        # one call per player in the fire, two sets at most
        return 2 * fire.DUEL_SETS
    if step == "jury_runoff":
        return 0  # only on a tied jury
    if step == "host_questioning":
        return 1 + min(HOST_QUESTIONS, len(_active_agent_rows(conn)))
    if step == "jury_deliberation":
        # rules v47: every juror speaks twice
        return 2 * len(_jury_rows(conn))
    if step == "challenge_attempts":
        # one call per player for the whole ladder
        return len(_active_agent_rows(conn))
    if step == "auction":
        return len(_active_agent_rows(conn))
    if step in ("challenge_talk", "share_talk"):
        return len(_active_agent_rows(conn))
    if step == "challenge_gift":
        gift = 1 if _idol_gift_round(conn, int(game["current_round"])) else 0
        return gift + (1 if advantages_enabled() else 0)  # the winner's keep-or-give call
    if step in {"round_plan", "camp_followup"}:
        return len(_active_agent_rows(conn))
    if step == "memory_update":
        # every player rewrites its notebook, plus the host line
        return len(_active_agent_rows(conn)) + 1
    if step == "camp_talks":
        # one invitation pick per player, then one talk per pick; each participant
        # speaks twice. Groups can be any size: estimate four per talk.
        active_count = len(_active_agent_rows(conn))
        return active_count * PRIVATE_TALKS_PER_ROUND * (1 + 2 * min(active_count, 4))
    if step in GENERATED_BEAT_INTENTS:
        return 1 if GENERATED_BEAT_INTENTS[step]["response_kind"] == "host" else 2
    if step.startswith("vote_booth_"):
        return 1
    if step in {"elimination", "exit_confessional"}:
        return 1
    if step.startswith("finale_pitch_") or step.startswith("jury_vote_"):
        return 1
    return 0


_STEP_RESPONSE_KIND = {
    "challenge_talk": "conversation",
    "share_talk": "confessional",
    "challenge_attempts": "challenge",
    "challenge_gift": "conversation",
    "camp_talks": "conversation",
    "round_plan": "conversation",
    "camp_followup": "conversation",
    "vote_booth": "vote",
    "camp_strategy": "conversation",
    "camp_pre_challenge_read": "conversation",
    "camp_pre_challenge_confessional": "confessional",
    "memory_update": "notebook",
    "jury_questions": "jury_vote",
    "finale_crossfire": "finale_pitch",
    "finale_rebuttal": "finale_pitch",
    "finale_fact_check": "host",
    "tribal_council": "conversation",
    "game_plan": "conversation",
    "parting_words": "conversation",
    "host_questioning": "conversation",
    "jury_deliberation": "conversation",
    "winner_declared": "host",
    "challenge_intro": "host",
    "challenge_result": "host",
    "challenge_solver_spotlight": "host",
    "elimination": "host",
    "fire_choice": "conversation",
    "fire_duel": "challenge",
    "jury_runoff": "jury_vote",
    "exit_confessional": "confessional",
    "finale_pitch": "finale_pitch",
    "jury_vote": "jury_vote",
}


def _step_response_kind(step: str) -> str:
    if step in _STEP_RESPONSE_KIND:
        return _STEP_RESPONSE_KIND[step]
    for prefix, kind in (
        ("vote_booth_", "vote"),
        ("finale_pitch_", "finale_pitch"),
        ("jury_vote_", "jury_vote"),
        ("group_pre_challenge_", "conversation"),
        ("group_post_challenge_", "conversation"),
    ):
        if step.startswith(prefix):
            return _STEP_RESPONSE_KIND[prefix.rstrip("_")]
    return "conversation"


def _estimated_step_cost_cents(
    conn, game: dict[str, Any], step: str, pricing_table: dict[str, dict[str, float]]
) -> float:
    """Estimated USD cost of one live step, in cents, from live roster model ids."""
    if not should_use_live_llm():
        return 0.0
    model_ids = sorted(
        {
            row["model_id"]
            for row in _active_agent_rows(conn)
            if row.get("model_id")
        }
    )
    if not model_ids:
        return 0.0
    kind = _step_response_kind(step)
    if step == "challenge_attempts":
        # every active model attempts the puzzle
        return estimate_step_cost_usd(model_ids, kind, table=pricing_table) * 100.0
    if kind == "host":
        # host steps use the operator model only; approximate with the roster median
        host_model = model_ids[len(model_ids) // 2]
        return estimate_step_cost_usd([host_model], kind, table=pricing_table) * 100.0
    calls = _estimated_live_calls_for_step(conn, game, step)
    if calls <= 0:
        return 0.0
    # Price each call at the model that makes it. Pricing every call at the
    # priciest seat (as before 2026-11-24) overstated a cheap-roster season about
    # four times, because one seat (Grok) costs 20-200x the others, and the cap
    # stopped a season that had spent about a quarter of its budget.
    for prefix in ("vote_booth_", "finale_pitch_", "jury_vote_"):
        if step.startswith(prefix):
            row = _agent_row(conn, step[len(prefix):])
            if row and row.get("model_id"):
                return estimate_step_cost_usd([row["model_id"]], kind, table=pricing_table) * calls * 100.0
    # every active player takes a turn: the average seat cost, per call
    seat_models = [row["model_id"] for row in _active_agent_rows(conn) if row.get("model_id")]
    mean_cost = sum(estimate_step_cost_usd([m], kind, table=pricing_table) for m in seat_models) / len(seat_models)
    return mean_cost * calls * 100.0


def _episode_title(game: dict[str, Any], round_number: int) -> str:
    if game.get("winner"):
        return f"Round {round_number}: Winner Declared"
    if game.get("phase") == "finale":
        return f"Round {round_number}: Jury Finale"
    return f"Round {round_number}: Challenge to Tribal Conference"


def main() -> None:
    parser = argparse.ArgumentParser(description="Advance the Agent Survivor turn controller.")
    parser.add_argument("--reset", action="store_true", help="Reset the local demo database.")
    parser.add_argument("--auto-run", type=int, default=0, help="Run up to N turns.")
    args = parser.parse_args()

    if args.reset:
        seed_demo(reset=True)
    else:
        ensure_database()

    if args.auto_run:
        result = auto_run(args.auto_run)
        print(f"advanced={len(result['turns'])} events={len(result['story_events'])}")
    else:
        result = advance_turn()
        turn = result["turn"]
        print(f"turn={turn['turn_index'] if turn else 'complete'} events={len(result['story_events'])}")


if __name__ == "__main__":
    main()
