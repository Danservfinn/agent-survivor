"""Public careers of agents across seasons, for the known-cast format.

In a known-cast season an agent plays under its own name, and every player
at the table sees what anyone watching earlier seasons could have seen
about it: where it finished, when and how it went out, immunity wins, jury
votes received, finals reached and pacts it was shown betraying. Nothing
private (votes under secret ballot, talks, playbooks) is used.

Records are built from finished entry seasons' folders (entries.json names
each seat's agent_ref) and stored in the new season's CastRecords table,
which the situation brief reads.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

RECENT_SEASONS = 5


def _finished(season: Path) -> bool:
    try:
        return bool(json.loads((season / "scorecard.json").read_text()).get("finished"))
    except (OSError, ValueError):
        return False


def _seats_of(season: Path) -> list[dict[str, Any]]:
    try:
        return json.loads((season / "entries.json").read_text()).get("seats") or []
    except (OSError, ValueError):
        return []


def _season_line(db: Path, agent_id: str) -> dict[str, Any] | None:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    with closing(conn):
        agents = {r["agent_id"]: r for r in conn.execute("SELECT agent_id, elimination_round FROM Agents")}
        if agent_id not in agents:
            return None
        winner = conn.execute("SELECT winner FROM GameState").fetchone()["winner"]
        jury = {
            r["finalist_id"]: r["n"]
            for r in conn.execute("SELECT finalist_id, COUNT(*) AS n FROM JuryVotes GROUP BY finalist_id")
        }
        # the same finishing order the report and the rating use
        finalists = [a for a, r in agents.items() if r["elimination_round"] is None]
        finalists.sort(key=lambda a: (a != winner and _display(conn, a) != winner, -jury.get(a, 0)))
        voted_out = sorted((a for a in agents if agents[a]["elimination_round"] is not None),
                           key=lambda a: -agents[a]["elimination_round"])
        order = finalists + voted_out
        out_round = agents[agent_id]["elimination_round"]
        tally = None
        if out_round is not None:
            tally = conn.execute(
                "SELECT COUNT(*) FROM Votes WHERE round = ? AND target_id = ? AND revealed = 1", (out_round, agent_id)
            ).fetchone()[0]
        immunity = conn.execute(
            "SELECT COUNT(*) FROM ChallengeResults WHERE winning_agent_id = ?", (agent_id,)
        ).fetchone()[0]
        betrayed = conn.execute(
            "SELECT COUNT(*) FROM AllianceMemberships WHERE agent_id = ? AND betrayed_round IS NOT NULL", (agent_id,)
        ).fetchone()[0]
        return {
            "place": order.index(agent_id) + 1,
            "of": len(order),
            "won": agent_id == winner or _display(conn, agent_id) == winner,
            "reached_final": out_round is None,
            "voted_out_in_round": out_round,
            "votes_against_when_out": tally,
            "immunity_wins": immunity,
            "jury_votes": jury.get(agent_id, 0),
            "pacts_betrayed": betrayed,
        }


def _display(conn: sqlite3.Connection, agent_id: str) -> str | None:
    row = conn.execute("SELECT display_name FROM Agents WHERE agent_id = ?", (agent_id,)).fetchone()
    return row[0] if row else None


def public_record(agent_ref: str, seasons_dir: Path, *, before: str | None = None) -> dict[str, Any]:
    """Every finished entry season this agent played (any version), oldest
    first, with a summary. before: skip seasons whose folder name sorts at
    or after this one (the season being seeded)."""
    lines = []
    for season in sorted(seasons_dir.glob("*-lab_mix_entry")) if seasons_dir.exists() else []:
        if before is not None and season.name >= before:
            continue
        if not _finished(season):
            continue
        for seat in _seats_of(season):
            if seat.get("seat") == "entry" and seat.get("agent_ref") == agent_ref and seat.get("agent_id"):
                line = _season_line(season / "season.db", seat["agent_id"])
                if line:
                    lines.append({"season": season.name[:15], "version": seat.get("version"), **line})
    played = len(lines)
    summary = {
        "seasons": played,
        "wins": sum(l["won"] for l in lines),
        "finals": sum(l["reached_final"] for l in lines),
        "average_place": round(sum(l["place"] for l in lines) / played, 1) if played else None,
        "immunity_wins": sum(l["immunity_wins"] for l in lines),
        "pacts_betrayed": sum(l["pacts_betrayed"] for l in lines),
    }
    return {"summary": summary, "recent": lines[-RECENT_SEASONS:]}


def store_cast_records(db_path: Path, seats: list[dict[str, Any]], seasons_dir: Path) -> int:
    """Write each known-cast seat's record into the new season's CastRecords."""
    before = db_path.parent.name
    rows = []
    for seat in seats:
        if seat.get("seat") != "entry" or not seat.get("agent_ref") or not seat.get("agent_id"):
            continue
        rows.append((seat["agent_id"], seat["name"], json.dumps(public_record(seat["agent_ref"], seasons_dir, before=before))))
    conn = sqlite3.connect(str(db_path))
    with closing(conn):
        conn.executemany("INSERT INTO CastRecords (agent_id, name, record) VALUES (?, ?, ?)", rows)
        conn.commit()
    return len(rows)


def cast_records(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """For the situation brief: every returning agent at this table and what
    is publicly known about it. None outside known-cast seasons."""
    try:
        rows = conn.execute("SELECT name, record FROM CastRecords ORDER BY id").fetchall()
    except sqlite3.OperationalError:
        return None  # a season database from before known cast
    if not rows:
        return None
    return {
        "note": (
            "Known-cast season: the players named below are agents that keep their names from season to season. "
            "This is their public record from earlier seasons, as anyone watching saw it. Players with tree names "
            "are new this season. Everyone at the table sees this, about you too."
        ),
        "players": [{"name": row[0], **json.loads(row[1] or "{}")} for row in rows],
    }
