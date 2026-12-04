"""Airing: a finished season released to the public one round a day.

While a season airs, its complete folder is not in the served tree. It sits
in a private vault, and artifacts/seasons/<season>/ holds a copy cut to the
rounds released so far, so every public route shows "the season after round
N" and none can show more.

    <vault>/<season>/
        airing.json                 schedule, releases made, owning checkout
        full/<season>/              the complete season, never changed
        full-copy/<season>/         a second copy of it
        episodes/ep-NN/<season>/    one ready-made public folder per release
        notes/ep-NN/                the draft thread for that day (never served)

A cut copy is derived data, allowed by Danny on 2026-11-30 (AGENTS.md): it
only removes rows of later rounds and sets back fields that changed later.
Nothing is invented, the original is never touched, and every copy carries
derived.json with the original's checksum. Two things cannot be rebuilt
honestly for a past round and are left out until the finale: the strategy
judges' scores (written once, from the whole season) and pacts (their rows
are overwritten in place as the game goes on).

The clock (tick) releases what is due. It acts only where SURVIVOR_AIRING=1
and only for the checkout named in airing.json, under a file lock, so a dev
server or a test never releases anything.

Operator: python -m backend.airing plan|status|release|hold|resume|cancel|rebuild|preview
Standard library only.
"""

from __future__ import annotations

import fcntl
import gzip
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

STATE_NAME = "airing.json"
PUBLIC_NAME = "airing.json"  # the public facts, inside the served season folder
DERIVED_NAME = "derived.json"
DEFAULT_TZ = "America/New_York"
DEFAULT_TIME = "12:00"

# tables with no `round` column, and what a cut does with each; a table that is
# neither round-keyed nor named here stops the cut (a new table must be judged, not guessed)
_KEEP = ("Agents", "GameState", "CastRecords", "ChallengePuzzles", "GroupDiscussionParticipants", "Advantages", "sqlite_sequence",
         # an operator's replay (backend/fire_replay.py): voided rows go by their own round, row_round
         "VoidedRows")
_EMPTY = ("Alliances", "AllianceMemberships", "StrategyRatings", "NextRoundPreloads", "ViewerState")
_FINALE_KINDS = ("winner_declared", "jury_vote", "finale_intro")


class AiringError(RuntimeError):
    """Something an operator must look at; the message says what."""


def vault_root() -> Path:
    return Path(os.environ.get("SURVIVOR_AIRING_DIR") or Path.home() / ".kublai" / "state" / "agent-survivor" / "airing")


def seasons_root() -> Path:
    from .live_season import SEASONS_DIR

    return Path(SEASONS_DIR)


def _vault(season: str) -> Path:
    return vault_root() / season


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _write_json(path: Path, value: Any, mode: int = 0o600) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=1))
    tmp.chmod(mode)
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------- the record

def record(season: str) -> dict[str, Any] | None:
    """The airing record of a season, or None when it was never planned."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", season or ""):
        return None
    return _read_json(_vault(season) / STATE_NAME)


def records() -> list[dict[str, Any]]:
    root = vault_root()
    if not root.is_dir():
        return []
    out = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        rec = _read_json(folder / STATE_NAME)
        if rec:
            out.append(rec)
    return out


def active() -> dict[str, Any] | None:
    """The season on air (one at a time), or None."""
    return next((r for r in records() if r.get("status") == "airing"), None)


def gated(season: str) -> bool:
    """A season released this way is read with an email, while it airs and after."""
    rec = record(season)
    return bool(rec) and rec.get("status") in ("airing", "complete")


def _save(rec: dict[str, Any]) -> dict[str, Any]:
    rec = {**rec, "updated_at": _now().isoformat(timespec="seconds")}
    _write_json(_vault(rec["season"]) / STATE_NAME, rec)
    return rec


# ------------------------------------------------------------- the schedule

def _zone(rec: dict[str, Any]) -> ZoneInfo:
    return ZoneInfo(rec.get("tz") or DEFAULT_TZ)


def due_at(rec: dict[str, Any], episode: int) -> datetime:
    """When an episode is released: the start day plus one step a day, at the
    set wall-clock time in the set zone (so noon stays noon across a clock change)."""
    hour, minute = (int(x) for x in (rec.get("time") or DEFAULT_TIME).split(":"))
    day = date.fromisoformat(rec["start_date"]) + timedelta(days=(episode - 1) * int(rec.get("every_days") or 1))
    return datetime.combine(day, clock_time(hour, minute), tzinfo=_zone(rec))


def due_episode(rec: dict[str, Any], now: datetime | None = None) -> int:
    """The latest episode whose time has come (0 before the first)."""
    now = now or _now()
    total = len(rec.get("episodes") or [])
    out = 0
    for episode in range(1, total + 1):
        if due_at(rec, episode) <= now:
            out = episode
    return out


def next_release(rec: dict[str, Any]) -> datetime | None:
    nxt = int(rec.get("released") or 0) + 1
    if rec.get("status") != "airing" or rec.get("hold") or nxt > len(rec.get("episodes") or []):
        return None
    return due_at(rec, nxt)


def public_facts(rec: dict[str, Any]) -> dict[str, Any]:
    """What anyone may know about an airing: never anything about rounds not yet released."""
    released = int(rec.get("released") or 0)
    episodes = rec.get("episodes") or []
    nxt = next_release(rec)
    current = episodes[released - 1] if 0 < released <= len(episodes) else None
    return {
        "season": rec["season"],
        "label": rec.get("label") or "Agent Survivor",
        "episode": released,
        "episodes": len(episodes),
        "through_round": current["round"] if current else 0,
        "finale_out": bool(current and current.get("kind") == "finale"),
        "complete": rec.get("status") == "complete",
        "on_hold": bool(rec.get("hold")),
        "next_at": nxt.isoformat(timespec="minutes") if nxt else None,
        "start_at": due_at(rec, 1).isoformat(timespec="minutes"),
        "tz": rec.get("tz") or DEFAULT_TZ,
        "cast": rec.get("cast") or [],
    }


# --------------------------------------------------------------- episodes

def episodes_of(db: Path) -> list[dict[str, Any]]:
    """The release list of a finished season: one episode per round that ends
    with someone leaving, then the finale."""
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        out_rounds = {r[0] for r in conn.execute("SELECT DISTINCT round FROM StoryEvents WHERE kind = 'elimination'")}
        out_rounds |= {r[0] for r in conn.execute("SELECT DISTINCT elimination_round FROM Agents WHERE elimination_round IS NOT NULL")}
        marks = ",".join("?" for _ in _FINALE_KINDS)
        finale = conn.execute(f"SELECT MAX(round) FROM StoryEvents WHERE kind IN ({marks})", _FINALE_KINDS).fetchone()[0]
        winner = conn.execute("SELECT winner FROM GameState").fetchone()
    rounds = sorted(r for r in out_rounds if r is not None and (finale is None or r < finale))
    out = [{"episode": i, "round": rn, "kind": "round"} for i, rn in enumerate(rounds, start=1)]
    if finale is not None and winner and winner[0]:
        out.append({"episode": len(out) + 1, "round": finale, "kind": "finale"})
    return out


# -------------------------------------------------------------------- the cut

def _tables(conn: sqlite3.Connection) -> dict[str, list[str]]:
    names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {name: [c[1] for c in conn.execute(f'PRAGMA table_info("{name}")')] for name in names}


def cut_database(src: Path, dest: Path, through_round: int) -> None:
    """Write to `dest` a copy of the season database as it may be shown after
    `through_round`: later rows gone, later changes set back, judges' scores
    and pacts left out. Raises AiringError on a table it does not know."""
    dest = Path(dest)
    dest.unlink(missing_ok=True)
    with closing(sqlite3.connect(f"file:{src}?mode=ro", uri=True)) as source, closing(sqlite3.connect(dest)) as target:
        source.backup(target)
    n = int(through_round)
    with closing(sqlite3.connect(dest)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        tables = _tables(conn)
        unknown = [t for t, cols in tables.items() if "round" not in cols and t not in _KEEP and t not in _EMPTY]
        if unknown:
            raise AiringError(f"the cut does not know these tables: {', '.join(sorted(unknown))}")
        for table, cols in tables.items():
            if table in _EMPTY:  # first: ViewerState has a round column and must still go whole
                conn.execute(f'DELETE FROM "{table}"')
            elif "round" in cols:
                conn.execute(f'DELETE FROM "{table}" WHERE round > ?', (n,))
        if "GroupDiscussionParticipants" in tables and "GroupDiscussions" in tables:
            conn.execute("DELETE FROM GroupDiscussionParticipants WHERE discussion_id NOT IN (SELECT id FROM GroupDiscussions)")
        if "VoidedRows" in tables:
            # a voided row shows with its round; one with no round waits for the finale
            conn.execute("DELETE FROM VoidedRows WHERE row_round IS NULL OR row_round > ?", (n,))
        if "Advantages" in tables:
            conn.execute("DELETE FROM Advantages WHERE round_won > ?", (n,))
            conn.execute("UPDATE Advantages SET used_round = NULL WHERE used_round > ?", (n,))
        if "ChallengePuzzles" in tables:
            used = "SELECT puzzle_id FROM ChallengeAttempts UNION SELECT puzzle_id FROM ChallengeResults"
            conn.execute(f"DELETE FROM ChallengePuzzles WHERE puzzle_id NOT IN ({used})")
        # who is out, and fields the engine rewrites in place as the game goes on
        agent_cols = tables.get("Agents") or []
        conn.execute("UPDATE Agents SET elimination_round = NULL, status = 'active' WHERE elimination_round > ?", (n,))
        blank = {"has_immunity": 0, "idol_held": 0, "confessional_memory": "", "action_points": 0, "archetype": "", "archetype_source": "seeded", "archetype_updated_round": None}
        sets = [name for name in blank if name in agent_cols]
        if sets:
            conn.execute("UPDATE Agents SET " + ", ".join(f"{name} = ?" for name in sets), [blank[name] for name in sets])
        merged = 0
        if "TribeRounds" in tables:
            # each player's tribe as of its last round at or before the cut
            for agent_id, tribe in conn.execute(
                "SELECT agent_id, tribe FROM TribeRounds t WHERE id = (SELECT MAX(id) FROM TribeRounds WHERE agent_id = t.agent_id)"
            ).fetchall():
                conn.execute("UPDATE Agents SET team_id = ? WHERE agent_id = ?", (tribe, agent_id))
            merged = int(bool(conn.execute("SELECT 1 FROM TribeRounds WHERE tribe = 'merged' LIMIT 1").fetchone()))
            if not conn.execute("SELECT 1 FROM TribeRounds LIMIT 1").fetchone():
                merged = int(conn.execute("SELECT is_merged FROM GameState").fetchone()[0])
        else:
            merged = int(conn.execute("SELECT is_merged FROM GameState").fetchone()[0])
        conn.execute(
            "UPDATE GameState SET current_round = ?, phase = 'round', phase_step = 'complete', turn_index = 0, winner = NULL, is_merged = ?",
            (n, merged),
        )
        if "sqlite_sequence" in tables:
            for (name,) in conn.execute("SELECT name FROM sqlite_sequence").fetchall():
                if name in tables:
                    top = conn.execute(f'SELECT MAX(rowid) FROM "{name}"').fetchone()[0]
                    if top is None:
                        conn.execute("DELETE FROM sqlite_sequence WHERE name = ?", (name,))
                    else:
                        conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (top, name))
        conn.commit()
        conn.execute("VACUUM")  # deleted text must not stay in the file's free pages
    problems = check_cut(dest, n)
    if problems:
        dest.unlink(missing_ok=True)
        raise AiringError("the cut left later data behind: " + "; ".join(problems))


def check_cut(db: Path, through_round: int) -> list[str]:
    """Everything in a cut database that belongs to a later round (empty when clean)."""
    n = int(through_round)
    problems = []
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        tables = _tables(conn)
        for table, cols in tables.items():
            if "round" in cols:
                top = conn.execute(f'SELECT MAX(round) FROM "{table}"').fetchone()[0]
                if top is not None and top > n:
                    problems.append(f"{table} holds round {top}")
            for col in ("row_round", "elimination_round", "round_won", "used_round", "round_created", "joined_round", "left_round", "betrayed_round", "target_round", "archetype_updated_round"):
                if col in cols:
                    top = conn.execute(f'SELECT MAX("{col}") FROM "{table}"').fetchone()[0]
                    if top is not None and top > n:
                        problems.append(f"{table}.{col} holds {top}")
        if "VoidedRows" in tables and conn.execute("SELECT 1 FROM VoidedRows WHERE row_round IS NULL LIMIT 1").fetchone():
            problems.append("VoidedRows holds a row with no round")
        for table in ("JuryVotes", "StrategyRatings", "Alliances", "AllianceMemberships", "ViewerState", "NextRoundPreloads"):
            if table in tables and conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]:
                problems.append(f"{table} is not empty")
        game = conn.execute("SELECT current_round, winner FROM GameState").fetchone()
        if game and (game[1] or (game[0] or 0) > n):
            problems.append("GameState names a winner or a later round")
        marks = ",".join("?" for _ in _FINALE_KINDS)
        if conn.execute(f"SELECT 1 FROM StoryEvents WHERE kind IN ({marks}) LIMIT 1", _FINALE_KINDS).fetchone():
            problems.append("finale events are present")
        orphans = "SELECT 1 FROM GroupDiscussionParticipants WHERE discussion_id NOT IN (SELECT id FROM GroupDiscussions) LIMIT 1"
        if "GroupDiscussionParticipants" in tables and conn.execute(orphans).fetchone():
            problems.append("talk lines of a deleted discussion remain")
    return problems


def _last_event_local(db: Path, through_round: int) -> str | None:
    """The time of the last event at or before a round, as the prompt log writes
    time: this machine's local time, no zone (StoryEvents keep UTC)."""
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        stamp = conn.execute("SELECT MAX(created_at) FROM StoryEvents WHERE round <= ?", (int(through_round),)).fetchone()[0]
    if not stamp:
        return None
    moment = datetime.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%Y-%m-%dT%H:%M:%S")


def _utc_to_local(stamp: str) -> str:
    moment = datetime.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%Y-%m-%dT%H:%M:%S")


def voided_spans(db: Path, through_round: int) -> list[tuple[str, str, bool]]:
    """Spans of the prompt log (local time, as the log writes it) that hold calls
    an operator's replay voided for rounds after `through_round`. A replay voids
    everything after a point; the calls of later rounds lie between the last
    voided row of a released round (or the first voided row, when none was
    released) and the replay itself. Those spans are left out of a cut."""
    spans = []
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'VoidedRows'").fetchone():
            return []
        for (voided_at,) in conn.execute("SELECT DISTINCT voided_at FROM VoidedRows ORDER BY voided_at").fetchall():
            released, later = [], []
            for row_round, row_json in conn.execute(
                "SELECT row_round, row_json FROM VoidedRows WHERE voided_at = ? AND row_kind IS NOT 'before_replay'", (voided_at,)
            ):
                try:
                    row = json.loads(row_json)
                except ValueError:
                    continue
                stamp = row.get("created_at") or row.get("timestamp") or row.get("started_at")
                if not isinstance(stamp, str) or len(stamp) < 19:
                    continue
                (released if row_round is not None and row_round <= through_round else later).append(stamp[:19])
            if later:
                start = max(released) if released else min(later)
                # strictly after a released round's last row; from the first later row when none was released
                spans.append((_utc_to_local(start), _utc_to_local(voided_at), bool(released)))
    return spans


def cut_prompt_log(full_dir: Path, out_dir: Path, through_round: int) -> int:
    """Copy the prompt log up to the round's last event. Entries carry no round
    number, only a time, and the log is written in order. Returns lines kept."""
    from . import prompt_log

    gz, raw = Path(full_dir) / prompt_log.GZ_NAME, Path(full_dir) / prompt_log.LOG_NAME
    cutoff = _last_event_local(Path(full_dir) / "season.db", through_round)
    if cutoff is None or not (gz.exists() or raw.exists()):
        return 0
    opener = (lambda: gzip.open(gz, "rt", encoding="utf-8")) if gz.exists() else (lambda: open(raw, "rt", encoding="utf-8"))
    spans = voided_spans(Path(full_dir) / "season.db", through_round)
    kept = 0
    with opener() as source, gzip.open(Path(out_dir) / prompt_log.GZ_NAME, "wt", encoding="utf-8") as target:
        for line in source:
            try:
                at = str(json.loads(line).get("at") or "")
            except ValueError:
                continue
            if not at or at[:19] > cutoff:
                break  # in order: everything after this is later still
            if any((start < at[:19] if after else start <= at[:19]) and at[:19] <= end for start, end, after in spans):
                continue  # a call an operator's replay voided, for a round not yet released
            target.write(line if line.endswith("\n") else line + "\n")
            kept += 1
    return kept


_SCENE_ROUND = re.compile(r"round-(\d+)$")


def _cut_scenes(full_dir: Path, out_dir: Path, through_round: int) -> None:
    """Painted scenes of released rounds only (share/scenes.json and their pictures).
    A scene with no round of its own (the cast, the jury) is never in a cut."""
    source = _read_json(Path(full_dir) / "share" / "scenes.json")
    if not source:
        return
    kept = []
    for scene in source.get("scenes") or []:
        match = _SCENE_ROUND.search(str(scene.get("id") or ""))
        rn = scene.get("round") if isinstance(scene.get("round"), int) else (int(match.group(1)) if match else None)
        # by round only: the cast picture puts the winner front and centre, so it waits for the finale
        if rn is not None and rn <= through_round:
            picture = Path(full_dir) / "share" / str(scene.get("file") or "")
            if picture.is_file():
                shutil.copy2(picture, Path(out_dir) / "share" / picture.name)
                kept.append(scene)
    if kept:
        _write_json(Path(out_dir) / "share" / "scenes.json", {**source, "scenes": kept}, mode=0o644)


def build_episode(full_dir: Path, out_dir: Path, episode: dict[str, Any], *, total: int, label: str, full_sha: str,
                  cards: bool = True, earlier: Path | None = None, notes: Path | None = None) -> Path:
    """Write the public folder for one episode (never the finale: that is the full season)."""
    full_dir, out_dir = Path(full_dir), Path(out_dir)
    if episode.get("kind") == "finale":
        raise AiringError("the finale is the complete season, not a cut")
    shutil.rmtree(out_dir, ignore_errors=True)
    (out_dir / "share").mkdir(parents=True)
    rn = int(episode["round"])
    cut_database(full_dir / "season.db", out_dir / "season.db", rn)
    cut_prompt_log(full_dir, out_dir, rn)
    _cut_scenes(full_dir, out_dir, rn)
    stored = _read_json(full_dir / "scorecard.json") or {}
    _write_json(out_dir / "scorecard.json", {
        # only what was known before round 1; a real scorecard is written when a season ends
        "ok": True, "derived": True, "finished": False, "interrupted": None, "caps": {},
        "roster": stored.get("roster"), "season_seed": stored.get("season_seed"), "rules_version": stored.get("rules_version"),
    }, mode=0o644)
    # a record that says "over, not resumable", so no script adopts, resumes or judges this copy
    _write_json(out_dir / "run.json", {
        "season": out_dir.name, "status": "finished", "resumable": False, "derived": True,
        "not_resumable_because": "a derived copy for airing; the complete season is kept elsewhere",
    }, mode=0o644)
    _write_json(out_dir / DERIVED_NAME, {
        "derived_from": out_dir.name, "full_sha256": full_sha, "through_round": rn, "episode": episode["episode"],
        "built_at": _now().isoformat(timespec="seconds"),
        "note": "Rows of later rounds removed and later changes set back; nothing added. Judges' scores and pacts are left out until the finale.",
    }, mode=0o644)
    _write_json(out_dir / PUBLIC_NAME, {"season": out_dir.name, "label": label, "episode": episode["episode"], "episodes": total,
                                         "through_round": rn, "complete": False, "next_at": None}, mode=0o644)
    for name in ("entry.json",):
        if (full_dir / name).exists():
            shutil.copy2(full_dir / name, out_dir / name)
    if earlier is not None:
        for picture in sorted((Path(earlier) / "share").glob("day-*.png")):
            shutil.copy2(picture, out_dir / "share" / picture.name)
    _write_cards(out_dir, episode["episode"], cards=cards, notes=notes)
    return out_dir


def _write_cards(out_dir: Path, episode_no: int, *, cards: bool, notes: Path | None) -> None:
    """Share cards and the day's draft thread, from the cut alone. The report
    files the builder leaves are removed: the page is rendered when asked for."""
    from .season_report import write_report_files

    write_report_files(out_dir, seasons_dir=out_dir.parent, site_url=os.environ.get("SURVIVOR_PUBLIC_URL") or "https://agentsurvivor.com",
                       handle=None, cards=cards, video=False)
    share = out_dir / "share"
    thread = share / "thread.md"
    if thread.exists():
        if notes is not None:
            notes.mkdir(parents=True, exist_ok=True)
            shutil.move(str(thread), notes / "thread.md")
        else:
            thread.unlink()
    for name in ("report.json", "report.html"):
        (out_dir / name).unlink(missing_ok=True)
    cover = share / "season.png"
    if cover.exists():
        shutil.copy2(cover, share / f"day-{episode_no:02d}.png")


def _later_words(full_report: dict[str, Any], through_round: int) -> list[str]:
    """Sentences first written after `through_round` in the complete season: vote
    reasons, parting words, talk lines, jury reasons and final pitches. Words that
    also appear by that round (a repeated stock line) are left out."""
    def clip(text: Any) -> str:
        return json.dumps(str(text or "")[:80])[1:-1]

    early = json.dumps([r for r in full_report.get("rounds") or [] if r["round"] <= through_round])
    texts: list[str] = []
    for rnd in full_report.get("rounds") or []:
        if rnd["round"] <= through_round:
            continue
        texts.append(rnd.get("exit_words") or "")
        texts += [v.get("reason") or "" for v in rnd.get("votes") or []]
        texts += [line.get("text") or "" for talk in rnd.get("talks") or [] for line in talk.get("lines") or []]
    finale = full_report.get("finale") or {}
    texts += [j.get("reason") or "" for j in finale.get("jury") or []] + [pitch.get("text") or "" for pitch in finale.get("pitches") or []]
    return sorted({clip(t) for t in texts if len(str(t)) > 40 and clip(t) not in early})


def leak_scan(full_report: dict[str, Any], episode_dir: Path, through_round: int, *, label: str = "Agent Survivor", total: int = 0) -> list[str]:
    """What a visitor could read of rounds not yet released in one episode's
    pages: the report, the day pages, the teaser, the link preview and the email.
    Empty when clean."""
    from . import episode_mail, season_teaser
    from .season_report import build_season_report

    report = build_season_report(episode_dir, seasons_dir=Path(episode_dir).parent)
    facts = {"season": Path(episode_dir).name, "label": label, "episode": (report.get("airing") or {}).get("episode") or 0, "episodes": total,
             "complete": False, "next_at": None, "start_at": None, "tz": DEFAULT_TZ,
             "cast": [{"agent_id": m["agent_id"], "name": m["model"], "model_id": m.get("model_id")} for m in report.get("models") or []]}
    sample = {"id": 0, "email": "x@example.com", "access_token": "t" * 24, "unsub_token": "u" * 24, "status": "confirmed"}
    mail = episode_mail.episode(report, sample, db=Path(episode_dir) / "season.db") or {"subject": "", "html": "", "text": ""}
    from . import episode_story, season_episode
    from .episode_text import days as released_days

    day_pages = ""
    for item in released_days(report):
        story = episode_story.build(report, item["day"], Path(episode_dir) / "season.db")
        if story:
            day_pages += season_episode.render(story, facts, site="https://agentsurvivor.com", reader=True, released=len(released_days(report)))
    surfaces = {
        "day pages": json.dumps(day_pages),
        "report": json.dumps(report),
        "teaser": json.dumps(season_teaser.render(facts, report, site="https://agentsurvivor.com")),
        "email": json.dumps(mail["subject"] + mail["html"] + mail["text"]),
    }
    problems = []
    if report["season"].get("winner") or report.get("finale"):
        problems.append("the report holds a winner or a finale")
    winner = (full_report.get("season") or {}).get("winner")
    for name, blob in surfaces.items():
        hits = [text for text in _later_words(full_report, through_round) if text in blob]
        if hits:
            problems.append(f"{name} holds {len(hits)} sentence(s) from later rounds, e.g. {hits[0][:60]!r}")
        if winner and name != "report" and (f"{winner} wins" in blob or f"{winner} won" in blob):
            problems.append(f"{name} names the winner")
    return problems


# ------------------------------------------------------------------ planning

def _cast(db: Path) -> list[dict[str, str]]:
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM Agents ORDER BY agent_id").fetchall()
    return [{"agent_id": r["agent_id"], "name": (r["display_name"] if "display_name" in r.keys() and r["display_name"] else r["pseudonym"]),
             "model_id": r["model_id"]} for r in rows]


def _require_finished(season_dir: Path) -> None:
    from . import season_run

    if not (season_dir / "season.db").exists():
        raise AiringError(f"no season in {season_dir}")
    run = season_run.read(season_dir)
    if run and run.get("status") not in season_run.FINAL:
        raise AiringError(f"the season's run is {run.get('status')}, not over")
    if run and season_run.runner_alive(run, season_dir):
        raise AiringError("a runner process still owns this season")
    card = _read_json(season_dir / "scorecard.json") or {}
    if not card.get("finished"):
        raise AiringError("the season has no finished scorecard (no winner): nothing is planned for it")


def plan(season: str, *, start_date: str, at: str = DEFAULT_TIME, tz: str = DEFAULT_TZ, label: str = "Agent Survivor",
         cards: bool = True, seasons_dir: Path | None = None) -> dict[str, Any]:
    """Take a finished season off the public tree and get every episode ready.
    Nothing is public afterwards until the first release."""
    base = Path(seasons_dir) if seasons_dir else seasons_root()
    season_dir = base / season
    if record(season) and record(season).get("status") in ("airing", "complete"):
        raise AiringError(f"{season} already has an airing record")
    if active():
        raise AiringError(f"{active()['season']} is on air; one airing at a time")
    _require_finished(season_dir)
    date.fromisoformat(start_date)
    ZoneInfo(tz)
    episodes = episodes_of(season_dir / "season.db")
    if len(episodes) < 2 or episodes[-1]["kind"] != "finale":
        raise AiringError("the season has no finale to end on")
    vault = _vault(season)
    shutil.rmtree(vault, ignore_errors=True)
    vault.mkdir(parents=True)
    vault.chmod(0o700)
    with _lock(season):
        # checkpoint first so season.db alone holds everything, then keep a second copy
        with closing(sqlite3.connect(season_dir / "season.db")) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        full_sha = sha256_file(season_dir / "season.db")
        shutil.copytree(season_dir, vault / "full-copy" / season)
        from . import season_visibility

        prior = season_visibility.ensure(season_dir)
        rec = _save({
            "season": season, "label": label, "status": "building", "start_date": start_date, "time": at, "tz": tz, "every_days": 1,
            "episodes": episodes, "released": 0, "releases": [], "hold": False,
            "seasons_dir": str(base.resolve()), "host": machine_name(), "full_sha256": full_sha,
            "prior_visibility": {"state": prior.get("state"), "token": prior.get("token")},
            "key": prior.get("token") or secrets.token_urlsafe(18),
            "cast": _cast(season_dir / "season.db"), "planned_at": _now().isoformat(timespec="seconds"),
        })
        from .season_report import build_season_report

        full_report = build_season_report(season_dir)
        earlier = None
        for episode in episodes[:-1]:
            out = vault / "episodes" / f"ep-{episode['episode']:02d}" / season
            build_episode(season_dir, out, episode, total=len(episodes), label=label, full_sha=full_sha, cards=cards,
                          earlier=earlier, notes=vault / "notes" / f"ep-{episode['episode']:02d}")
            leaks = leak_scan(full_report, out, episode["round"], label=label, total=len(episodes))
            if leaks:
                # nothing has moved yet: the season stays where it was
                _save({**rec, "status": "failed", "failure": leaks})
                raise AiringError(f"episode {episode['episode']} would show later rounds: " + "; ".join(leaks))
            earlier = out
        (vault / "full").mkdir()
        os.rename(season_dir, vault / "full" / season)
        _hold_back_runner_flag(base, season)
        rec = _save({**rec, "status": "airing"})
    return rec


def _hold_back_runner_flag(base: Path, season: str) -> None:
    """runner_status.json keeps a copy of the last season's scorecard for the home page; take it out."""
    flag = base / "runner_status.json"
    status = _read_json(flag)
    if status and status.get("status") == "done":
        _write_json(flag, {"status": "idle", "finished_at": status.get("finished_at"), "note": "result held until the season airs"}, mode=0o644)


@contextmanager
def _lock(season: str) -> Iterator[None]:
    vault = _vault(season)
    vault.mkdir(parents=True, exist_ok=True)
    with open(vault / ".lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


# ------------------------------------------------------------------ releasing

def machine_name() -> str:
    """This machine's stable name: the Bonjour name set in Sharing ("kublai-2.local").
    socket.gethostname() on a Mac follows the network, so a new DHCP lease can turn
    "kublai-2.local" into "Mac.attlocal.net" overnight; that once left the clock
    believing another machine owned the airing (2026-12-02)."""
    try:
        import subprocess

        local = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001 - not a Mac, or scutil missing
        local = ""
    return f"{local}.local" if local else socket.gethostname()


def machine_names() -> set[str]:
    """Every name this machine answers to, in lower case."""
    return {n.lower() for n in (machine_name(), socket.gethostname()) if n}


def _owns(rec: dict[str, Any], base: Path) -> bool:
    return str(base.resolve()) == rec.get("seasons_dir") and str(rec.get("host") or "").lower() in machine_names()


def owns_here(rec: dict[str, Any]) -> bool:
    """Whether this machine is the one that releases `rec` (for the operator's checks)."""
    return _owns(rec, Path(rec.get("seasons_dir") or "."))


_warned: set[tuple[str, int]] = set()


def release(season: str, episode: int, *, seasons_dir: Path | None = None, purge: bool = True) -> dict[str, Any]:
    """Put episode `episode` on the public tree (the finale puts the complete season
    back). Safe to repeat. Returns the record."""
    base = Path(seasons_dir) if seasons_dir else seasons_root()
    with _lock(season):
        rec = record(season)
        if not rec or rec.get("status") != "airing":
            raise AiringError(f"{season} is not on air")
        if not _owns(rec, base):
            raise AiringError("this checkout does not own the airing")
        episodes = rec["episodes"]
        if not 1 <= episode <= len(episodes):
            raise AiringError(f"there is no episode {episode}")
        if episode <= int(rec.get("released") or 0):
            return rec
        vault, public = _vault(season), base / season
        item = episodes[episode - 1]
        staging = vault / "staging" / season
        shutil.rmtree(staging.parent, ignore_errors=True)
        staging.parent.mkdir(parents=True)
        final = item["kind"] == "finale"
        if final:
            full = vault / "full" / season
            if sha256_file(full / "season.db") != rec.get("full_sha256"):
                raise AiringError("the complete season's database no longer matches its checksum; nothing was released")
            shutil.copytree(full, staging)
        else:
            source = vault / "episodes" / f"ep-{episode:02d}" / season
            if not (source / "season.db").exists() or check_cut(source / "season.db", item["round"]):
                raise AiringError(f"episode {episode} is missing or not clean; nothing was released")
            shutil.copytree(source, staging)
        rec = {**rec, "released": episode, "releases": [*rec.get("releases", []), {"episode": episode, "at": _now().isoformat(timespec="seconds")}]}
        if final:
            rec["status"] = "complete"
        facts = public_facts(rec)
        _write_json(staging / PUBLIC_NAME, {k: facts[k] for k in ("season", "label", "episode", "episodes", "through_round", "complete", "next_at")}, mode=0o644)
        _write_json(staging / "visibility.json", {"state": "public", "token": None, "embargo": False})
        os.utime(staging / "season.db")  # the sitemap's "last changed" is this file's time
        retired = vault / "retired" / f"{season}-{int(time.time())}"
        retired.parent.mkdir(exist_ok=True)
        if public.exists():
            os.rename(public, retired)
        os.rename(staging, public)
        shutil.rmtree(retired.parent, ignore_errors=True)
        rec = _save(rec)
    if final:
        try:
            from .season_report import rescore_scorecard

            rescore_scorecard(base / season)
        except Exception as exc:  # noqa: BLE001 - the season is out; a rescore can be run by hand
            print(f"airing: rescore of {season} failed: {type(exc).__name__}: {exc}")
    if purge:
        from . import season_visibility

        season_visibility.purge_edge_cache(base / season)
    return rec


def tick(now: datetime | None = None, *, seasons_dir: Path | None = None, purge: bool = True) -> dict[str, Any] | None:
    """One pass of the clock: release the latest episode that is due. Returns the
    release made ({"season", "episode"}) or None. Acts only where SURVIVOR_AIRING=1."""
    if os.environ.get("SURVIVOR_AIRING") != "1":
        return None
    rec = active()
    if not rec or rec.get("hold"):
        return None
    base = Path(seasons_dir) if seasons_dir else seasons_root()
    due = due_episode(rec, now)
    if not _owns(rec, base):
        # a day that is due but cannot be released here is said out loud, once
        if due > int(rec.get("released") or 0) and (rec["season"], due) not in _warned:
            _warned.add((rec["season"], due))
            from . import season_run

            season_run.alert(f"{rec['season']}: day {due} is due but this server does not own the airing "
                             f"(record: host {rec.get('host')}, {rec.get('seasons_dir')}; here: {sorted(machine_names())}, {base.resolve()}). Nothing was released.")
        return None
    if due <= int(rec.get("released") or 0):
        return None
    # after downtime, go straight to the latest due episode: one swap, one email
    release(rec["season"], due, seasons_dir=base, purge=purge)
    return {"season": rec["season"], "episode": due}


def note_mailed(season: str, episode: int) -> None:
    """Record that the email for an episode has gone to everyone, so later passes skip it."""
    with _lock(season):
        rec = record(season)
        if rec:
            _save({**rec, "mailed": int(episode)})


def hold(season: str) -> dict[str, Any]:
    with _lock(season):
        rec = record(season)
        if not rec or rec.get("status") != "airing":
            raise AiringError(f"{season} is not on air")
        return _save({**rec, "hold": True, "held_at": _now().isoformat(timespec="seconds")})


def resume(season: str, now: datetime | None = None) -> dict[str, Any]:
    """Take a season off hold. The schedule moves so the next episode comes at
    the next release time, one a day after it: never several at once."""
    now = now or _now()
    with _lock(season):
        rec = record(season)
        if not rec or rec.get("status") != "airing":
            raise AiringError(f"{season} is not on air")
        nxt = int(rec.get("released") or 0) + 1
        rec = {**rec, "hold": False}
        local = now.astimezone(_zone(rec))
        day = local.date()
        probe = {**rec, "start_date": (day - timedelta(days=nxt - 1)).isoformat()}
        if due_at(probe, nxt) <= now:
            probe["start_date"] = (day + timedelta(days=1) - timedelta(days=nxt - 1)).isoformat()
        return _save(probe)


def cancel(season: str, *, seasons_dir: Path | None = None) -> dict[str, Any]:
    """Stop an airing: the complete season goes back to the public tree with the
    visibility it had before."""
    base = Path(seasons_dir) if seasons_dir else seasons_root()
    with _lock(season):
        rec = record(season)
        if not rec or rec.get("status") != "airing":
            raise AiringError(f"{season} is not on air")
        vault, public = _vault(season), base / season
        full = vault / "full" / season
        if sha256_file(full / "season.db") != rec.get("full_sha256"):
            raise AiringError("the complete season's database no longer matches its checksum")
        if public.exists():
            shutil.rmtree(public)
        os.rename(full, public)
        prior = rec.get("prior_visibility") or {}
        _write_json(public / "visibility.json", {"state": prior.get("state") or "unlisted", "token": prior.get("token") or rec.get("key"), "embargo": False})
        return _save({**rec, "status": "cancelled", "cancelled_at": _now().isoformat(timespec="seconds")})


def rebuild(season: str, *, cards: bool = True) -> list[int]:
    """Build the episodes not yet released again (after a template or Index change)."""
    with _lock(season):
        rec = record(season)
        if not rec or rec.get("status") != "airing":
            raise AiringError(f"{season} is not on air")
        vault = _vault(season)
        full = vault / "full" / season
        done = []
        for episode in rec["episodes"][:-1]:
            if episode["episode"] <= int(rec.get("released") or 0):
                continue
            out = vault / "episodes" / f"ep-{episode['episode']:02d}" / season
            earlier = vault / "episodes" / f"ep-{episode['episode'] - 1:02d}" / season if episode["episode"] > 1 else None
            build_episode(full, out, episode, total=len(rec["episodes"]), label=rec["label"], full_sha=rec["full_sha256"], cards=cards,
                          earlier=earlier, notes=vault / "notes" / f"ep-{episode['episode']:02d}")
            done.append(episode["episode"])
        return done


def _draw_card(folder: Path) -> Path | None:
    """The season card of `folder`, drawn on a temporary copy so nothing in `folder`
    changes. Returns the picture (in a temp dir the caller removes), or None."""
    import tempfile

    from .season_report import write_report_files

    tmp = Path(tempfile.mkdtemp(prefix="airing-card-"))
    copy = tmp / folder.name
    shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("share"))
    (copy / "share").mkdir()
    write_report_files(copy, seasons_dir=tmp, site_url=os.environ.get("SURVIVOR_PUBLIC_URL") or "https://agentsurvivor.com",
                       handle=None, cards=True, video=False)
    picture = copy / "share" / "season.png"
    return picture if picture.exists() and picture.stat().st_size else None


def redraw(season: str, *, seasons_dir: Path | None = None, purge: bool = True, draw=None) -> dict[str, Any]:
    """Draw again the day pictures of the episodes already out, and the complete
    season's card for the finale (after a card template fix). Only the pictures
    `day-NN.png` and `season.png` change; no database, report or text is touched.
    The days not yet released are redrawn by `rebuild`, which copies these forward."""
    draw = draw or _draw_card
    base = Path(seasons_dir) if seasons_dir else seasons_root()
    drawn: list[int] = []
    with _lock(season):
        rec = record(season)
        if not rec or rec.get("status") != "airing":
            raise AiringError(f"{season} is not on air")
        if not _owns(rec, base):
            raise AiringError("this checkout does not own the airing")
        vault, public = _vault(season), base / season
        released = int(rec.get("released") or 0)
        pictures: dict[int, Path] = {}
        full_card: Path | None = None
        try:
            for n in range(1, released + 1):
                folder = vault / "episodes" / f"ep-{n:02d}" / season
                picture = draw(folder)
                if picture is None:
                    raise AiringError(f"day {n}'s card could not be drawn; nothing was changed")
                pictures[n] = picture
            full_card = draw(vault / "full" / season)
            if full_card is None:
                raise AiringError("the complete season's card could not be drawn; nothing was changed")
            # every released folder holds the pictures of its own day and the days before it
            for n in range(1, released + 1):
                share = vault / "episodes" / f"ep-{n:02d}" / season / "share"
                share.mkdir(exist_ok=True)
                for m in range(1, n + 1):
                    shutil.copy2(pictures[m], share / f"day-{m:02d}.png")
                shutil.copy2(pictures[n], share / "season.png")
            (vault / "full" / season / "share").mkdir(exist_ok=True)
            shutil.copy2(full_card, vault / "full" / season / "share" / "season.png")
            if released and (public / "share").is_dir():
                for m in range(1, released + 1):
                    shutil.copy2(pictures[m], public / "share" / f"day-{m:02d}.png")
                shutil.copy2(pictures[released], public / "share" / "season.png")
            drawn = sorted(pictures)
        finally:
            for picture in [*pictures.values(), *([full_card] if full_card else [])]:
                scratch = Path(picture).parents[2]
                if scratch.name.startswith("airing-card-"):  # only the temp dirs _draw_card made
                    shutil.rmtree(scratch, ignore_errors=True)
    if purge and released:
        from . import season_visibility

        season_visibility.purge_edge_cache(base / season)
    return {"days": drawn, "full": True}


# ------------------------------------------------------- the operator's view

_PREVIEW = re.compile(r"^(?P<key>.+)-ep(?P<n>\d{2})$")


def private_dir(season: str, key: str | None) -> Path | None:
    """The folder a holder of the airing's key may read: the complete season, or
    one episode's when the key ends in -epNN. None without the right key."""
    import hmac

    rec = record(season)
    if not rec or not key or rec.get("status") != "airing":
        return None
    match = _PREVIEW.match(key)
    base_key = match.group("key") if match else key
    if not hmac.compare_digest(str(base_key), str(rec.get("key") or "")):
        return None
    vault = _vault(season)
    if match:
        folder = vault / "episodes" / f"ep-{match.group('n')}" / season
    else:
        folder = vault / "full" / season
    return folder if (folder / "season.db").exists() else None


def full_dir(season: str) -> Path | None:
    """The complete season's folder while it is on air, for a caller that has made
    its own check of who is asking (the password page, backend/api.py). None for a
    season that is not on air: once the last day is out, the public folder is complete."""
    rec = record(season)
    if not rec or rec.get("status") != "airing":
        return None
    folder = _vault(season) / "full" / season
    return folder if (folder / "season.db").exists() else None


def day_dir(season: str, episode: int) -> Path | None:
    """The folder one day will be released from, while the season is on air: that day's
    cut, or the complete season for the last day. For a caller that has made its own
    check of who is asking (the operator's preview of each day's email, backend/api.py)."""
    rec = record(season)
    if not rec or rec.get("status") != "airing" or not 1 <= int(episode) <= len(rec.get("episodes") or []):
        return None
    cut = _vault(season) / "episodes" / f"ep-{int(episode):02d}" / season
    if (cut / "season.db").exists():
        return cut
    return full_dir(season) if int(episode) == len(rec.get("episodes") or []) else None


def status_text(rec: dict[str, Any]) -> str:
    facts = public_facts(rec)
    lines = [f"{rec['season']}  ({rec.get('label')})  status: {rec.get('status')}{'  ON HOLD' if rec.get('hold') else ''}",
             f"released {facts['episode']} of {facts['episodes']}; next: {facts['next_at'] or 'none'}"]
    for episode in rec.get("episodes") or []:
        mark = "out " if episode["episode"] <= facts["episode"] else "    "
        lines.append(f"  {mark}ep {episode['episode']:>2}  round {episode['round']:>2}  {episode['kind']:<6}  {due_at(rec, episode['episode']).isoformat(timespec='minutes')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python -m backend.airing", description="Release a finished season one round a day.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="take a finished season off the public tree and build its episodes")
    p.add_argument("season")
    p.add_argument("--start", required=True, help="date of the first release, YYYY-MM-DD")
    p.add_argument("--time", default=DEFAULT_TIME)
    p.add_argument("--tz", default=DEFAULT_TZ)
    p.add_argument("--label", default="Agent Survivor")
    p.add_argument("--no-cards", action="store_true")
    sub.add_parser("status")
    for name in ("hold", "resume", "cancel", "rebuild", "redraw", "preview"):
        sub.add_parser(name).add_argument("season")
    p = sub.add_parser("release", help="release an episode now, by hand")
    p.add_argument("season")
    p.add_argument("episode", type=int)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "plan":
            print(status_text(plan(args.season, start_date=args.start, at=args.time, tz=args.tz, label=args.label, cards=not args.no_cards)))
        elif args.cmd == "status":
            print("\n\n".join(status_text(r) for r in records()) or "no airing planned")
        elif args.cmd == "release":
            print(status_text(release(args.season, args.episode)))
        elif args.cmd == "hold":
            print(status_text(hold(args.season)))
        elif args.cmd == "resume":
            print(status_text(resume(args.season)))
        elif args.cmd == "cancel":
            print(status_text(cancel(args.season)))
        elif args.cmd == "rebuild":
            print("rebuilt episodes:", rebuild(args.season))
        elif args.cmd == "redraw":
            print("redrew day pictures:", redraw(args.season)["days"], "and the complete season's card")
        elif args.cmd == "preview":
            rec = record(args.season)
            if not rec:
                raise AiringError(f"{args.season} has no airing record")
            site = (os.environ.get("SURVIVOR_PUBLIC_URL") or "https://agentsurvivor.com").rstrip("/")
            print(f"complete season: {site}/report/{args.season}?k={rec['key']}")
            for episode in rec["episodes"][:-1]:
                print(f"day {episode['episode']:>2}: {site}/report/{args.season}?k={rec['key']}-ep{episode['episode']:02d}")
    except AiringError as exc:
        print(f"airing: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
