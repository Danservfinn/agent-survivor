"""Replay a season's fire on the operator's ruling (Danny, 2026-11-30).

The first frontier season's fire ended level after ten puzzles and a draw fixed
by the seed decided it. Danny ruled that a fire must surface a winner on skill
(rules v48, backend/fire.py) and that the fire be played again. This module does
that without hiding anything:

- every row the game wrote after the final four's choice (the fire, the
  elimination, parting words, the jury house, the end-of-round notebooks, and any
  finale steps) moves into the audit table VoidedRows, with the ruling;
- the player the voided fire sent home is back in the game, and the immunity
  holder holds immunity again, as before the fire;
- each notebook the voided steps rewrote goes back to its exact text before the
  fire, read from the season's own prompt log (the last prompt each player got
  before the fire shows its notebook word for word); the text replaced is kept
  in VoidedRows;
- the game state goes back to the fire step. The prompt log and the bill keep
  every call, voided or not.

Nothing is invented: every restored value is one the season itself recorded.
The season must be held and its runner stopped. The report shows the ruling.
"""

from __future__ import annotations

import gzip
import json
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

NOTEBOOK_START = "Your private notebook: "
NOTEBOOK_END = "\n\nGame record visible to you:"

AUDIT_SQL = """
CREATE TABLE IF NOT EXISTS VoidedRows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    voided_at TEXT NOT NULL,
    ruling TEXT NOT NULL,
    by_who TEXT NOT NULL,
    table_name TEXT NOT NULL,
    row_round INTEGER,
    row_kind TEXT,
    row_json TEXT NOT NULL
)
"""
# tables restored by hand (GameState, Agents, ViewerState) or not game rows
SKIP = {"sqlite_sequence", "VoidedRows", "GameState", "Agents", "ViewerState"}
# tables with no time column whose rows for a round are all written before that
# round's challenge (TribeRounds: at the end of the round before), so the fire
# round's rows stand and only later rounds' rows are voided
WRITTEN_BEFORE_THE_ROUND = {"TribeRounds"}


def _rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _cols(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _notebook_from_messages(messages: Any) -> str | None:
    """The notebook text a prompt showed, word for word, or None if it showed none."""
    for message in messages or []:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        if not isinstance(content, str) or NOTEBOOK_START not in content:
            continue
        start = content.index(NOTEBOOK_START) + len(NOTEBOOK_START)
        end = content.find(NOTEBOOK_END, start)
        if end < 0:
            return None
        text = content[start:end]
        return None if text == "(empty)" else text
    return None


def notebooks_before(prompt_log: Path, pseudonyms: dict[str, str], before_index: int) -> dict[str, str | None]:
    """agent id -> the notebook its last prompt before record `before_index` showed."""
    by_name = {v: k for k, v in pseudonyms.items()}
    out: dict[str, str | None] = {}
    opener = gzip.open if str(prompt_log).endswith(".gz") else open
    with opener(prompt_log, "rt") as fh:
        for index, line in enumerate(fh):
            if index >= before_index:
                break
            if not line.strip():
                continue
            record = json.loads(line)
            aid = by_name.get(record.get("player"))
            if not aid:
                continue
            text = _notebook_from_messages(record.get("messages"))
            if text is not None or NOTEBOOK_START in json.dumps(record.get("messages") or ""):
                out[aid] = text
    return out


def players_after(prompt_log: Path, pseudonyms: dict[str, str], from_index: int) -> set[str]:
    """Agent ids with any prompt-log record at or after record `from_index`."""
    by_name = {v: k for k, v in pseudonyms.items()}
    out: set[str] = set()
    opener = gzip.open if str(prompt_log).endswith(".gz") else open
    with opener(prompt_log, "rt") as fh:
        for index, line in enumerate(fh):
            if index < from_index or not line.strip():
                continue
            aid = by_name.get(json.loads(line).get("player"))
            if aid:
                out.add(aid)
    return out


def _prompt_index_of(prompt_log: Path, step: str, round_at: str) -> int:
    """Index of the first prompt-log record for `step` at or after the given time (the fire choice's call)."""
    opener = gzip.open if str(prompt_log).endswith(".gz") else open
    with opener(prompt_log, "rt") as fh:
        for index, line in enumerate(fh):
            if line.strip() and json.loads(line).get("step") == step:
                return index
    raise SystemExit(f"no {step} call in the prompt log")


def plan(season_dir: Path) -> dict[str, Any]:
    """What a replay of the latest fire would change, without changing anything."""
    db = season_dir / "season.db"
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        choice = conn.execute("SELECT * FROM StoryEvents WHERE kind = 'fire_choice' ORDER BY id DESC LIMIT 1").fetchone()
        if not choice:
            raise SystemExit("this season has no fire")
        duel = conn.execute("SELECT * FROM StoryEvents WHERE kind = 'fire_duel' AND id > ? ORDER BY id LIMIT 1", (choice["id"],)).fetchone()
        if not duel:
            raise SystemExit("the fire has not been made yet: nothing to replay")
        round_number = choice["round"]
        choice_turn = conn.execute(
            "SELECT * FROM Turns WHERE round = ? AND phase_step = 'fire_choice' ORDER BY id DESC LIMIT 1", (round_number,)
        ).fetchone()
        choice_thought = conn.execute(
            "SELECT MAX(id) FROM RoundThoughts WHERE round = ? AND step = 'fire_choice'", (round_number,)
        ).fetchone()[0] or 0
        cutoff = choice["created_at"]
        voided: dict[str, list[dict[str, Any]]] = {}
        problems: list[str] = []
        for table in [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]:
            if table in SKIP:
                continue
            cols = _cols(conn, table)
            if table == "StoryEvents":
                rows = _rows(conn, "SELECT * FROM StoryEvents WHERE id > ?", (choice["id"],))
            elif table == "Turns":
                rows = _rows(conn, "SELECT * FROM Turns WHERE id > ?", (choice_turn["id"],))
            elif table == "RoundThoughts":
                rows = _rows(conn, "SELECT * FROM RoundThoughts WHERE id > ?", (choice_thought,))
            else:
                stamp = next((c for c in ("created_at", "timestamp", "started_at") if c in cols), None)
                if "updated_at" in cols:
                    changed = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE updated_at > ?", (cutoff,)).fetchone()[0]
                    if changed and not stamp:
                        problems.append(f"{table}: {changed} rows changed after the fire choice and cannot be restored")
                if not stamp:
                    # no time column: rows of later rounds are voided; rows of the
                    # fire's round cannot be placed before or after it, except in
                    # tables written before the round began
                    if "round" not in cols:
                        if conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
                            problems.append(f"{table}: rows with neither a time nor a round; cannot tell which side of the fire they fall on")
                        continue
                    same = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE round = ?", (round_number,)).fetchone()[0]
                    if same and table not in WRITTEN_BEFORE_THE_ROUND:
                        problems.append(f"{table}: {same} rows of the fire's round and no time; cannot tell which side of the fire they fall on")
                    rows = _rows(conn, f"SELECT * FROM {table} WHERE round > ?", (round_number,))
                    if rows:
                        voided[table] = rows
                    continue
                same = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {stamp} = ?", (cutoff,)).fetchone()[0]
                if same:
                    problems.append(f"{table}: {same} rows share the fire choice's second; cannot tell which side they fall on")
                rows = _rows(conn, f"SELECT * FROM {table} WHERE {stamp} > ?", (cutoff,))
                if "updated_at" in cols:
                    late = conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE updated_at > ? AND {stamp} <= ?", (cutoff, cutoff)
                    ).fetchone()[0]
                    if late:
                        problems.append(f"{table}: {late} older rows were changed after the fire choice and cannot be restored")
            if rows:
                voided[table] = rows
        eliminated = [
            json.loads(e["payload"] or "{}").get("eliminated_id")
            for e in voided.get("StoryEvents", []) if e["kind"] == "elimination"
        ]
        back_in = [aid for aid in eliminated if aid]
        challenge = conn.execute(
            "SELECT payload FROM StoryEvents WHERE round = ? AND kind = 'challenge_result' ORDER BY id DESC LIMIT 1", (round_number,)
        ).fetchone()
        immune = json.loads((challenge["payload"] if challenge else None) or "{}").get("immunity_agent_ids") or []
        agents = {r["agent_id"]: dict(r) for r in conn.execute("SELECT * FROM Agents")}
        state = dict(conn.execute("SELECT * FROM GameState").fetchone())
        viewer_row = conn.execute("SELECT * FROM ViewerState").fetchone()
        viewer = dict(viewer_row) if viewer_row else None
    log = season_dir / "prompts.jsonl.gz"
    if not log.exists():
        log = season_dir / "prompts.jsonl"
    index = _prompt_index_of(log, "fire_choice", cutoff)
    names = {a: r["pseudonym"] for a, r in agents.items()}
    before = notebooks_before(log, names, index + 1)
    notebooks = {
        aid: {"now": agents[aid]["confessional_memory"], "restore": text}
        for aid, text in before.items()
        if aid in agents and (agents[aid]["confessional_memory"] or None) != text
    }
    # the check that the prompt log gives notebooks word for word: every notebook
    # no voided call could have rewritten must match the database exactly
    called_after = players_after(log, names, index + 1)
    notebooks_matching = sorted(aid for aid, text in before.items() if aid in agents and aid not in notebooks)
    for aid in sorted(notebooks):
        if aid not in called_after:
            problems.append(f"{aid}: its notebook differs from its last prompt before the fire, but it made no call after the fire choice")
    for aid in sorted(set(agents) - set(before)):
        if (agents[aid]["confessional_memory"] or "") and aid in called_after:
            problems.append(f"{aid}: no prompt before the fire shows its notebook, so it cannot be restored")
    return {
        "round": round_number,
        "fire_choice_event": choice["id"],
        "first_fire": {"dialogue": duel["dialogue"], "payload": json.loads(duel["payload"] or "{}")},
        "voided": {t: len(v) for t, v in voided.items()},
        "rows": voided,
        "back_in": back_in,
        "immunity": immune,
        "notebooks": notebooks,
        "state_now": state,
        "state_after": {"current_round": round_number, "phase": choice_turn["phase"], "phase_step": "fire_duel",
                        "turn_index": choice_turn["turn_index"], "winner": None, "updated_at": cutoff},
        "agents_before": {aid: agents[aid] for aid in set(back_in) | set(immune) | set(notebooks)},
        "notebooks_matching": notebooks_matching,
        "viewer_now": viewer,
        "viewer_after": None if viewer is None else {**viewer, "round": round_number, "phase": choice_turn["phase"],
                                                    "replay_index": 0, "is_playing": 0},
        "problems": problems,
    }


def replay(season_dir: Path, *, by: str, reason: str) -> dict[str, Any]:
    """Void everything after the fire choice and set the season to make fire again."""
    p = plan(season_dir)
    if p["problems"]:
        raise SystemExit("cannot replay the fire:\n  " + "\n  ".join(p["problems"]))
    db = season_dir / "season.db"
    backup = season_dir / f"season.db.before-fire-replay-{int(time.time())}"
    shutil.copy2(db, backup)
    now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    ruling = json.dumps({"ruling": "fire replayed", "reason": reason, "first_fire": p["first_fire"]["dialogue"]}, ensure_ascii=False)
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        with conn:
            conn.execute(AUDIT_SQL)
            for table, rows in p["rows"].items():
                for row in rows:
                    conn.execute(
                        "INSERT INTO VoidedRows (voided_at, ruling, by_who, table_name, row_round, row_kind, row_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (now, ruling, by, table, row.get("round"), row.get("kind") or row.get("step") or row.get("phase_step"),
                         json.dumps(row, ensure_ascii=False, default=str)),
                    )
                key = "id" if "id" in rows[0] else None
                if key is None:
                    raise SystemExit(f"{table} has no id column; cannot remove its rows safely")
                conn.executemany(f"DELETE FROM {table} WHERE id = ?", [(row["id"],) for row in rows])
            for aid, before in p["agents_before"].items():
                conn.execute(
                    "INSERT INTO VoidedRows (voided_at, ruling, by_who, table_name, row_round, row_kind, row_json) VALUES (?, ?, ?, 'Agents', ?, 'before_replay', ?)",
                    (now, ruling, by, p["round"], json.dumps(before, ensure_ascii=False, default=str)),
                )
            for aid in p["back_in"]:
                conn.execute("UPDATE Agents SET status = 'active', elimination_round = NULL WHERE agent_id = ?", (aid,))
            for aid in p["immunity"]:
                conn.execute("UPDATE Agents SET has_immunity = 1 WHERE agent_id = ?", (aid,))
            for aid, notebook in p["notebooks"].items():
                conn.execute("UPDATE Agents SET confessional_memory = ? WHERE agent_id = ?", (notebook["restore"], aid))
            conn.execute(
                "INSERT INTO VoidedRows (voided_at, ruling, by_who, table_name, row_round, row_kind, row_json) VALUES (?, ?, ?, 'GameState', ?, 'before_replay', ?)",
                (now, ruling, by, p["round"], json.dumps(p["state_now"], ensure_ascii=False, default=str)),
            )
            if p["viewer_now"] and (p["viewer_now"]["round"], p["viewer_now"]["phase"]) != (p["round"], p["viewer_after"]["phase"]):
                conn.execute(
                    "INSERT INTO VoidedRows (voided_at, ruling, by_who, table_name, row_round, row_kind, row_json) VALUES (?, ?, ?, 'ViewerState', ?, 'before_replay', ?)",
                    (now, ruling, by, p["round"], json.dumps(p["viewer_now"], ensure_ascii=False, default=str)),
                )
                v = p["viewer_after"]
                conn.execute("UPDATE ViewerState SET round = ?, phase = ?, replay_index = 0, is_playing = 0 WHERE season_id = ?",
                             (v["round"], v["phase"], v["season_id"]))
            after = p["state_after"]
            conn.execute(
                "UPDATE GameState SET current_round = ?, phase = ?, phase_step = ?, turn_index = ?, winner = NULL, updated_at = ?",
                (after["current_round"], after["phase"], after["phase_step"], after["turn_index"], after["updated_at"]),
            )
    return {"round": p["round"], "voided": p["voided"], "back_in": p["back_in"], "immunity": p["immunity"],
            "notebooks_restored": sorted(p["notebooks"]), "state": p["state_after"], "backup": str(backup)}


def rulings(season_dir: Path) -> list[dict[str, Any]]:
    """The operator's rulings on this season, for the report: one per replayed fire."""
    db = season_dir / "season.db"
    if not db.exists():
        return []
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        try:
            rows = conn.execute(
                "SELECT ruling, by_who, voided_at, row_round FROM VoidedRows WHERE table_name = 'StoryEvents' AND row_kind = 'fire_duel' ORDER BY id"
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    out = []
    for ruling, by_who, voided_at, row_round in rows:
        detail = json.loads(ruling)
        out.append({"round": row_round, "what": "The fire was played again", "by": by_who, "at": voided_at,
                    "reason": detail.get("reason"), "first_fire": detail.get("first_fire")})
    return out
