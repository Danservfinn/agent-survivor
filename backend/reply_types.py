"""Strict, typed JSON schemas for every reply the game asks a model for.

Since rules v30 every call that asks for JSON sends a strict schema: each key
of the reply template is required, no other key is allowed, and each value
has a type. A loose schema (keys only) was not enforced alike by every
provider: Google let GPT-6 Luna leave out "invite" and lose a talk, Mistral
let Nemo promise a vote to a player not on its list (12 of 12 replays; 6 of 6
valid under a strict schema), Alibaba wrapped Qwen's reply in a list, and
Cohere and Claude endpoints rejected untyped values (2026-11-26/27).

`schema_for(keys, hints)` builds the schema from the reply template's keys and
what the call knows: the ids a step allows, the other voters, the remaining
players' names, the puzzle ids. Values the engine reads loosely (a confidence
written as "0.7") stay loose in type where models differ; ids, booleans,
lists and maps are exact.
"""

from __future__ import annotations

import re
from typing import Any, Callable

# Null only where it means something (no target, not a lie): Claude's schema
# check allows at most 16 union-typed values in one schema ("exponential
# compilation cost"); a vote with nullable prediction maps had 21 and a
# notebook with nullable feelings 50 (2026-11-27). MAX_UNIONS holds it.
MAX_UNIONS = 16
STR: dict[str, Any] = {"type": ["string", "null"]}
TEXT: dict[str, Any] = {"type": "string"}
BOOL: dict[str, Any] = {"type": "boolean"}
INT: dict[str, Any] = {"type": "integer"}
NUMBER_OR_TEXT: dict[str, Any] = {"type": "number"}
# a puzzle answer: a number, a word, a list, or a grid (list of lists of numbers)
ANSWER: dict[str, Any] = {
    "anyOf": [
        {"type": "integer"},
        {"type": "number"},
        {"type": "string"},
        {"type": "array", "items": {"type": "integer"}},
        {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
        {"type": "null"},
    ]
}


def obj(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def one_of(values: list[str]) -> dict[str, Any]:
    """One of these strings, or null. Written as anyOf: Claude's schema check
    rejects an enum beside a type list ("Enum value does not match declared
    type"), 2026-11-27; anyOf works on every provider tested."""
    return {"anyOf": [{"type": "string", "enum": list(values)}, {"type": "null"}]}


def one_of_ids(ids: list[str] | None) -> dict[str, Any]:
    """An allowed id, or null; any text when the call names no ids."""
    return one_of(ids) if ids else STR


def an_id(ids: list[str] | None) -> dict[str, Any]:
    """An allowed id, never null (a map entry must name someone)."""
    return {"type": "string", "enum": list(ids)} if ids else TEXT


def _id_list(ids: list[str] | None) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string", "enum": list(ids)} if ids else {"type": "string"}}


def _map(keys: list[str] | None, value: dict[str, Any]) -> dict[str, Any] | None:
    # a map keyed by players needs their ids or names; without them no strict type exists
    return obj({key: value for key in keys}) if keys else None


def _profile_schema() -> dict[str, Any]:
    from .player_profiles import LEVELS, PROFILE_FIELDS

    level = {"type": "string", "enum": list(LEVELS)}
    return obj({key: level if key in ("trust", "threat") else TEXT for key in PROFILE_FIELDS})


Hints = dict[str, Any]
FIELD_TYPES: dict[str, Callable[[Hints], dict[str, Any] | None]] = {
    # player actions (openrouter_client.V3_REPLY_FIELDS)
    "summary": lambda h: TEXT,
    "noticed": lambda h: TEXT,
    "dialogue": lambda h: TEXT,
    "target_id": lambda h: one_of_ids(h.get("target_ids")),
    "promised_vote_target": lambda h: one_of_ids(h.get("vote_ids")),
    "predicted_eliminated": lambda h: an_id(h.get("vote_ids")),
    "invite": lambda h: _id_list(h.get("ids")),
    "pact": lambda h: BOOL,
    "end_pact": lambda h: BOOL,
    "play_idol": lambda h: BOOL,
    "show_ballot": lambda h: BOOL,
    "show_idol": lambda h: BOOL,
    "use_extra_vote": lambda h: BOOL,
    "search": lambda h: BOOL,
    "truth": lambda h: {"type": "string", "enum": ["true", "half", "lie"]},
    "lie_purpose": lambda h: STR,
    "lie_goal_vote": lambda h: STR,
    "receipt_id": lambda h: STR,
    "confidence": lambda h: NUMBER_OR_TEXT,
    "prediction_confidence": lambda h: NUMBER_OR_TEXT,
    "predicted_votes": lambda h: _map(h.get("voters"), an_id(h.get("vote_ids"))),
    "expected_of_me": lambda h: _map(h.get("voters"), an_id(h.get("vote_ids"))),
    # private writing (turn_controller *_FIELDS and the notebook)
    "players": lambda h: _map(h.get("names"), TEXT),
    # rules v40: a full profile of each remaining player (backend/player_profiles.py)
    "profiles": lambda h: _map(h.get("names"), _profile_schema()),
    "feelings": lambda h: _map(
        h.get("names"),
        obj({"feeling": TEXT, "strength": {"type": "string", "enum": ["mild", "strong"]}, "because": TEXT}),
    ),
    "pick": lambda h: INT,
    # rules v40 party games (backend/party_games.py)
    "words": lambda h: {"type": "array", "items": TEXT},
    "clue": lambda h: TEXT,
    "guesses": lambda h: _map(h.get("clues"), TEXT),
    "choices": lambda h: _map(h.get("names"), {"type": "string", "enum": ["share", "steal"]}),
    "mole": lambda h: an_id(h.get("names")),
    # rules v42: the messages before share or steal
    "message_to": lambda h: _id_list(h.get("names")),
    "message": lambda h: TEXT,
    # read the room (rules v40): each other player's predicted pick
    "read_picks": lambda h: _map(h.get("names"), INT),
    "take": lambda h: INT,
    # the minority game (rules v35): A or B, nothing else
    "side": lambda h: {"type": "string", "enum": ["A", "B"]},
    "split": lambda h: {"type": "array", "items": {"type": "integer"}},
    # a prediction made with a sealed move (rules v37): scored on the player's
    # record, never part of the move
    "expect": lambda h: NUMBER_OR_TEXT,
    "expect_split": lambda h: {"type": "array", "items": {"type": "number"}},
    "bids": lambda h: obj({"extra_vote": INT, "idol": INT, "vote_peek": INT}),  # before rules v34
    "bid_extra_vote": lambda h: INT,
    "bid_idol": lambda h: INT,
    "bid_vote_peek": lambda h: INT,
    # puzzles
    "answers": lambda h: _map(h.get("puzzles"), ANSWER),
    "thrown": lambda h: _id_list(h.get("puzzles")),
    # host questions
    "questions": lambda h: {"type": "array", "items": obj({"to": TEXT, "question": TEXT})},
}


def schema_for(keys: list[str], hints: Hints | None = None) -> dict[str, Any] | None:
    """A strict schema for a reply with these keys, or None when a key needs
    hints the call did not give (then the caller keeps JSON mode)."""
    hints = hints or {}
    properties: dict[str, Any] = {}
    for key in keys:
        build = FIELD_TYPES.get(key)
        schema = build(hints) if build else TEXT  # any other key holds text
        if schema is None:
            return None
        properties[key] = schema
    schema = obj(properties)
    return schema if unions(schema) <= MAX_UNIONS else None


def unions(schema: Any) -> int:
    """How many values in a schema may take more than one type."""
    if isinstance(schema, dict):
        own = 1 if ("anyOf" in schema or isinstance(schema.get("type"), list)) else 0
        return own + sum(unions(value) for value in schema.values())
    if isinstance(schema, list):
        return sum(unions(value) for value in schema)
    return 0


def object_fields(descriptions: dict[str, str]) -> list[str]:
    """Fields whose description asks for an object or a list: each needs an
    entry in FIELD_TYPES (a test holds every field set to this)."""
    return [
        name
        for name, text in descriptions.items()
        if text.lstrip().lower().startswith(("object", "a list", "a json list", "list of", "if you talk: a json list"))
        or "-> " in text
    ]


def registry_fingerprint() -> str:
    """A hash of this module's source: the rules fingerprint follows every type."""
    import hashlib
    from pathlib import Path

    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]


def loose(keys: list[str]) -> dict[str, Any]:
    """Keys only: what a reply must hold when no typed schema can be built."""
    return {"type": "object", "properties": {key: {} for key in keys}, "required": list(keys)}


_TYPE_CHECK: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    # the engine reads "null", "none" and "" as no value (Nova Micro wrote "null")
    "null": lambda v: v is None or (isinstance(v, str) and v.strip().lower() in {"null", "none", ""}),
    "boolean": lambda v: isinstance(v, bool) or (isinstance(v, str) and v.strip().lower() in {"true", "false"}),
    # a number written as text is read fine by the engine; only non-numbers fail
    "integer": lambda v: (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, str) and v.strip().lstrip("-").isdigit()),
    "number": lambda v: (isinstance(v, (int, float)) and not isinstance(v, bool)) or _numeric_text(v),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


def _numeric_text(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        float(value.strip())
        return True
    except ValueError:
        return False


def numbers_from_text(value: Any) -> list[float] | None:
    """A list of numbers written as text ("1-2-9", "1, 2, 9", "[1 2 9]"), or
    None. GLM-5.3 Flash wrote a battlefield split as "1-2-9" twice on a
    provider that claims to enforce the schema, and lost the move (season of
    2026-11-28); the meaning was plain, so the engine reads it (rules v37)."""
    if not isinstance(value, str):
        return None
    parts = [part for part in re.split(r"[\s,;/|\-]+", value.strip().strip("[](){}")) if part]
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        return None
    return numbers if len(numbers) >= 2 else None


def _shown(value: Any) -> str:
    text = repr(value) if not isinstance(value, str) else f'"{value}"'
    return text if len(text) <= 40 else text[:37] + "..."


# Extras: asked for, scored or shown when given, but never worth a move. A reply
# missing one, or holding one the engine cannot read, is not asked again; the
# engine drops it and the model loses only what it feeds (a prediction score,
# a feeling, a notebook line). Nova Micro, with no JSON mode, made every move
# of the entry check correctly but filled prediction maps with sentences and
# skipped players in its feelings (rules v33, 2026-11-27).
OPTIONAL_KEYS = frozenset({
    "predicted_votes", "expected_of_me", "predicted_eliminated", "prediction_confidence",
    "feelings", "mood", "players", "profiles",
    "show_idol", "show_ballot", "use_extra_vote", "play_idol", "receipt_id",
    "truth", "lie_purpose", "lie_goal_vote", "confidence",
    "pact", "end_pact", "promised_vote_target",
    "thrown", "explanation", "why", "summary", "noticed",
    # a bid left out is no bid, a legal move
    "bid_extra_vote", "bid_idol", "bid_vote_peek",
    "image", "lessons", "confessional", "strategy",
    # a prediction with a sealed move (rules v37): unreadable, it only scores last
    "expect", "expect_split",
})


def move_problems(value: Any, schema: dict[str, Any]) -> list[str]:
    """Problems with the parts of a reply that make the move; extras are skipped."""
    if not isinstance(value, dict) or "properties" not in schema:
        return problems(value, schema)
    core = {key: sub for key, sub in schema["properties"].items() if key not in OPTIONAL_KEYS}
    return problems(value, {**schema, "properties": core, "required": [k for k in schema.get("required", []) if k in core]})


def problems(value: Any, schema: dict[str, Any], path: str = "") -> list[str]:
    """What is wrong with a reply against its schema, in words a model can
    act on ("missing key \\"invite\\"", "\\"target_id\\" must be one of ...").
    The universal check (rules v32): it applies to every model, whether or
    not its provider enforced the schema. Extra keys are ignored."""
    if not schema:
        return []
    where = f'"{path}"' if path else "the reply"
    if "anyOf" in schema:
        if any(not problems(value, option, path) for option in schema["anyOf"]):
            return []
        allowed = [v for option in schema["anyOf"] for v in option.get("enum", [])]
        nullable = any(option.get("type") == "null" for option in schema["anyOf"])
        if allowed:
            return [f"{where} must be one of {', '.join(allowed)}{' or null' if nullable else ''} (got {_shown(value)})"]
        return [f"{where} has the wrong kind of value (got {_shown(value)})"]
    kinds = schema.get("type")
    if kinds == "array" and (schema.get("items") or {}).get("type") in ("integer", "number") and numbers_from_text(value):
        return []  # a list of numbers written as text; the engine's cleaners read it
    if kinds is not None:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if not any(_TYPE_CHECK[k](value) for k in kinds if k in _TYPE_CHECK):
            wanted = " or ".join({"null": "null", "string": "text", "boolean": "true or false", "integer": "a whole number",
                                  "number": "a number", "object": "an object", "array": "a list"}[k] for k in kinds)
            return [f"{where} must be {wanted} (got {_shown(value)})"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{where} must be one of {', '.join(str(v) for v in schema['enum'])} (got {_shown(value)})"]
    found: list[str] = []
    if isinstance(value, dict) and "properties" in schema:
        for key in schema.get("required", []):
            if key not in value:
                found.append(f'missing key "{key}"' if not path else f'"{path}" is missing "{key}"')
        for key, sub in schema["properties"].items():
            if key in value:
                found += problems(value[key], sub, f"{path}.{key}" if path else key)
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            found += problems(item, schema["items"], f"{path}[{i}]")
    return found
