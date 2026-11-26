"""Two tribes, swaps and a merge (SURVIVOR_TRIBES, on).

A season starts with the cast drawn into two tribes, Ember and Tide. Each
round the tribes compete; the losing tribe goes to council and votes out one
of its own. Tribes live apart: talks, whispers and listening in stay inside a
tribe, and a tribe learns only who the other voted out. Tribes can be redrawn
(a swap), and at merge_at(cast) players they become one group and the game
turns individual. The jury is the players voted out after the merge.

Agents.team_id holds a player's tribe now; TribeRounds remembers it per
round (who could attend which council); TribeEvents records the draw, swaps
and the merge. A season database with no draw (unit fixtures, seasons from
before tribes) behaves as one merged group throughout.
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
from typing import Any

EMBER, TIDE, MERGED = "Ember", "Tide", "merged"
TRIBES = (EMBER, TIDE)
MIN_CAST = 6  # smaller casts play as one group
# after a tribe council: a swap is forced when one tribe leads by this many
# players; otherwise it happens by chance, at most MAX_CHANCE_SWAPS a season
FORCED_SWAP_LEAD = 2
SWAP_CHANCE = 1 / 3
MAX_CHANCE_SWAPS = 2


def tribes_enabled() -> bool:
    return os.environ.get("SURVIVOR_TRIBES", "1").strip() != "0"


def merge_at(cast: int) -> int:
    """Players left when the tribes merge: 8 of 12 (two thirds of the cast)."""
    return cast - cast // 3


def _has(conn, table: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _active(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT agent_id, team_id FROM Agents WHERE status = 'active' ORDER BY agent_id").fetchall()


def phase(conn) -> str:
    """'tribes' while active players are split between Ember and Tide, else 'merged'."""
    return "tribes" if any(row["team_id"] in TRIBES for row in _active(conn)) else MERGED


def tribe_of(conn, agent_id: str) -> str | None:
    row = conn.execute("SELECT team_id FROM Agents WHERE agent_id = ?", (agent_id,)).fetchone()
    return row["team_id"] if row and row["team_id"] in TRIBES else None


def members(conn, tribe: str) -> list[str]:
    return [row["agent_id"] for row in _active(conn) if row["team_id"] == tribe]


def camp_ids(conn, agent_id: str) -> list[str]:
    """Everyone this player lives with (itself included): its tribe before the
    merge, every active player after."""
    tribe = tribe_of(conn, agent_id)
    if tribe is None or phase(conn) == MERGED:
        return [row["agent_id"] for row in _active(conn)]
    return members(conn, tribe)


def other_tribe(tribe: str) -> str:
    return TIDE if tribe == EMBER else EMBER


# ---------------------------------------------------------------- season flow


def _event(conn, round_number: int, kind: str, payload: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO TribeEvents (round, kind, payload) VALUES (?, ?, ?)", (round_number, kind, json.dumps(payload))
    )


def record(conn, round_number: int, kind: str, payload: dict[str, Any]) -> None:
    """Note something in the tribe record (for example a camp idol found)."""
    _event(conn, round_number, kind, payload)


def events(conn, kind: str | None = None) -> list[dict[str, Any]]:
    if not _has(conn, "TribeEvents"):
        return []
    rows = conn.execute("SELECT round, kind, payload FROM TribeEvents ORDER BY id").fetchall()
    return [
        {"round": row["round"], "kind": row["kind"], **json.loads(row["payload"] or "{}")}
        for row in rows
        if kind is None or row["kind"] == kind
    ]


def draw(conn, round_number: int, seed: int) -> dict[str, list[str]] | None:
    """Draw the starting tribes, once, by the season seed. None when tribes are
    off, the cast is too small, or the season is already under way."""
    if not tribes_enabled() or not _has(conn, "TribeEvents") or events(conn, "draw"):
        return None
    active = [row["agent_id"] for row in _active(conn)]
    started = conn.execute("SELECT 1 FROM ChallengeResults LIMIT 1").fetchone() or conn.execute(
        "SELECT 1 FROM Votes LIMIT 1"
    ).fetchone()
    if len(active) < MIN_CAST or started:
        return None
    return _assign(conn, round_number, active, f"tribes:{seed}", "draw", {})


def _assign(conn, round_number: int, agent_ids: list[str], seed_key: str, kind: str, extra: dict[str, Any]) -> dict[str, list[str]]:
    """Shuffle the players into two even tribes (Ember takes the odd one)."""
    order = sorted(agent_ids)
    random.Random(seed_key).shuffle(order)
    half = (len(order) + 1) // 2
    split = {EMBER: sorted(order[:half]), TIDE: sorted(order[half:])}
    for tribe, ids in split.items():
        conn.executemany("UPDATE Agents SET team_id = ? WHERE agent_id = ?", [(tribe, agent_id) for agent_id in ids])
    _event(conn, round_number, kind, {**extra, "tribes": split})
    return split


def ensure_round(conn, round_number: int, seed: int) -> dict[str, list[str]] | None:
    """Called at every step: draw the tribes when the season starts, and record
    each player's tribe for this round the first time it is seen. Returns the
    tribes when this call drew them."""
    if not _has(conn, "TribeRounds"):
        return None
    drawn = draw(conn, round_number, seed)
    if conn.execute("SELECT 1 FROM TribeRounds WHERE round = ? LIMIT 1", (round_number,)).fetchone():
        return drawn
    if not events(conn, "draw"):
        return None  # a season without tribes keeps no tribe record
    conn.executemany(
        "INSERT INTO TribeRounds (round, agent_id, tribe) VALUES (?, ?, ?)",
        [(round_number, row["agent_id"], row["team_id"] if row["team_id"] in TRIBES else MERGED) for row in _active(conn)],
    )
    return drawn


def tribe_in_round(conn, agent_id: str, round_number: int) -> str | None:
    """The player's tribe in that round: Ember, Tide, 'merged', or None when
    the season kept no record (no tribes)."""
    if not _has(conn, "TribeRounds"):
        return None
    row = conn.execute(
        "SELECT tribe FROM TribeRounds WHERE round = ? AND agent_id = ?", (round_number, agent_id)
    ).fetchone()
    return row["tribe"] if row else None


def round_is_tribal(conn, round_number: int) -> bool:
    """Was (or is) this a tribe-against-tribe round?"""
    if not _has(conn, "TribeRounds"):
        return False
    rows = conn.execute("SELECT tribe FROM TribeRounds WHERE round = ?", (round_number,)).fetchall()
    if not rows:
        # not recorded yet (the round is just starting): the tribes as they stand
        latest = conn.execute("SELECT MAX(round) AS r FROM TribeRounds").fetchone()["r"]
        return latest is not None and round_number > latest and phase(conn) == "tribes"
    return any(row["tribe"] != MERGED for row in rows)


def losing_tribe(conn, round_number: int) -> str | None:
    """The tribe at council this round, once the challenge is decided."""
    if not round_is_tribal(conn, round_number):
        return None
    row = conn.execute("SELECT winning_tribe_id FROM ChallengeResults WHERE round = ?", (round_number,)).fetchone()
    return other_tribe(row["winning_tribe_id"]) if row and row["winning_tribe_id"] in TRIBES else None


def council_ids(conn, round_number: int) -> list[str]:
    """Active players at tonight's council: the losing tribe before the merge
    (everyone until the challenge is decided), every active player after."""
    active = [row["agent_id"] for row in _active(conn)]
    loser = losing_tribe(conn, round_number)
    if loser is None:
        return active
    return [agent_id for agent_id in active if tribe_in_round(conn, agent_id, round_number) == loser]


def council_cast(conn, round_number: int) -> list[str]:
    """Everyone who was at this round's tribe council, the player voted out
    included: the losing tribe's members as recorded for the round."""
    loser = losing_tribe(conn, round_number)
    if loser is None:
        return []
    return [
        row["agent_id"]
        for row in conn.execute(
            "SELECT agent_id FROM TribeRounds WHERE round = ? AND tribe = ? ORDER BY agent_id", (round_number, loser)
        )
    ]


def attended(conn, agent_id: str, round_number: int) -> bool:
    """Could this player see that round's council? Always, except a tribal
    round in which its tribe won immunity (or it was not in the game)."""
    if not round_is_tribal(conn, round_number):
        return True
    tribe = tribe_in_round(conn, agent_id, round_number)
    if tribe is None:
        return False
    loser = losing_tribe(conn, round_number)
    return loser is None or tribe == loser


def merge_round(conn) -> int | None:
    """The round after which the tribes merged."""
    merged = events(conn, "merge")
    return merged[0]["round"] if merged else None


def merge_due(conn) -> bool:
    if phase(conn) != "tribes":
        return False
    cast = conn.execute("SELECT COUNT(*) AS n FROM Agents").fetchone()["n"]
    return len(_active(conn)) <= merge_at(cast)


def merge(conn, round_number: int) -> list[str]:
    """One tribe from now on. Returns the merged players."""
    active = [row["agent_id"] for row in _active(conn)]
    conn.execute("UPDATE Agents SET team_id = ? WHERE status = 'active'", (MERGED,))
    _event(conn, round_number, "merge", {"players": active})
    return active


def swap_reason(conn, round_number: int, seed: int) -> str | None:
    """Why the tribes swap after this round's council: 'lopsided' (one tribe
    leads by FORCED_SWAP_LEAD or more), 'chance' (a seeded 1 in 3, at most
    MAX_CHANCE_SWAPS a season), or None."""
    if phase(conn) != "tribes":
        return None
    sizes = [len(members(conn, tribe)) for tribe in TRIBES]
    if abs(sizes[0] - sizes[1]) >= FORCED_SWAP_LEAD:
        return "lopsided"
    chance_swaps = sum(1 for swap in events(conn, "swap") if swap.get("reason") == "chance")
    if chance_swaps < MAX_CHANCE_SWAPS and random.Random(f"swap:{seed}:{round_number}").random() < SWAP_CHANCE:
        return "chance"
    return None


def swap(conn, round_number: int, seed: int, reason: str) -> dict[str, list[str]]:
    """Everyone draws a new tribe; the tribes come out even."""
    active = [row["agent_id"] for row in _active(conn)]
    return _assign(conn, round_number, active, f"swap-draw:{seed}:{round_number}", "swap", {"reason": reason})


def is_juror(conn, agent: Any) -> bool:
    """Is this eliminated player on the jury? Everyone eliminated in a season
    without tribes; only those voted out after the merge otherwise."""
    if agent["status"] == "active" or agent["elimination_round"] is None:
        return False
    ids = jury_ids(conn)
    return ids is None or agent["agent_id"] in ids


def jury_size(conn) -> int:
    """How many jurors the finale will have: everyone but the final three
    without tribes; the players voted out after the merge (merge_at - 3) with them."""
    cast = conn.execute("SELECT COUNT(*) AS n FROM Agents").fetchone()["n"]
    if not events(conn, "draw"):
        return max(0, cast - 3)
    return max(0, merge_at(cast) - 3)


def jury_ids(conn) -> list[str] | None:
    """Who sits on the jury: the players voted out after the merge, in the
    order they left. None when the season had no tribes (every eliminated
    player is a juror, as before)."""
    if not events(conn, "draw"):
        return None
    merged_after = merge_round(conn)
    if merged_after is None:
        return []
    return [
        row["agent_id"]
        for row in conn.execute(
            "SELECT agent_id FROM Agents WHERE elimination_round > ? ORDER BY elimination_round, agent_id", (merged_after,)
        )
    ]
