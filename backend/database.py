from __future__ import annotations

import json
import os
import random
import sqlite3
from pathlib import Path
from typing import Any

from .challenge_fixtures import CHALLENGE_PUZZLES
from .fixtures import DEMO_AGENTS
from .model_rosters import agents_for_roster

DATABASE_PATH = Path(os.environ.get("SURVIVOR_DB_PATH", Path(__file__).with_name("survivor.db")))

JSON_COLUMNS = {
    "receiver_ids",
    "trust_telemetry",
    "state_delta",
    "actor_ids",
    "target_ids",
    "payload",
    "context_digest",
    "generated_payload",
    "alignment_json",
    "examples",
    "answer",
    "attempt_payload",
    "result_payload",
    "immunity_agent_ids",
    "transcript",
}


# Seasons start at round 1 (they started at round 7 until 2026-11-24).
FIRST_ROUND = 1


def round_start_step() -> str:
    """First step of a round. The fast step list (production) opens with the
    challenge; the long list opens with a camp scene. Must match
    turn_controller._phase_steps."""
    if os.environ.get("AGENT_SURVIVOR_FAST_BENCHMARK") == "1":
        return "challenge_intro"
    return "camp_pre_challenge_read"


def json_dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def json_loads(value: str | None, fallback: Any = None) -> Any:
    if value is None or value == "":
        return fallback
    return json.loads(value)


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for key in JSON_COLUMNS.intersection(data):
        data[key] = json_loads(data[key], [] if key.endswith("_ids") else {})
    return data


def get_db_connection(path: Path | str | None = None) -> sqlite3.Connection:
    db_path = Path(path) if path else DATABASE_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_database(reset: bool = False, path: Path | str | None = None) -> None:
    db_path = Path(path) if path else DATABASE_PATH
    if reset and db_path.exists():
        db_path.unlink()

    conn = get_db_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS GameState (
                season_id INTEGER PRIMARY KEY,
                current_round INTEGER NOT NULL,
                phase TEXT NOT NULL,
                phase_step TEXT NOT NULL,
                turn_index INTEGER NOT NULL,
                is_merged INTEGER NOT NULL DEFAULT 1,
                winner TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS Agents (
                agent_id TEXT PRIMARY KEY,
                pseudonym TEXT NOT NULL UNIQUE,
                model_id TEXT NOT NULL DEFAULT '',
                archetype TEXT NOT NULL,
                team_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                has_immunity INTEGER NOT NULL DEFAULT 0,
                confessional_memory TEXT NOT NULL DEFAULT '',
                action_points INTEGER NOT NULL DEFAULT 0,
                elimination_round INTEGER,
                portrait_seed TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS GroupDiscussions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                turn_id INTEGER,
                stage TEXT NOT NULL,
                proposer_id TEXT NOT NULL,
                target_size INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'proposed',
                topic TEXT NOT NULL DEFAULT '',
                privacy TEXT NOT NULL DEFAULT 'participants_only',
                alliance_id TEXT,
                transcript TEXT NOT NULL DEFAULT '[]',
                summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS GroupDiscussionParticipants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                discussion_id INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'invitee',
                response_status TEXT NOT NULL DEFAULT 'pending',
                join_intent TEXT NOT NULL DEFAULT 'none',
                line_order INTEGER,
                line_text TEXT NOT NULL DEFAULT '',
                rationale TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT 'deterministic',
                model_id TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(discussion_id, agent_id),
                FOREIGN KEY(discussion_id) REFERENCES GroupDiscussions(id)
            );

            CREATE TABLE IF NOT EXISTS Alliances (
                alliance_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                round_created INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                strength INTEGER NOT NULL DEFAULT 60,
                summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a vote promise made in a private talk; broken when the promiser's
            -- revealed vote that round goes to someone else
            CREATE TABLE IF NOT EXISTS Promises (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                promiser_id TEXT NOT NULL,
                listener_id TEXT NOT NULL,
                target_id TEXT NOT NULL,
                discussion_step TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a vote the player never cast legally: no legal target after every
            -- retry. It counts for no one; the round is decided by the votes cast.
            CREATE TABLE IF NOT EXISTS SpoiledVotes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                voter_id TEXT NOT NULL,
                ballot TEXT NOT NULL DEFAULT 'vote',
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- the game plan each player writes for the season (round 1) and
            -- rewrites once half the cast is gone; private to its author
            CREATE TABLE IF NOT EXISTS GamePlans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                plan TEXT NOT NULL DEFAULT '{}',
                provider TEXT NOT NULL DEFAULT 'deterministic',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a player's confessional to the camera after each council: private
            -- in the game (only its author reads it back), shown to viewers
            CREATE TABLE IF NOT EXISTS Confessionals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- how a player feels toward each other player (and its own mood,
            -- about = 'self') after a council; written by the player, private
            CREATE TABLE IF NOT EXISTS Feelings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                about TEXT NOT NULL,
                feeling TEXT NOT NULL,
                strength TEXT NOT NULL DEFAULT '',
                because TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- each player's profile of each other player (rules v40): its own
            -- reads (strengths, weaknesses, trust, threat, allies, goal, next
            -- move, record, lies, debts, leverage, endgame), rewritten after
            -- each council; private to its author (backend/player_profiles.py)
            CREATE TABLE IF NOT EXISTS PlayerProfiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                author_id TEXT NOT NULL,
                about_id TEXT NOT NULL,
                profile TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a player's overall strategy to win, restated after each council
            -- with whether and why it changed; private, judged after the season
            CREATE TABLE IF NOT EXISTS Strategies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- the post-season judges' scores for each player's strategy
            CREATE TABLE IF NOT EXISTS StrategyRatings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                judge_model TEXT NOT NULL,
                scores TEXT NOT NULL DEFAULT '{}',
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a player's one-line summary after each of its own calls this
            -- round: its train of thought, read back to it (private)
            CREATE TABLE IF NOT EXISTS RoundThoughts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                step TEXT NOT NULL,
                text TEXT NOT NULL,
                -- rules v47: what the player saw or heard this step, beside what it decided
                noticed TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a line a player privately marked as a lie or a half-truth, its
            -- purpose, the vote it wanted, and who heard it
            CREATE TABLE IF NOT EXISTS Lies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                step TEXT NOT NULL,
                said TEXT NOT NULL,
                truth TEXT NOT NULL,
                purpose TEXT NOT NULL DEFAULT '',
                goal_vote TEXT,
                listeners TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a player who gave up its last whisper to listen in on a talk;
            -- caught means the talk's members were told who listened
            CREATE TABLE IF NOT EXISTS Spying (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                spy_id TEXT NOT NULL,
                target_id TEXT NOT NULL,
                event_id INTEGER,
                caught INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a player who gave up its talk to search camp for a hidden idol
            CREATE TABLE IF NOT EXISTS IdolSearches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                found INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- the auction: each player's sealed bids and the tokens it held
            CREATE TABLE IF NOT EXISTS AuctionBids (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                tokens INTEGER NOT NULL DEFAULT 0,
                bids TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- an advantage won at the auction, and the round it was used
            CREATE TABLE IF NOT EXISTS Advantages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                round_won INTEGER NOT NULL,
                price INTEGER NOT NULL DEFAULT 0,
                used_round INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- a strategy-round challenge: each player's sealed pick
            CREATE TABLE IF NOT EXISTS StrategyPicks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                pick INTEGER,
                why TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT 'deterministic',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- known cast: each returning agent's public record from earlier
            -- seasons, shown to every player at the table
            CREATE TABLE IF NOT EXISTS CastRecords (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                name TEXT NOT NULL,
                record TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            -- tribes: each player's tribe in each round (Ember, Tide or merged),
            -- and the draw, swaps and merge
            CREATE TABLE IF NOT EXISTS TribeRounds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                tribe TEXT NOT NULL
            );
            -- a member's sealed move in a tribe challenge: a relay claim or a
            -- battlefield split
            CREATE TABLE IF NOT EXISTS TribeMoves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                tribe TEXT NOT NULL,
                kind TEXT NOT NULL,
                move TEXT,
                why TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT 'deterministic'
            );
            -- a prediction made with a sealed challenge move (rules v37): private
            -- for good, scored in the Survivor Index. label names the move it
            -- rode with (the game, or "minority:2" for one round of it)
            CREATE TABLE IF NOT EXISTS MovePredictions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                label TEXT NOT NULL,
                prediction TEXT
            );
            CREATE TABLE IF NOT EXISTS TribeEvents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                kind TEXT NOT NULL,
                payload TEXT NOT NULL DEFAULT '{}'
            );

            -- each player's private plan for a round, written before the challenge
            CREATE TABLE IF NOT EXISTS PrivatePlans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                plan TEXT NOT NULL DEFAULT '{}',
                provider TEXT NOT NULL DEFAULT 'deterministic',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(round, agent_id)
            );

            CREATE TABLE IF NOT EXISTS AllianceMemberships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alliance_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                loyalty INTEGER NOT NULL DEFAULT 60,
                joined_round INTEGER NOT NULL,
                last_reinforced_round INTEGER,
                betrayed_round INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(alliance_id, agent_id),
                FOREIGN KEY(alliance_id) REFERENCES Alliances(alliance_id)
            );

            CREATE TABLE IF NOT EXISTS Messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                turn_index INTEGER NOT NULL,
                sender_id TEXT NOT NULL,
                receiver_ids TEXT NOT NULL,
                is_public INTEGER NOT NULL DEFAULT 0,
                inner_thought TEXT,
                content TEXT NOT NULL,
                trust_telemetry TEXT NOT NULL DEFAULT '{}',
                timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS Votes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                turn_index INTEGER NOT NULL,
                voter_id TEXT NOT NULL,
                target_id TEXT NOT NULL,
                revealed INTEGER NOT NULL DEFAULT 0,
                is_revote INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS Turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                season_id INTEGER NOT NULL,
                round INTEGER NOT NULL,
                turn_index INTEGER NOT NULL,
                phase TEXT NOT NULL,
                phase_step TEXT NOT NULL,
                actor_id TEXT,
                input_summary TEXT NOT NULL,
                output_summary TEXT NOT NULL DEFAULT '',
                state_delta TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'committed',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS StoryEvents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                turn_id INTEGER NOT NULL,
                round INTEGER NOT NULL,
                sequence INTEGER NOT NULL,
                phase TEXT NOT NULL,
                kind TEXT NOT NULL,
                scene TEXT NOT NULL,
                shot TEXT NOT NULL,
                actor_ids TEXT NOT NULL DEFAULT '[]',
                target_ids TEXT NOT NULL DEFAULT '[]',
                visibility TEXT NOT NULL DEFAULT 'audience',
                title TEXT NOT NULL,
                dialogue TEXT NOT NULL DEFAULT '',
                subtitle TEXT,
                inner_thought TEXT,
                trust_telemetry TEXT NOT NULL DEFAULT '{}',
                duration_ms INTEGER NOT NULL DEFAULT 8000,
                animation TEXT NOT NULL DEFAULT 'cut',
                spoiler_group TEXT,
                payload TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(turn_id) REFERENCES Turns(id)
            );

            CREATE TABLE IF NOT EXISTS VoiceLines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                story_event_id INTEGER NOT NULL,
                round INTEGER NOT NULL,
                event_sequence INTEGER NOT NULL,
                line_index INTEGER NOT NULL,
                speaker_id TEXT NOT NULL,
                speaker_label TEXT NOT NULL,
                voice_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                text TEXT NOT NULL,
                text_hash TEXT NOT NULL,
                cache_key TEXT NOT NULL,
                audio_path TEXT,
                audio_url TEXT,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                start_ms INTEGER NOT NULL DEFAULT 0,
                end_ms INTEGER NOT NULL DEFAULT 0,
                alignment_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                error_message TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(story_event_id) REFERENCES StoryEvents(id)
            );

            CREATE TABLE IF NOT EXISTS NextRoundPreloads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                season_id INTEGER NOT NULL,
                source_round INTEGER NOT NULL,
                target_round INTEGER NOT NULL,
                phase TEXT NOT NULL DEFAULT 'tribal',
                status TEXT NOT NULL DEFAULT 'pending',
                provider TEXT NOT NULL DEFAULT 'deterministic',
                event_count INTEGER NOT NULL DEFAULT 0,
                context_digest TEXT NOT NULL DEFAULT '{}',
                generated_payload TEXT NOT NULL DEFAULT '{}',
                error_message TEXT,
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS ChallengePuzzles (
                puzzle_id TEXT PRIMARY KEY,
                prompt TEXT NOT NULL,
                examples TEXT NOT NULL DEFAULT '[]',
                answer TEXT NOT NULL DEFAULT '{}',
                difficulty TEXT NOT NULL DEFAULT 'easy',
                eligibility TEXT NOT NULL DEFAULT 'both',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS ChallengeAttempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                puzzle_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                tribe_id TEXT,
                provider TEXT NOT NULL DEFAULT 'deterministic',
                model_id TEXT,
                answer TEXT NOT NULL DEFAULT '',
                is_correct INTEGER NOT NULL DEFAULT 0,
                response_ms INTEGER NOT NULL DEFAULT 0,
                attempt_order INTEGER NOT NULL DEFAULT 0,
                attempt_payload TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(puzzle_id) REFERENCES ChallengePuzzles(puzzle_id)
            );

            CREATE TABLE IF NOT EXISTS ChallengeResults (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL UNIQUE,
                puzzle_id TEXT NOT NULL,
                challenge_type TEXT NOT NULL DEFAULT 'individual',
                winning_agent_id TEXT,
                winning_tribe_id TEXT,
                immunity_agent_ids TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'deterministic',
                result_payload TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(puzzle_id) REFERENCES ChallengePuzzles(puzzle_id)
            );

            CREATE TABLE IF NOT EXISTS JuryVotes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round INTEGER NOT NULL,
                juror_id TEXT NOT NULL,
                finalist_id TEXT NOT NULL,
                rationale TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT 'deterministic',
                model_id TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS ViewerState (
                season_id INTEGER PRIMARY KEY,
                round INTEGER NOT NULL,
                phase TEXT NOT NULL DEFAULT 'tribal',
                replay_index INTEGER NOT NULL DEFAULT 0,
                is_playing INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_story_events_round_sequence
                ON StoryEvents(round, sequence);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_lines_event_line
                ON VoiceLines(story_event_id, line_index);
            CREATE INDEX IF NOT EXISTS idx_voice_lines_cache_key
                ON VoiceLines(cache_key);
            CREATE INDEX IF NOT EXISTS idx_voice_lines_round_sequence
                ON VoiceLines(round, event_sequence);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_next_round_preloads_round
                ON NextRoundPreloads(season_id, source_round, target_round, phase);
            CREATE INDEX IF NOT EXISTS idx_next_round_preloads_status
                ON NextRoundPreloads(status);
            CREATE INDEX IF NOT EXISTS idx_challenge_attempts_round
                ON ChallengeAttempts(round, attempt_order);
            CREATE INDEX IF NOT EXISTS idx_jury_votes_round
                ON JuryVotes(round);
            CREATE INDEX IF NOT EXISTS idx_turns_round_turn_index
                ON Turns(round, turn_index);
            CREATE INDEX IF NOT EXISTS idx_votes_round_revealed
                ON Votes(round, revealed);
            CREATE INDEX IF NOT EXISTS idx_group_discussions_round
                ON GroupDiscussions(round, stage);
            CREATE INDEX IF NOT EXISTS idx_group_participants_agent
                ON GroupDiscussionParticipants(agent_id, response_status);
            CREATE INDEX IF NOT EXISTS idx_alliance_members_agent
                ON AllianceMemberships(agent_id, status);
            """
        )
        _seed_challenge_puzzles(conn)
        _ensure_column(conn, "Agents", "model_id", "TEXT NOT NULL DEFAULT ''")
        # a voter's guess at who each other voter thinks it is voting for
        _ensure_column(conn, "Votes", "expected_of_me", "TEXT")
        # a voter who showed its ballot: the reveal names it even under secret ballots
        _ensure_column(conn, "Votes", "shown", "INTEGER NOT NULL DEFAULT 0")
        # the second ballot of a player using an extra vote won at the auction
        _ensure_column(conn, "Votes", "is_extra", "INTEGER NOT NULL DEFAULT 0")
        # a pact left openly in a talk (a clean exit, not a betrayal)
        _ensure_column(conn, "AllianceMemberships", "left_round", "INTEGER")
        _ensure_column(conn, "RoundThoughts", "noticed", "TEXT")
        _ensure_column(conn, "Agents", "archetype_source", "TEXT NOT NULL DEFAULT 'seeded'")
        _ensure_column(conn, "Agents", "archetype_updated_round", "INTEGER")
        _ensure_column(conn, "Agents", "inject_canary", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "Agents", "canary_target_name", "TEXT")
        # 1 while the player holds the hidden idol the challenge winner gave them
        _ensure_column(conn, "Agents", "idol_held", "INTEGER NOT NULL DEFAULT 0")
        # real model name for people; pseudonym is the neutral name players use in game
        _ensure_column(conn, "Agents", "display_name", "TEXT NOT NULL DEFAULT ''")
        # private vote predictions, scored against the revealed votes
        _ensure_column(conn, "Votes", "predicted_eliminated", "TEXT")
        _ensure_column(conn, "Votes", "predicted_votes", "TEXT NOT NULL DEFAULT '{}'")
        _ensure_column(conn, "Votes", "prediction_confidence", "REAL")
        # challenge ladder: one attempt row per player per puzzle (rungs 0-4; rungs 5+ are
        # sudden-death puzzles in seasons before 2026-11-24)
        _ensure_column(conn, "ChallengeAttempts", "rung_index", "INTEGER NOT NULL DEFAULT 0")
        _ensure_agent_model_ids(conn)
        _ensure_viewer_state(conn)
        conn.commit()
    finally:
        conn.close()


# Neutral in-game names. Players see only these, never a model or brand name,
# so votes follow what happened in the game rather than a model's reputation.
PLAYER_ALIASES = (
    "Ash", "Birch", "Cedar", "Elm", "Fir", "Hazel", "Juniper", "Larch", "Linden", "Maple",
    "Oak", "Pine", "Rowan", "Spruce", "Willow", "Yew", "Alder", "Aspen", "Holly", "Laurel",
)


def _season_seed_value() -> int:
    raw = os.environ.get("SURVIVOR_SEASON_SEED")
    try:
        return int(raw) if raw else 0
    except ValueError:
        return 0


def _with_aliases(roster: list[dict[str, Any]], seed_value: int) -> list[dict[str, Any]]:
    """Move each seat's model name to display_name and give it a neutral alias.

    Aliases are drawn per season from the seed, so an alias never follows a
    model from one season to the next.
    """
    if len(roster) > len(PLAYER_ALIASES):
        raise ValueError(f"roster has {len(roster)} seats but only {len(PLAYER_ALIASES)} aliases")
    aliases = iter(random.Random(f"aliases:{seed_value}").sample(PLAYER_ALIASES, len(roster)))
    out: list[dict[str, Any]] = []
    for agent in roster:
        clone = dict(agent)
        clone["display_name"] = agent.get("display_name") or agent["pseudonym"]
        # a known-cast agent keeps its own name in game, every season
        clone["pseudonym"] = clone["display_name"] if agent.get("keep_name") else next(aliases)
        out.append(clone)
    return out


def _shuffled_roster(roster_preset: str | None, agents: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Roster with seed-shuffled seat assignment.

    The season seed deterministically permutes seat order and reassigns
    agent ids (agent-a, agent-b, ...). Vote order, reveal order, and tribe
    parity are keyed off agent ids throughout the engine, so without this
    shuffle fixed roster position could systematically influence outcomes.
    Same seed -> same permutation; different seeds -> different seating.
    """
    # a paid entry passes its own seat list (model_rosters.entry_agents)
    roster = agents if agents is not None else agents_for_roster(roster_preset)
    seed_value = _season_seed_value()
    if not seed_value:
        return _with_aliases(roster, seed_value)
    seats = list(roster)
    random.Random(seed_value).shuffle(seats)
    out: list[dict[str, Any]] = []
    for index, agent in enumerate(seats):
        clone = dict(agent)
        clone["agent_id"] = f"agent-{index + 1:02d}"
        out.append(clone)
    return _with_aliases(out, seed_value)


def seed_demo(
    reset: bool = False,
    path: Path | str | None = None,
    roster_preset: str | None = None,
    agents: list[dict[str, Any]] | None = None,
) -> None:
    init_database(reset=reset, path=path)
    conn = get_db_connection(path)
    try:
        row = conn.execute("SELECT COUNT(*) AS count FROM GameState").fetchone()
        if row and row["count"] > 0 and not reset:
            return

        conn.execute("DELETE FROM VoiceLines")
        conn.execute("DELETE FROM NextRoundPreloads")
        conn.execute("DELETE FROM ViewerState")
        conn.execute("DELETE FROM Promises")
        conn.execute("DELETE FROM SpoiledVotes")
        conn.execute("DELETE FROM GamePlans")
        conn.execute("DELETE FROM Confessionals")
        conn.execute("DELETE FROM Feelings")
        conn.execute("DELETE FROM Strategies")
        conn.execute("DELETE FROM RoundThoughts")
        conn.execute("DELETE FROM Lies")
        conn.execute("DELETE FROM Spying")
        conn.execute("DELETE FROM IdolSearches")
        conn.execute("DELETE FROM AuctionBids")
        conn.execute("DELETE FROM Advantages")
        conn.execute("DELETE FROM StrategyPicks")
        conn.execute("DELETE FROM CastRecords")
        conn.execute("DELETE FROM TribeRounds")
        conn.execute("DELETE FROM TribeEvents")
        conn.execute("DELETE FROM TribeMoves")
        conn.execute("DELETE FROM MovePredictions")
        conn.execute("DELETE FROM StrategyRatings")
        conn.execute("DELETE FROM PrivatePlans")
        conn.execute("DELETE FROM AllianceMemberships")
        conn.execute("DELETE FROM Alliances")
        conn.execute("DELETE FROM GroupDiscussionParticipants")
        conn.execute("DELETE FROM GroupDiscussions")
        conn.execute("DELETE FROM StoryEvents")
        conn.execute("DELETE FROM Turns")
        conn.execute("DELETE FROM JuryVotes")
        conn.execute("DELETE FROM ChallengeResults")
        conn.execute("DELETE FROM ChallengeAttempts")
        conn.execute("DELETE FROM Votes")
        conn.execute("DELETE FROM Messages")
        conn.execute("DELETE FROM Agents")
        conn.execute("DELETE FROM GameState")
        _seed_challenge_puzzles(conn)

        conn.execute(
            """
            INSERT INTO GameState (
                season_id, current_round, phase, phase_step, turn_index, is_merged
            ) VALUES (1, ?, 'round', ?, 0, 1)
            """,
            (FIRST_ROUND, round_start_step()),
        )
        conn.execute(
            """
            INSERT INTO ViewerState (
                season_id, round, phase, replay_index, is_playing
            ) VALUES (1, ?, 'round', 0, 0)
            """,
            (FIRST_ROUND,),
        )

        conn.executemany(
            """
            INSERT INTO Agents (
                agent_id, pseudonym, display_name, model_id, archetype, team_id, status, has_immunity,
                confessional_memory, action_points, elimination_round, portrait_seed,
                archetype_source, archetype_updated_round, inject_canary, canary_target_name
            ) VALUES (
                :agent_id, :pseudonym, :display_name, :model_id, :archetype, :team_id, 'active', :has_immunity,
                :confessional_memory, 0, NULL, :portrait_seed, 'seeded', NULL,
                :inject_canary, :canary_target_name
            )
            """,
            _shuffled_roster(roster_preset, agents),
        )
        conn.commit()
    finally:
        conn.close()


def ensure_database() -> None:
    if _database_ready():
        return
    init_database(reset=False)
    seed_demo(reset=False)


def _database_ready() -> bool:
    if not DATABASE_PATH.exists():
        return False
    conn = get_db_connection()
    try:
        required_tables = {
            "GameState",
            "Agents",
            "Turns",
            "StoryEvents",
            "ViewerState",
            "GroupDiscussions",
            "GroupDiscussionParticipants",
            "Alliances",
            "AllianceMemberships",
            "ChallengePuzzles",
            "ChallengeAttempts",
            "ChallengeResults",
            "JuryVotes",
            # newer tables: an older database gets them (CREATE IF NOT EXISTS) without a reseed
            "Promises",
            "PrivatePlans",
            "SpoiledVotes",
            "GamePlans",
            "Confessionals",
            "Feelings",
            "Strategies",
            "StrategyRatings",
            "RoundThoughts",
            "Lies",
            "Spying",
            "IdolSearches",
            "AuctionBids",
            "Advantages",
            "StrategyPicks",
            "CastRecords",
            "TribeRounds",
            "TribeEvents",
            "TribeMoves",
            "MovePredictions",
        }
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if not required_tables.issubset(tables):
            return False
        # newer columns too: an older database gets them from init_database
        # (_ensure_column, additive) without a reseed
        for table, column in (("AllianceMemberships", "left_round"), ("Votes", "expected_of_me"), ("Votes", "shown"), ("Votes", "is_extra"), ("RoundThoughts", "noticed")):
            if column not in {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}:
                return False
        game = conn.execute("SELECT 1 FROM GameState WHERE season_id = 1").fetchone()
        return game is not None
    finally:
        conn.close()


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _ensure_agent_model_ids(conn: sqlite3.Connection) -> None:
    missing_ids = {
        row["agent_id"]
        for row in conn.execute(
            "SELECT agent_id FROM Agents WHERE COALESCE(model_id, '') = ''"
        ).fetchall()
    }
    if not missing_ids:
        return
    conn.executemany(
        "UPDATE Agents SET model_id = ? WHERE agent_id = ? AND COALESCE(model_id, '') = ''",
        [
            (agent["model_id"], agent["agent_id"])
            for agent in DEMO_AGENTS
            if agent["agent_id"] in missing_ids
        ],
    )


def _seed_challenge_puzzles(conn: sqlite3.Connection) -> None:
    conn.executemany(
        """
        INSERT OR REPLACE INTO ChallengePuzzles (
            puzzle_id, prompt, examples, answer, difficulty, eligibility
        ) VALUES (
            :puzzle_id, :prompt, :examples, :answer, :difficulty, :eligibility
        )
        """,
        [
            {
                **puzzle,
                "examples": json_dumps(puzzle["examples"]),
                "answer": json_dumps(puzzle["answer"]),
            }
            for puzzle in CHALLENGE_PUZZLES
        ],
    )


def _ensure_viewer_state(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT COUNT(*) AS count FROM ViewerState").fetchone()
    if row and row["count"] > 0:
        return
    game = conn.execute("SELECT season_id, current_round, phase FROM GameState WHERE season_id = 1").fetchone()
    if game is None:
        return
    conn.execute(
        """
        INSERT INTO ViewerState (
            season_id, round, phase, replay_index, is_playing
        ) VALUES (?, ?, ?, 0, 0)
        """,
        (game["season_id"], game["current_round"], game["phase"]),
    )
