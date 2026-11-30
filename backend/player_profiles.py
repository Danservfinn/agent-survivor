"""Each player's profile of every other player (rules v40, 2026-11-29).

Danny: "The player profiles that each player has on each other should be much
more rich." Until v39 the notebook held one line per player (trust, threat,
last vote, debts, under 20 words). Now, after each council, every player
writes a full profile of each remaining player: their strengths and
weaknesses, trust and threat with the reasons, allies and rivals, goal and
likely next move, its own record of what they did, lies caught, debts, how to
work them, and the endgame (would they vote for me as a juror, could they beat
me in a final). The player keeps its own record of facts; the engine does not
fill one in (Danny's choice: the model tracks everything). Since rules v47 the
model writes each round's record (new_record) and the game appends it to the
profile's record_log, so the record accumulates.

A profile replaces the author's previous one about that player. A player that
leaves one out keeps its last; the profile says which round it was written.

Who sees what (all of it the author's own writing, never anyone else's):
- full profiles of everyone still in the game, and of the jurors, when it
  writes its notebook, plans, votes, chooses (immunity, fire), or speaks to
  or votes as the jury;
- in a talk, the full profile of whoever it is talking to, and a one-line
  read of everyone else;
- in every other call, a one-line read of everyone.
Profiles sit outside the context budget (llm_context.MAX_CONTEXT_CHARS), so a
richer profile never pushes the season's events out of a player's view.
"""

from __future__ import annotations

import json
from typing import Any

LEVELS = ("high", "medium", "low")

# key -> (what the model is asked for, characters kept)
PROFILE_FIELDS: dict[str, tuple[str, int]] = {
    "read": ("one sentence, under 25 words: who they are in this game and how they play it", 180),
    "strengths": ("under 30 words, with evidence: what they are good at (puzzles and challenges, persuasion, building alliances, lying, reading people, jury appeal)", 220),
    "weaknesses": ("under 30 words, with evidence: where they are weak or exposed", 220),
    "trust": ("high, medium or low", 6),
    "trust_why": ("under 20 words: why you trust them that much", 150),
    "threat": ("high, medium or low", 6),
    "threat_why": ("under 20 words: why they are or are not dangerous, to you and to winning", 150),
    "allies": ("under 20 words: who they are close to and who they are against", 150),
    "goal": ("under 20 words: what they want and how they are trying to win", 150),
    "next_move": ("under 20 words: who they will likely target or protect next, and why", 150),
    # rules v47: written for this round only; the game appends it to record_log, so the record
    # accumulates instead of being rewritten in 50 words each round (see store)
    "new_record": ("under 40 words: what they did this round that matters to you (votes as far as you know, challenge results, promises they made you, your talks, anything you saw or were told). Earlier rounds stay in record_log; do not repeat them", 280),
    "lies": ("under 20 words: lies or half-truths you caught them in, or none", 150),
    "debts": ("under 15 words: what you owe them and what they owe you", 110),
    "leverage": ("under 20 words: how to work them (what they want, what persuades them, what to avoid)", 150),
    "endgame": ("under 20 words: as a juror would they vote for you; in a final could they beat you", 150),
}
PROFILE_MAX_CHARS = sum(limit for _, limit in PROFILE_FIELDS.values())
# rules v47: each round's record entry about a player, kept for good
RECORD_NOTE_MAX = 280
BRIEF_MAX_CHARS = 260

FIELD_DESCRIPTION = (
    "object: each remaining player's name -> your full profile of them, an object with these keys: "
    + "; ".join(f'"{key}": {text}' for key, (text, _) in PROFILE_FIELDS.items())
    + ". Each profile replaces your previous one about that player (your_player_profiles), so carry forward "
    "what still matters and add what this round showed, except the record: the game keeps every round's "
    "new_record in record_log for you. Keep each part short and concrete."
)

# steps where a player sees every full profile it holds
FULL_STEPS = {"read_the_room", "share_or_steal", "share_talk", "pair_up", "herd", "contact", "mole_naming", "memory_update", "round_plan", "game_plan", "immunity_choice", "fire_choice", "deadlock", "jury_questions", "jury_runoff", "tribal_council", "tribal_vote_call", "auction"}
FULL_PREFIXES = ("vote_booth_", "revote_", "jury_vote_", "finale_")
TALK_PREFIXES = ("camp_talk_", "group_pre_challenge_", "group_post_challenge_")


def _text(value: Any, limit: int) -> str:
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    return " ".join(str(value or "").split())[:limit]


def clean(raw: Any) -> dict[str, str] | None:
    """A profile as stored: known keys only, plain text, each part cut to its
    length, levels read as high/medium/low. None when nothing usable is left."""
    if isinstance(raw, str):
        raw = {"read": raw}
    if not isinstance(raw, dict):
        return None
    out: dict[str, str] = {}
    for key, (_, limit) in PROFILE_FIELDS.items():
        text = _text(raw.get(key), limit)
        if key in ("trust", "threat"):
            word = text.lower().strip(" .")
            text = word if word in LEVELS else ""
        if text and text.lower() not in ("null", "none", "n/a"):
            out[key] = text
    return out or None


def _log_of(round_written: int, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """A stored profile's record log. A profile from before rules v47 has one record
    rewritten each round: it becomes the log's first entry."""
    log = profile.get("record_log")
    if isinstance(log, list):
        return [entry for entry in log if isinstance(entry, dict) and entry.get("note")]
    old = profile.get("record")
    return [{"round": round_written, "note": str(old)[:RECORD_NOTE_MAX]}] if old else []


def store(conn, round_number: int, author_id: str, profiles: Any, resolve) -> int:
    """Save the author's new profiles, keyed by the names it used (resolve: name -> id).
    Rules v47: the round's new_record is appended to the profile's record_log, which
    carries over from the author's previous profile of that player."""
    if not isinstance(profiles, dict):
        return 0
    held = latest(conn, author_id)
    written = 0
    for name, raw in profiles.items():
        about = resolve(conn, name)
        if not about or about == author_id:
            continue
        profile = clean(raw)
        if profile is None:
            continue
        previous = held.get(about)
        log = _log_of(*previous) if previous else []
        note = profile.pop("new_record", None)
        if note:
            log = [entry for entry in log if entry.get("round") != round_number] + [{"round": round_number, "note": note[:RECORD_NOTE_MAX]}]
        if log:
            profile["record_log"] = log
        conn.execute(
            "INSERT INTO PlayerProfiles (round, author_id, about_id, profile) VALUES (?, ?, ?, ?)",
            (round_number, author_id, about, json.dumps(profile, ensure_ascii=False)),
        )
        written += 1
    return written


def latest(conn, author_id: str) -> dict[str, tuple[int, dict[str, str]]]:
    """The author's newest profile of each player: about_id -> (round written, profile)."""
    try:
        rows = conn.execute(
            "SELECT about_id, round, profile FROM PlayerProfiles WHERE author_id = ? ORDER BY round, id",
            (author_id,),
        ).fetchall()
    except Exception:  # noqa: BLE001 - a season from before rules v40 has no table
        return {}
    out: dict[str, tuple[int, dict[str, str]]] = {}
    for about, round_number, text in rows:
        try:
            out[about] = (int(round_number), json.loads(text))
        except ValueError:
            continue
    return out


def brief(profile: dict[str, str]) -> str:
    levels = ", ".join(f"{key} {profile[key]}" for key in ("trust", "threat") if profile.get(key))
    line = f"{levels}: {profile.get('read', '')}" if levels else profile.get("read", "")
    return line.strip(": ")[:BRIEF_MAX_CHARS]


def view(step: str) -> str:
    if step in FULL_STEPS or step.startswith(FULL_PREFIXES):
        return "full"
    if step.startswith(TALK_PREFIXES):
        return "talk"
    return "brief"


def for_context(conn, actor_id: str, step: str, talking_with: list[str] | None = None) -> dict[str, Any] | None:
    """What the player sees of its own profiles in this call (see the module docstring)."""
    held = latest(conn, actor_id)
    if not held:
        return None
    rows = conn.execute("SELECT agent_id, pseudonym, status FROM Agents").fetchall()
    names = {row[0]: row[1] for row in rows}
    in_game = {row[0] for row in rows if row[2] == "active"}
    try:
        from .tribes import jury_ids

        in_game |= set(jury_ids(conn) or [])
    except Exception:  # noqa: BLE001 - no jury yet, or a season without tribes
        pass
    mode = view(step)
    partners = set(talking_with or [])
    if mode == "brief" and partners:
        mode = "talk"  # any call made inside a talk, whatever its step is named
    out: dict[str, Any] = {}
    for about, (round_number, profile) in sorted(held.items(), key=lambda item: str(names.get(item[0]))):
        if about not in in_game or about == actor_id:
            continue
        name = str(names.get(about) or about)
        if mode == "full" or (mode == "talk" and about in partners):
            out[name] = {"written_round": round_number, **profile}
        else:
            out[name] = brief(profile)
    return out or None
