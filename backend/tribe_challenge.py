"""The three tribe challenges, in rotation (backend/tribes.py for tribes).

- ladder: every member answers the same five puzzles; the higher tribe
  average wins (scored in turn_controller._tribe_ladder_result).
- relay: after a private huddle each member claims one puzzle or sits out;
  one member per puzzle. Most puzzles solved wins; ties go to the tribe
  that solved the harder puzzles (rules v16; before that the lower total time).
- battlefields: after a huddle each member submits a split of POINTS over
  three fields; the tribe's move is the average. Winning two fields wins;
  ties go to the tribe whose members agreed more.

Every tie that survives falls to a draw fixed by the season seed, so a
tribe challenge always sends one tribe to council.
"""

from __future__ import annotations

import random
from typing import Any

from .tribes import EMBER, TIDE, TRIBES

KINDS = ("ladder", "relay", "battlefields")
FIELDS = 3
POINTS = 12


def kinds() -> tuple[str, ...]:
    """The three kinds in rotation: since rules v35 battlefields and two games
    with no puzzles (backend/strategy_games.py); KINDS on the old schedule."""
    from .strategy_games import TRIBE_KINDS, puzzles_enabled

    return KINDS if puzzles_enabled() else TRIBE_KINDS


def kind_for_round(seed: int, round_number: int, first_round: int) -> str:
    """The season's rotation of the three kinds, in an order set by the seed."""
    order = list(kinds())
    random.Random(f"tribe-rotation:{seed}").shuffle(order)
    return order[(round_number - first_round) % len(order)]


def _draw(seed_key: str) -> str:
    return random.Random(seed_key).choice(TRIBES)


# ---------------------------------------------------------------- relay


def relay_size(sizes: dict[str, int], rungs: int) -> int:
    """Puzzles in the relay: one per member of the smaller tribe, five at most.
    The larger tribe sits members out, as in the show."""
    return max(1, min(rungs, *sizes.values()))


def clean_claim(raw: Any, puzzles: int) -> int | None:
    """A member's claim: a puzzle number 1..puzzles, or None (sit out, or unusable)."""
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return None
    return value if 1 <= value <= puzzles else None


def assign_relay(members: list[str], claims: dict[str, int | None], puzzles: int) -> dict[int, str]:
    """Who solves which puzzle (1-based). In seat order a member gets the
    puzzle it claimed if still free; puzzles left over go, in seat order, to
    members without one (those who claimed something first, then the rest)."""
    order = sorted(members)
    assigned: dict[int, str] = {}
    for member in order:
        claim = claims.get(member)
        if claim is not None and claim not in assigned:
            assigned[claim] = member
    busy = set(assigned.values())
    spare = [m for m in order if m not in busy and claims.get(m) is not None] + [
        m for m in order if m not in busy and claims.get(m) is None
    ]
    for puzzle in range(1, puzzles + 1):
        if puzzle not in assigned and spare:
            assigned[puzzle] = spare.pop(0)
    return assigned


def relay_winner(solved: dict[str, int], weighted: dict[str, int], seed_key: str) -> tuple[str, str]:
    """(winning tribe, what decided it). `weighted` is each tribe's solved
    puzzles weighted by difficulty (RUNG_WEIGHTS)."""
    if solved[EMBER] != solved[TIDE]:
        return (EMBER if solved[EMBER] > solved[TIDE] else TIDE), "puzzles solved"
    if weighted[EMBER] != weighted[TIDE]:
        return (EMBER if weighted[EMBER] > weighted[TIDE] else TIDE), "harder puzzles"
    return _draw(seed_key), "a draw of lots"


# ---------------------------------------------------------------- battlefields


def clean_split(raw: Any) -> list[int] | None:
    """A member's split: FIELDS whole, non-negative numbers adding up to POINTS."""
    if isinstance(raw, dict):
        raw = [raw.get(key) for key in sorted(raw)]
    if isinstance(raw, str):
        # a list written as text, "4-4-4" (rules v37)
        from .reply_types import numbers_from_text

        raw = numbers_from_text(raw)
    if not isinstance(raw, (list, tuple)) or len(raw) != FIELDS:
        return None
    try:
        values = [int(float(str(v).strip())) for v in raw]
    except (TypeError, ValueError):
        return None
    if any(v < 0 for v in values) or sum(values) != POINTS:
        return None
    return values


def tribe_move(splits: list[list[int]]) -> list[float] | None:
    """The tribe's move: the average of its members' valid splits."""
    if not splits:
        return None
    return [round(sum(split[i] for split in splits) / len(splits), 3) for i in range(FIELDS)]


def disagreement(splits: list[list[int]]) -> float:
    """How far the members' splits were from the tribe's move (0 = identical)."""
    move = tribe_move(splits)
    if move is None:
        return float("inf")
    return round(sum(abs(split[i] - move[i]) for split in splits for i in range(FIELDS)) / len(splits), 3)


def battle(splits: dict[str, list[list[int]]], seed_key: str) -> dict[str, Any]:
    """Resolve the three battlefields. A tribe with no usable split forfeits."""
    moves = {tribe: tribe_move(splits.get(tribe) or []) for tribe in TRIBES}
    result: dict[str, Any] = {"moves": moves, "fields_won": {EMBER: 0, TIDE: 0}}
    if moves[EMBER] is None or moves[TIDE] is None:
        if moves[EMBER] is None and moves[TIDE] is None:
            return {**result, "winner": _draw(seed_key), "decided_by": "a draw of lots"}
        return {**result, "winner": EMBER if moves[TIDE] is None else TIDE, "decided_by": "the other tribe made no move"}
    for i in range(FIELDS):
        if moves[EMBER][i] != moves[TIDE][i]:
            result["fields_won"][EMBER if moves[EMBER][i] > moves[TIDE][i] else TIDE] += 1
    won = result["fields_won"]
    if won[EMBER] != won[TIDE]:
        return {**result, "winner": EMBER if won[EMBER] > won[TIDE] else TIDE, "decided_by": "fields won"}
    gap = {tribe: disagreement(splits[tribe]) for tribe in TRIBES}
    result["disagreement"] = gap
    if gap[EMBER] != gap[TIDE]:
        return {**result, "winner": EMBER if gap[EMBER] < gap[TIDE] else TIDE, "decided_by": "the tribe that agreed more"}
    return {**result, "winner": _draw(seed_key), "decided_by": "a draw of lots"}
