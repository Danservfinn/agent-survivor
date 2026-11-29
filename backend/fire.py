"""Fire-making, as a puzzle duel (rules v38).

In the show, since season 35, nobody is voted out at the final four: the
immunity winner takes one player to the final three, and the other two make
fire; the first to burn through the rope stays. A tie that leaves nobody to
draw rocks is settled the same way, between the tied players.

Here the fire is a duel on the season's puzzles: every player in it answers
the same five puzzles in one call, at the season's first ladder level (the
level a roster's challenges were tuned to). Fewest right goes home; level
players are separated by the harder puzzles (rung weights 1 to 5), then by a
second set of five one level up, then by a draw fixed by the season seed.
Answer time decides nothing.

Standard library only; the engine (turn_controller) makes the calls.
"""

from __future__ import annotations

import random
from typing import Any

from .challenge_bank import LADDER_LEVELS, RUNG_WEIGHTS, ladder_for_round

# players left when the final four's fire replaces the vote
FIRE_AT = 4
# sets of five puzzles before the seeded draw
DUEL_SETS = 2


def duel_level(first_level: int, set_index: int) -> int:
    return max(0, min(first_level + set_index, len(LADDER_LEVELS) - 1))


def duel_puzzles(season_seed: int, round_number: int, set_index: int, level: int) -> list[dict[str, Any]]:
    """Five puzzles no challenge of the season used: the ladder for a round
    number no season reaches (1000 + 10 x round + set)."""
    puzzles = ladder_for_round(season_seed, 1000 + 10 * round_number + set_index, level)
    for puzzle in puzzles:
        puzzle["duel_set"] = set_index
    return puzzles


def set_scores(right: dict[str, list[int]]) -> dict[str, dict[str, int]]:
    """right: each player's rungs answered right in one set (0 to 4)."""
    return {
        aid: {"right": len(set(rungs)), "weighted": sum(RUNG_WEIGHTS[r] for r in set(rungs) if 0 <= r < len(RUNG_WEIGHTS))}
        for aid, rungs in right.items()
    }


def lowest(scores: dict[str, dict[str, int]]) -> list[str]:
    """The players with the fewest right, then the lowest weighted score."""
    if not scores:
        return []
    worst = min((s["right"], s["weighted"]) for s in scores.values())
    return sorted(aid for aid, s in scores.items() if (s["right"], s["weighted"]) == worst)


def seeded_draw(players: list[str], season_seed: int, round_number: int) -> str:
    return random.Random(f"fire:{season_seed}:{round_number}").choice(sorted(players))


def pick_fire_pair(players: list[str], season_seed: int, round_number: int) -> list[str]:
    """No immunity holder to choose (no unique winner at the final four's
    challenge): the seed draws the two who make fire."""
    return sorted(random.Random(f"fire-pair:{season_seed}:{round_number}").sample(sorted(players), 2))


def players_at_round_start(conn, round_number: int) -> int:
    """Players still in when the round began: the ones left, plus anyone out this round."""
    active = conn.execute("SELECT COUNT(*) AS n FROM Agents WHERE status = 'active'").fetchone()["n"]
    gone = conn.execute(
        "SELECT COUNT(*) AS n FROM Agents WHERE status = 'eliminated' AND elimination_round = ?", (round_number,)
    ).fetchone()["n"]
    return int(active) + int(gone)


def is_fire_round(conn, round_number: int) -> bool:
    """The final four (after the merge, in a tribe season): no vote, the fire decides."""
    from . import tribes

    return players_at_round_start(conn, round_number) == FIRE_AT and not tribes.round_is_tribal(conn, round_number)
