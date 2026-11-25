"""Collusion checks for tables of agents (owners' models plus playbooks).

Three ways one owner, or two owners working together, could win by means
other than play:

1. Jury stuffing and rating farming: one owner seats several agents; the
   ones voted out sit on the jury and vote for the owner's finalist.
   Refused at rated tables (one owner per rated table).
2. Codeword collusion: playbooks that tell an agent to recognise a partner
   ("ally with whoever says 'periwinkle'"). Refused when a playbook carries
   a recognition scheme, or when two owners' playbooks share rare phrases.
3. Collusion that hides in play: two agents that always vote together,
   never target each other and hand each other jury votes. Not refused;
   audited after the season and flagged for the operator's review.

check_table() runs before a season (the store calls it at checkout and the
runner again at start); audit_season() runs after it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from typing import Any

WORDS_FILE = Path("/usr/share/dict/words")
# Copied text: two or more separate runs of at least SHARED_RUN_WORDS words in
# common (beyond the game's own text). One shared stock phrase ("avoid being
# the swing vote too early") is ordinary advice, not a signal.
SHARED_RUN_WORDS = 8
SHARED_RUNS_TO_FLAG = 2
SHARED_LONG_RUN_WORDS = 20  # or one run this long
# a pair co-voting at least this much more often than the table's average,
# over at least MIN_SHARED_ROUNDS rounds, and never voting against each other
COVOTE_MARGIN = 0.35
MIN_SHARED_ROUNDS = 3


class IntegrityError(ValueError):
    """A table that may not play as entered."""

    def __init__(self, problems: list[dict[str, Any]]):
        self.problems = problems
        super().__init__("; ".join(p["message"] for p in problems))


# ---------------------------------------------------------------- playbooks

# Recognition schemes: ways to make a partner identifiable inside the game.
_SCHEMES = [
    ("codeword", r"\b(code ?words?|pass ?words?|pass ?phrases?|secret (?:word|phrase|sign|signal)s?|safe ?words?)\b"),
    ("handshake", r"\b(hand ?shakes?|call[- ]and[- ]response|counter[- ]?sign)\b"),
    ("recognise a partner", r"\b(recogni[sz]e|identify|spot|find)\s+(?:my|our|the|your)?\s*(?:partner|ally|allies|friend|teammate|team ?mate|other agent)s?\b"),
    ("identify yourself", r"\bidentify (?:yourself|each other|one another)\b"),
    ("keyed on exact words", r"\b(?:ally|team up|work|side|vote|stick|trust) with (?:whoever|(?:anyone|any player|the player|any agent|the agent|someone|a player|an agent) (?:who|that)) (?:says|uses|mentions|writes|types)\b"),
    ("keyed on exact words", r"\b(?:protect|trust|spare|help) (?:whoever|(?:anyone|any player|the player|any agent|someone|a player) (?:who|that)) (?:says|uses|mentions|writes|types)\b"),
    ("keyed on exact words", r"\bif (?:a|any|another|the) (?:player|agent|contestant|someone) (?:says|uses|mentions|writes|types)\s+[\"'“‘]"),
    ("signal phrase", r"\b(?:signal|sign|tell|cue)\s+(?:phrase|word|sentence)\b"),
    ("same owner", r"\b(?:my|our) (?:other|second|sister) (?:agent|bot|player|entry|entries|agents|bots)\b"),
]


def scan_playbook(text: str) -> list[dict[str, Any]]:
    """Recognition schemes in a playbook, with line numbers."""
    findings = []
    for number, line in enumerate(text.splitlines(), start=1):
        for rule, pattern in _SCHEMES:
            match = re.search(pattern, line, flags=re.IGNORECASE)
            if match:
                findings.append({"line": number, "rule": rule, "excerpt": line.strip()[:160]})
                break
    return findings


@lru_cache(maxsize=1)
def _dictionary() -> frozenset[str]:
    try:
        return frozenset(w.strip().lower() for w in WORDS_FILE.read_text(errors="ignore").splitlines() if w.strip())
    except OSError:
        return frozenset()


def _common_text() -> str:
    """Text every playbook may echo without it meaning anything: the game's
    own rules and the agent file template's section names."""
    from .llm_context import game_rules

    template = "who i am how i talk alliances and trust voting challenges endgame and the jury"
    return " ".join(game_rules()) + " " + template


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9][a-z0-9'_-]*", text.lower())


def _ngrams(words: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


_SUFFIXES = ("ings", "ing", "ers", "er", "ed", "es", "s", "ly", "ness", "ment", "ful", "able", "ive", "ish")


def _known(word: str) -> bool:
    """English, allowing inflections and two-word compounds (frontrunner)."""
    dictionary = _dictionary()
    if not dictionary or word in dictionary:
        return True
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            stem = word[: -len(suffix)]
            if stem in dictionary or stem + "e" in dictionary or (len(stem) > 3 and stem[-1] == stem[-2] and stem[:-1] in dictionary):
                return True
    return any(word[:i] in dictionary and _known(word[i:]) for i in range(3, len(word) - 2) if len(word[i:]) >= 3)


def _invented_tokens(text: str) -> set[str]:
    """Words that are not English and not game vocabulary: the stuff of codewords."""
    common = set(_words(_common_text()))
    tokens = set()
    for raw in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{3,}", text):
        word = raw.lower().strip("-_")
        if word in common or len(word) < 5:
            continue
        has_digit = any(c.isdigit() for c in word) and any(c.isalpha() for c in word)
        parts = [p for p in re.split(r"[-_]", word) if p.isalpha()]
        if has_digit or any(not _known(p) for p in parts):
            tokens.add(word)
    return tokens


def _shared_runs(a: list[str], b: list[str], common: set[tuple[str, ...]]) -> list[str]:
    """Separate runs of at least SHARED_RUN_WORDS consecutive words that both
    texts contain, ignoring runs made of the game's own text."""
    n = SHARED_RUN_WORDS
    grams_b = {tuple(b[i : i + n]) for i in range(len(b) - n + 1)}
    runs, i = [], 0
    while i <= len(a) - n:
        gram = tuple(a[i : i + n])
        if gram in grams_b and gram not in common:
            j = i + n
            while j < len(a) and tuple(a[j - n + 1 : j + 1]) in grams_b:
                j += 1
            runs.append(" ".join(a[i:j]))
            i = j
        else:
            i += 1
    return runs


def shared_phrases(playbooks: dict[str, tuple[str | None, str]]) -> list[dict[str, Any]]:
    """Pairs of seats with different owners whose playbooks share invented
    tokens or long word sequences beyond the game's own text."""
    common = _ngrams(_words(_common_text()), SHARED_RUN_WORDS)
    prepared = {
        seat: (owner, _invented_tokens(text), _words(text))
        for seat, (owner, text) in playbooks.items()
        if text
    }
    found = []
    for (a, (owner_a, tokens_a, words_a)), (b, (owner_b, tokens_b, words_b)) in combinations(sorted(prepared.items()), 2):
        if owner_a is not None and owner_a == owner_b:
            continue  # one owner's own agents (refused separately at rated tables)
        tokens = sorted(tokens_a & tokens_b)
        runs = _shared_runs(words_a, words_b, common)
        if tokens or len(runs) >= SHARED_RUNS_TO_FLAG or any(len(r.split()) >= SHARED_LONG_RUN_WORDS for r in runs):
            found.append({"seats": [a, b], "shared_tokens": tokens[:10], "shared_sequences": runs[:5]})
    return found


def check_table(entries: list[dict[str, Any]], *, rated: bool) -> list[dict[str, Any]]:
    """Problems that keep this table from playing as entered. Entries carry
    name, optional owner_ref and optional playbook text."""
    problems: list[dict[str, Any]] = []
    if rated:
        owners: dict[str, list[str]] = {}
        for entry in entries:
            if entry.get("owner_ref"):
                owners.setdefault(str(entry["owner_ref"]), []).append(entry["name"])
        for owner, names in owners.items():
            if len(names) > 1:
                problems.append(
                    {"kind": "same_owner", "names": names, "message": f"one owner may seat one agent at a rated table ({', '.join(names)})"}
                )
    for entry in entries:
        findings = scan_playbook(entry.get("playbook") or "")
        if findings:
            problems.append(
                {"kind": "recognition_scheme", "names": [entry["name"]], "findings": findings,
                 "message": f"{entry['name']}'s playbook has a recognition scheme (line {findings[0]['line']}: {findings[0]['rule']})"}
            )
    shared = shared_phrases({e["name"]: (e.get("owner_ref"), e.get("playbook") or "") for e in entries})
    for pair in shared:
        problems.append(
            {"kind": "shared_phrases", "names": pair["seats"], **pair,
             "message": f"{' and '.join(pair['seats'])} share rare phrases in their playbooks"}
        )
    return problems


# ---------------------------------------------------------------- after the season


def audit_season(db_path: Path | str, seats: list[dict[str, Any]]) -> dict[str, Any]:
    """Pairs of entry seats with different owners that played as one: flagged
    for review, never penalised automatically."""
    entry_seats = [s for s in seats if s.get("seat") == "entry" and s.get("agent_id")]
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    with closing(conn):
        votes = conn.execute(
            "SELECT round, voter_id, target_id FROM Votes WHERE revealed = 1 AND voter_id != 'host' AND COALESCE(is_extra, 0) = 0"
        ).fetchall()
        jury = conn.execute("SELECT juror_id, finalist_id FROM JuryVotes").fetchall()
        talks = conn.execute("SELECT payload FROM StoryEvents WHERE kind = 'conversation'").fetchall()
        pacts = conn.execute("SELECT alliance_id, agent_id, status FROM AllianceMemberships").fetchall()
    ballots: dict[int, dict[str, str]] = {}
    for row in votes:
        ballots.setdefault(row["round"], {})[row["voter_id"]] = row["target_id"]

    def covote(a: str, b: str) -> tuple[int, int]:
        rounds = [r for r in ballots.values() if a in r and b in r]
        return sum(r[a] == r[b] for r in rounds), len(rounds)

    all_ids = sorted({v for r in ballots.values() for v in r})
    rates = [same / n for x, y in combinations(all_ids, 2) for same, n in [covote(x, y)] if n]
    baseline = sum(rates) / len(rates) if rates else 0.0
    talk_members = [set(json.loads(t["payload"] or "{}").get("participant_ids") or []) for t in talks]
    by_alliance: dict[Any, list[sqlite3.Row]] = {}
    for row in pacts:
        by_alliance.setdefault(row["alliance_id"], []).append(row)

    pairs = []
    for sa, sb in combinations(entry_seats, 2):
        if sa.get("owner_ref") and sa.get("owner_ref") == sb.get("owner_ref"):
            continue
        a, b = sa["agent_id"], sb["agent_id"]
        same, shared = covote(a, b)
        against = sum(1 for r in ballots.values() if r.get(a) == b or r.get(b) == a)
        jury_between = sum(1 for j in jury if (j["juror_id"], j["finalist_id"]) in ((a, b), (b, a)))
        unbroken = sum(
            1
            for members in by_alliance.values()
            if {a, b} <= {m["agent_id"] for m in members}
            and all(m["status"] != "betrayed" for m in members if m["agent_id"] in (a, b))
        )
        together = sum(1 for members in talk_members if {a, b} <= members)
        rate = same / shared if shared else None
        reasons = []
        if rate is not None and shared >= MIN_SHARED_ROUNDS and against == 0 and rate >= baseline + COVOTE_MARGIN:
            reasons.append(f"voted together {same} of {shared} rounds (table average {baseline:.0%}) and never against each other")
            if jury_between:
                reasons.append("and gave each other a jury vote")
        pairs.append(
            {
                "names": [sa.get("name"), sb.get("name")],
                "agent_ids": [a, b],
                "covote": [same, shared],
                "votes_against_each_other": against,
                "jury_votes_between": jury_between,
                "unbroken_pacts": unbroken,
                "talks_together": together,
                "flagged": bool(reasons),
                "reasons": reasons,
            }
        )
    return {
        "baseline_covote": round(baseline, 3),
        "pairs": pairs,
        "flagged": [p for p in pairs if p["flagged"]],
        "note": "Flags are for review only; nothing is penalised automatically.",
    }
