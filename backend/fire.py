"""Fire-making, as a puzzle duel (rules v38).

In the show, since season 35, nobody is voted out at the final four: the
immunity winner takes one player to the final three, and the other two make
fire; the first to burn through the rope stays. A tie that leaves nobody to
draw rocks is settled the same way, between the tied players.

Here the fire is a duel on the season's puzzles: every player in it answers
the same five puzzles in one call, starting at the season's first ladder level
(the level a roster's challenges were tuned to). Fewest right goes home; level
players are separated by the harder puzzles (rung weights 1 to 5). Rules v48
(Danny, 2026-11-30): while they stay level the fire climbs a ladder, one level
harder each set, and above the top ladder level it goes on into master+N
puzzles that grow each step (challenge_bank.fire_ladder_puzzles), until one
player gets fewer right. Only after MAX_DUEL_SETS level sets does a draw fixed
by the season seed decide, and the record says so. Answer time decides nothing.

A fire the operator ordered replayed (backend/fire_replay.py) draws fresh
puzzles: replay_number counts the earlier fires of that round kept in the
audit table.

Standard library only; the engine (turn_controller) makes the calls.
"""

from __future__ import annotations

import random
from typing import Any

from .challenge_bank import LADDER_LEVELS, RUNG_WEIGHTS, fire_ladder_puzzles, ladder_for_round

# players left when the final four's fire replaces the vote
FIRE_AT = 4
# level sets before the seeded draw (rules v48: the ladder climbs every set; v38 had 2)
MAX_DUEL_SETS = 12
# sets a fire is expected to take, for the cost estimate
EXPECTED_SETS = 3
TOP_LEVEL = len(LADDER_LEVELS) - 1


def duel_level(first_level: int, set_index: int) -> int:
    """The set's step on the ladder: the ladder levels, then master+1, master+2, ... above the top."""
    return max(0, first_level) + set_index


def _key(round_number: int, set_index: int, replay: int) -> int:
    """A round number no season reaches, so no challenge of the season used these puzzles.
    The first fire of a round keeps the v38 numbering (1000 + 10 x round + set)."""
    if replay == 0 and set_index < 10:
        return 1000 + 10 * round_number + set_index
    return 20_000 + 2_000 * replay + 100 * round_number + set_index


def duel_puzzles(season_seed: int, round_number: int, set_index: int, level: int, replay: int = 0) -> list[dict[str, Any]]:
    """Five puzzles for one set of the fire, at ladder level `level` (above the top
    ladder level, the master+N steps)."""
    key = _key(round_number, set_index, replay)
    if level <= TOP_LEVEL:
        puzzles = ladder_for_round(season_seed, key, level)
    else:
        puzzles = fire_ladder_puzzles(season_seed, key, level - TOP_LEVEL)
    for puzzle in puzzles:
        puzzle["duel_set"] = set_index
    return puzzles


def replay_number(conn, round_number: int) -> int:
    """How many fires of this round the operator voided (backend/fire_replay.py)."""
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM VoidedRows WHERE table_name = 'StoryEvents' AND row_kind = 'fire_duel' AND row_round = ?",
            (round_number,),
        ).fetchone()
    except Exception:  # noqa: BLE001 - no audit table: never replayed
        return 0
    return int(row[0] if not hasattr(row, "keys") else row["n"])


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
