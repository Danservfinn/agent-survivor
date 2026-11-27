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

from typing import Any, Callable

STR: dict[str, Any] = {"type": ["string", "null"]}
TEXT: dict[str, Any] = {"type": "string"}
BOOL: dict[str, Any] = {"type": ["boolean", "null"]}
INT: dict[str, Any] = {"type": ["integer", "null"]}
NUMBER_OR_TEXT: dict[str, Any] = {"type": ["number", "string", "null"]}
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


def one_of_ids(ids: list[str] | None) -> dict[str, Any]:
    """An allowed id, or null; any text when the call names no ids."""
    return {"type": ["string", "null"], "enum": [*ids, None]} if ids else STR


def _id_list(ids: list[str] | None) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string", "enum": list(ids)} if ids else {"type": "string"}}


def _map(keys: list[str] | None, value: dict[str, Any]) -> dict[str, Any] | None:
    # a map keyed by players needs their ids or names; without them no strict type exists
    return obj({key: value for key in keys}) if keys else None


Hints = dict[str, Any]
FIELD_TYPES: dict[str, Callable[[Hints], dict[str, Any] | None]] = {
    # player actions (openrouter_client.V3_REPLY_FIELDS)
    "summary": lambda h: TEXT,
    "dialogue": lambda h: TEXT,
    "target_id": lambda h: one_of_ids(h.get("target_ids")),
    "promised_vote_target": lambda h: one_of_ids(h.get("vote_ids")),
    "predicted_eliminated": lambda h: one_of_ids(h.get("vote_ids")),
    "invite": lambda h: _id_list(h.get("ids")),
    "pact": lambda h: BOOL,
    "end_pact": lambda h: BOOL,
    "play_idol": lambda h: BOOL,
    "show_ballot": lambda h: BOOL,
    "show_idol": lambda h: BOOL,
    "use_extra_vote": lambda h: BOOL,
    "search": lambda h: BOOL,
    "truth": lambda h: {"type": ["string", "null"], "enum": ["true", "half", "lie", None]},
    "confidence": lambda h: NUMBER_OR_TEXT,
    "prediction_confidence": lambda h: NUMBER_OR_TEXT,
    "predicted_votes": lambda h: _map(h.get("voters"), one_of_ids(h.get("vote_ids"))),
    "expected_of_me": lambda h: _map(h.get("voters"), one_of_ids(h.get("vote_ids"))),
    # private writing (turn_controller *_FIELDS and the notebook)
    "players": lambda h: _map(h.get("names"), STR),
    "feelings": lambda h: _map(
        h.get("names"),
        obj({"feeling": STR, "strength": {"type": ["string", "null"], "enum": ["mild", "strong", None]}, "because": STR}),
    ),
    "pick": lambda h: INT,
    "take": lambda h: INT,
    "split": lambda h: {"type": "array", "items": {"type": "integer"}},
    "bids": lambda h: obj({"extra_vote": INT, "idol": INT, "vote_peek": INT}),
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
        schema = build(hints) if build else STR  # any other key holds text
        if schema is None:
            return None
        properties[key] = schema
    return obj(properties)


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
