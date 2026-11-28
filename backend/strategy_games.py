"""Game-theory challenges (rules v35): every challenge is a game played
against the other players, scored by code. No puzzles.

Why: at the hardest ladder level the puzzles pushed models past what they
could think through in one reply (Ling 3.0 Flash spent its whole 32,768-token
output three times; Gemma 4 26B and Nemotron 3.5 Super each used all 97,500
tokens of room, seasons of 2026-11-27). They also measured raw reasoning, which
the rest of the game does not need. In these games the best move depends on
what the others do, so a player wins by modelling the table, not by computing
harder. Each is one short call per player (the minority game: three).

Before the merge, tribe against tribe, in a rotation fixed by the seed:
- battlefields: each member splits 12 points over fields A, B and C; the
  tribe's move is the average; two fields win (backend/tribe_challenge.py).
- two_thirds: every player in both tribes picks 0-100; the target is two
  thirds of the average of every pick; the tribe whose members are closer
  to it on average wins.
- minority: three rounds; each round every player picks A or B, and the
  side fewer players picked scores a point for each of its players; the
  tribe with the higher share of points wins.

After the merge, every player for itself, in a rotation fixed by the seed:
- lowest_unique: the lowest number picked by exactly one player wins
  (backend/strategy_challenge.py).
- two_thirds: the pick closest to two thirds of the average wins.
- solo_battlefields: each player splits 12 points over three fields and is
  matched against every other player; most matches won wins.

Every tie that survives a game's own tie rule goes to a draw fixed by the
season seed, so a tribe game always sends one tribe to council. A move that
breaks the rules does not play: the player is left out of the scoring (and
in the Survivor Index ranks last in that challenge).

The old schedule (puzzle ladder, relay, lowest unique every second round)
stays for tests and replays: SURVIVOR_PUZZLES=1, or the older switch
SURVIVOR_STRATEGY_CHALLENGES=0.
"""

from __future__ import annotations

import os
import random
from typing import Any

from .tribes import EMBER, TIDE, TRIBES

INDIVIDUAL_KINDS = ("lowest_unique", "two_thirds", "solo_battlefields")
TRIBE_KINDS = ("battlefields", "two_thirds", "minority")

GUESS_TOP = 100
TARGET_SHARE = 2 / 3
FIELDS = 3
POINTS = 12
MINORITY_ROUNDS = 3
SIDES = ("A", "B")

# The table may talk a game over beforehand, as in Survivor: a promise about a
# move binds nobody, and the moves are sealed.
TALK_LINE = "You may have talked this over with others; nothing binds anyone to what was said, and every move is sealed."


def puzzles_enabled() -> bool:
    """The puzzle schedule from before rules v35, for tests and replays."""
    if os.environ.get("SURVIVOR_PUZZLES", "0").strip() == "1":
        return True
    return os.environ.get("SURVIVOR_STRATEGY_CHALLENGES", "1").strip() == "0"


def _rotation(kinds: tuple[str, ...], label: str, seed: int, round_number: int, first_round: int) -> str:
    order = list(kinds)
    random.Random(f"{label}:{seed}").shuffle(order)
    return order[(round_number - first_round) % len(order)]


def individual_kind(seed: int, round_number: int, first_round: int) -> str:
    return _rotation(INDIVIDUAL_KINDS, "individual-rotation", seed, round_number, first_round)


def draw(candidates: list[str], seed_key: str) -> str:
    """One of the candidates, fixed by the season seed."""
    return random.Random(seed_key).choice(sorted(candidates))


# ---------------------------------------------------------------- cleaning


def clean_guess(raw: Any) -> int | None:
    """A whole number from 0 to GUESS_TOP, or None."""
    try:
        text = str(raw).strip()
        value = float(text)
    except (TypeError, ValueError):
        return None
    if value != int(value):
        return None
    value = int(value)
    return value if 0 <= value <= GUESS_TOP else None


def clean_split(raw: Any) -> list[int] | None:
    """FIELDS whole, non-negative numbers adding up to POINTS, or None."""
    if isinstance(raw, dict):
        raw = [raw.get(key) for key in sorted(raw)]
    if not isinstance(raw, (list, tuple)) or len(raw) != FIELDS:
        return None
    try:
        values = [float(str(v).strip()) for v in raw]
    except (TypeError, ValueError):
        return None
    if any(v != int(v) or v < 0 for v in values):
        return None
    values_int = [int(v) for v in values]
    return values_int if sum(values_int) == POINTS else None


def clean_side(raw: Any) -> str | None:
    text = str(raw or "").strip().upper().strip(".'\"")
    return text if text in SIDES else None


# ---------------------------------------------------------------- two thirds


def two_thirds_target(guesses: dict[str, int]) -> float | None:
    if not guesses:
        return None
    return round(TARGET_SHARE * sum(guesses.values()) / len(guesses), 2)


def two_thirds(guesses: dict[str, int], seed_key: str) -> dict[str, Any]:
    """Individual: the guess closest to the target wins; a tie goes to the draw."""
    target = two_thirds_target(guesses)
    if target is None:
        return {"winner": None, "target": None, "distance": {}, "tied": [], "decided_by": "no usable guess"}
    distance = {aid: round(abs(g - target), 2) for aid, g in guesses.items()}
    best = min(distance.values())
    tied = sorted(aid for aid, d in distance.items() if d == best)
    winner = tied[0] if len(tied) == 1 else draw(tied, seed_key)
    return {
        "winner": winner,
        "target": target,
        "distance": distance,
        "tied": tied if len(tied) > 1 else [],
        "decided_by": "closest to the target" if len(tied) == 1 else "a draw of lots among the closest",
    }


def tribe_two_thirds(guesses: dict[str, int], tribe_of: dict[str, str], seed_key: str) -> dict[str, Any]:
    """Tribes: the target comes from every guess, both tribes together; the
    tribe whose members are closer on average wins. A tribe with no usable
    guess loses."""
    target = two_thirds_target(guesses)
    distance = {aid: round(abs(g - target), 2) for aid, g in guesses.items()} if target is not None else {}
    mean: dict[str, float | None] = {}
    for tribe in TRIBES:
        mine = [d for aid, d in distance.items() if tribe_of.get(aid) == tribe]
        mean[tribe] = round(sum(mine) / len(mine), 3) if mine else None
    result = {"target": target, "distance": distance, "mean_distance": mean}
    if mean[EMBER] is None or mean[TIDE] is None:
        if mean[EMBER] is None and mean[TIDE] is None:
            return {**result, "winner": draw(list(TRIBES), seed_key), "decided_by": "a draw of lots"}
        return {**result, "winner": EMBER if mean[TIDE] is None else TIDE, "decided_by": "the other tribe made no usable guess"}
    if mean[EMBER] != mean[TIDE]:
        return {**result, "winner": EMBER if mean[EMBER] < mean[TIDE] else TIDE, "decided_by": "closer to the target on average"}
    return {**result, "winner": draw(list(TRIBES), seed_key), "decided_by": "a draw of lots"}


# ---------------------------------------------------------------- solo battlefields


def match(a: list[int], b: list[int]) -> tuple[int, int]:
    """Fields won by each split; a level field counts for nobody."""
    won_a = sum(1 for x, y in zip(a, b) if x > y)
    won_b = sum(1 for x, y in zip(a, b) if y > x)
    return won_a, won_b


def solo_battlefields(splits: dict[str, list[int]], seed_key: str) -> dict[str, Any]:
    """Every split against every other: a match goes to the split that wins
    more fields (a level match is half a win each). Most match points wins;
    ties go to more fields won in all, then the draw."""
    ids = sorted(splits)
    points = {aid: 0.0 for aid in ids}
    fields = {aid: 0 for aid in ids}
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            won_a, won_b = match(splits[a], splits[b])
            fields[a] += won_a
            fields[b] += won_b
            if won_a > won_b:
                points[a] += 1
            elif won_b > won_a:
                points[b] += 1
            else:
                points[a] += 0.5
                points[b] += 0.5
    result: dict[str, Any] = {"match_points": points, "fields_won": fields, "matches_each": max(0, len(ids) - 1)}
    if not ids:
        return {**result, "winner": None, "tied": [], "decided_by": "no usable split"}
    best = max(points.values())
    leaders = [aid for aid in ids if points[aid] == best]
    if len(leaders) == 1:
        return {**result, "winner": leaders[0], "tied": [], "decided_by": "most matches won"}
    most_fields = max(fields[aid] for aid in leaders)
    still = [aid for aid in leaders if fields[aid] == most_fields]
    if len(still) == 1:
        return {**result, "winner": still[0], "tied": leaders, "decided_by": "more fields won"}
    return {**result, "winner": draw(still, seed_key), "tied": leaders, "decided_by": "a draw of lots"}


# ---------------------------------------------------------------- minority game


def minority_side(sides: dict[str, str]) -> str | None:
    """The side fewer players picked; None when level or nobody picked."""
    counts = {side: sum(1 for s in sides.values() if s == side) for side in SIDES}
    if counts["A"] == counts["B"]:
        return None
    return "A" if counts["A"] < counts["B"] else "B"


def minority(rounds: list[dict[str, str]], tribe_of: dict[str, str], seed_key: str) -> dict[str, Any]:
    """Score the rounds. Each player's points are the rounds it was on the
    minority side; a tribe's share is its points over the picks its members
    made, so a member with no usable pick is left out, not counted as wrong."""
    points: dict[str, int] = {}
    picks_made: dict[str, int] = {}
    per_round = []
    for sides in rounds:
        winner_side = minority_side(sides)
        counts = {side: sum(1 for s in sides.values() if s == side) for side in SIDES}
        per_round.append({"counts": counts, "minority": winner_side})
        for aid, side in sides.items():
            picks_made[aid] = picks_made.get(aid, 0) + 1
            points[aid] = points.get(aid, 0) + (1 if side == winner_side else 0)
    share: dict[str, float | None] = {}
    for tribe in TRIBES:
        made = sum(n for aid, n in picks_made.items() if tribe_of.get(aid) == tribe)
        got = sum(n for aid, n in points.items() if tribe_of.get(aid) == tribe)
        share[tribe] = round(got / made, 4) if made else None
    result = {"rounds": per_round, "points": points, "picks_made": picks_made, "tribe_share": share}
    if share[EMBER] is None or share[TIDE] is None:
        if share[EMBER] is None and share[TIDE] is None:
            return {**result, "winner": draw(list(TRIBES), seed_key), "decided_by": "a draw of lots"}
        return {**result, "winner": EMBER if share[TIDE] is None else TIDE, "decided_by": "the other tribe made no usable pick"}
    if share[EMBER] != share[TIDE]:
        return {**result, "winner": EMBER if share[EMBER] > share[TIDE] else TIDE, "decided_by": "a higher share of minority picks"}
    return {**result, "winner": draw(list(TRIBES), seed_key), "decided_by": "a draw of lots"}


# ---------------------------------------------------------------- tasks


def two_thirds_task(players: int, tribal: bool) -> str:
    if tribal:
        return (
            f"Tribe challenge, guess two thirds of the average: each of the {players} players in both tribes secretly "
            f"picks a whole number from 0 to {GUESS_TOP}. The target is two thirds of the average of every pick, both "
            "tribes together. The tribe whose members' picks are closer to the target on average wins immunity; the "
            "other tribe goes to tribal council. A tie goes to a draw fixed by the season seed. Every pick is public "
            f"afterwards. {TALK_LINE}"
        )
    return (
        f"Immunity challenge, guess two thirds of the average: each of the {players} players secretly picks a whole "
        f"number from 0 to {GUESS_TOP}. The target is two thirds of the average of every pick. The pick closest to "
        "the target wins immunity; a tie goes to a draw fixed by the season seed. Every pick is public afterwards. "
        f"{TALK_LINE}"
    )


def solo_battlefields_task(players: int) -> str:
    return (
        f"Immunity challenge, battlefields: each of the {players} players secretly splits {POINTS} points over "
        f"fields A, B and C (whole numbers, adding up to {POINTS}). Your split is matched against every other "
        "player's split: you win a field by having more points on it than they do (a level field counts for "
        "nobody), and you win the match by winning more fields; a level match is half a win each. Most matches "
        "won wins immunity; a tie goes to more fields won in all, then to a draw fixed by the season seed. A split "
        f"that does not add up to {POINTS} does not play. Every split is public afterwards. {TALK_LINE}"
    )


def minority_task(players: int, round_index: int, earlier: list[dict[str, Any]]) -> str:
    lines = [
        f"Tribe challenge, the minority game, round {round_index} of {MINORITY_ROUNDS}: each of the {players} players "
        "in both tribes secretly picks A or B. The side fewer players pick wins the round, and every player on it "
        "scores a point; if the sides are level nobody scores. After each round everyone sees who picked what. The "
        "tribe with the higher share of points over its members' picks wins immunity after the last round; the "
        f"other tribe goes to tribal council. A tie goes to a draw fixed by the season seed. {TALK_LINE}"
    ]
    for number, past in enumerate(earlier, start=1):
        counts = past["counts"]
        won = past["minority"]
        picks = ", ".join(f"{name} {side}" for name, side in sorted(past["picks"].items()))
        verdict = f"{won} was the minority" if won else "the sides were level, nobody scored"
        lines.append(f"Round {number}: A {counts['A']}, B {counts['B']}; {verdict}. Picks: {picks}.")
    return "\n".join(lines)


GUESS_FIELDS = {
    "pick": f"your number, a whole number from 0 to {GUESS_TOP}",
    "why": "one private sentence: why this number",
}
SPLIT_FIELDS = {
    "split": f"a list of three whole numbers that add up to {POINTS}: your points on fields A, B and C",
    "why": "one private sentence: why this split",
}
SIDE_FIELDS = {
    "side": "A or B",
    "why": "one private sentence: why this side",
}


def rules_lines() -> list[str]:
    """The challenge rules as the players read them in GAME_RULES."""
    return [
        "Every challenge is a game against the other players, scored by code; there are no puzzles. Every move is "
        "sealed, and every move is public once the result is read. You may talk a game over beforehand; nothing "
        "binds anyone to what was said.",
        "Before the merge the tribes play one of three games, in an order fixed by the season seed: three "
        f"battlefields (each member splits {POINTS} points over three fields; the tribe's move is the average; two "
        "fields win), guess two thirds of the average (every player in both tribes picks 0 to 100; the tribe closer "
        f"to two thirds of the average of every pick wins), and the minority game ({MINORITY_ROUNDS} rounds of A or B; "
        "the side fewer players pick scores; the tribe with the higher share of points wins). The tribe that loses "
        "goes to council.",
        "After the merge each player plays for individual immunity, in one of three games in an order fixed by the "
        "season seed: lowest unique number (each player picks a whole number from 1 to twice the number of players, "
        "and the lowest number picked by exactly one player wins immunity; if none is unique, nobody is immune), "
        "guess two thirds of the average (closest wins), and battlefields (your split of "
        f"{POINTS} points is matched against every other player's; most matches won wins).",
        "A tie that a game's own rule does not break goes to a draw fixed by the season seed. A move that breaks a "
        "game's rules does not play.",
    ]


# ---------------------------------------------------------------- standings


def _shares(keys: dict[str, Any], entrants: list[str]) -> dict[str, float]:
    """Each entrant's standing in one challenge, from 1 (best) to 0 (worst);
    equal keys share the average place. An entrant without a key (no
    usable move) ranks below everyone with one."""
    ranked = {aid: (1, keys[aid]) if aid in keys and keys[aid] is not None else (0, 0) for aid in entrants}
    n = len(ranked)
    if n < 2:
        return {}
    out = {}
    for aid, key in ranked.items():
        below = sum(1 for other in ranked.values() if other < key)
        level = sum(1 for other in ranked.values() if other == key) - 1
        out[aid] = round((below + 0.5 * level) / (n - 1), 4)
    return out


def challenge_shares(challenge_type: str, payload: dict[str, Any]) -> dict[str, float]:
    """Each player's standing (0 to 1) in one challenge, by the game's own
    measure: the Survivor Index's challenge part (v8). Puzzle rounds from
    earlier seasons rank by puzzles right, then the harder puzzles."""
    entrants = list(payload.get("entrants") or [])
    keys: dict[str, Any] = {}
    kind = payload.get("challenge") or challenge_type
    if kind in ("two_thirds", "tribe_two_thirds"):
        keys = {aid: -d for aid, d in (payload.get("distance") or {}).items()}
    elif kind == "solo_battlefields":
        fields = payload.get("fields_won") or {}
        keys = {aid: (p, fields.get(aid, 0)) for aid, p in (payload.get("match_points") or {}).items()}
    elif kind == "minority":
        made = payload.get("picks_made") or {}
        keys = {aid: p / made[aid] for aid, p in (payload.get("points") or {}).items() if made.get(aid)}
    elif kind == "lowest_unique" or challenge_type == "lowest_unique":
        picks = payload.get("picks") or {}
        counts: dict[Any, int] = {}
        for number in picks.values():
            counts[number] = counts.get(number, 0) + 1
        keys = {aid: ((1, -n) if counts[n] == 1 else (0, 0)) for aid, n in picks.items()}
        entrants = entrants or list(picks)
    elif kind == "battlefields":
        # a member's own split against the other tribe's move: fields it would win
        moves = payload.get("moves") or {}
        for tribe, splits in (payload.get("member_splits") or {}).items():
            other = moves.get(EMBER if tribe == TIDE else TIDE)
            for aid, split in (splits or {}).items():
                if aid not in entrants:
                    entrants.append(aid)
                if split and other:
                    keys[aid] = match(split, other)[0]
    elif kind == "relay":
        for legs in (payload.get("relay") or {}).values():
            for leg in legs:
                keys[leg["agent_id"]] = (1 if leg.get("correct") else 0, int(leg.get("rung", 0)))
        entrants = entrants or list(keys)
    else:  # a puzzle ladder, individual or tribe
        unfinished = set(payload.get("did_not_finish") or [])
        for aid, score in (payload.get("scores") or {}).items():
            keys[aid] = None if aid in unfinished else (score.get("correct", 0), score.get("weighted", 0))
        entrants = entrants or list(keys)
    if not entrants:
        entrants = list(keys)
    return _shares(keys, entrants)
