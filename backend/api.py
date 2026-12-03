from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.staticfiles import NotModifiedResponse
from pydantic import BaseModel, Field

from .arena import (
    get_room,
    get_season_manifest,
    list_broadcast_events,
    list_rooms,
    lock_human_entry,
    resolve_season,
    seed_arena_demo,
    start_room,
    vote_to_start,
)
from .auth import require_operator
from . import prompt_log
from .database import ensure_database, seed_demo
from .live_season import current_status as live_season_status
from .live_season import latest_report as live_latest_report
from .live_season import run_live_season
from .frontier_roster import (
    FrontierRosterError,
    fetch_openrouter_models,
    load_frontier_snapshot,
    save_frontier_snapshot,
    select_frontier_roster,
    snapshot_is_fresh,
    verify_roster_against_catalog,
)
from .public_view import public_payload
from .llm_config import PROVIDER_OLLAMA, PROVIDER_ZAI, get_llm_settings, redact_secrets as redact_llm_secrets
from .model_rosters import list_model_rosters
from .round_preloader import get_next_round_preload_status, run_next_round_preload, start_next_round_preload
from .turn_controller import (
    advance_turn,
    auto_run,
    auto_run_to_end,
    get_episode,
    get_game_summary,
    get_state,
    list_story_events,
    start_next_round,
)
from .viewer_state import get_viewer_state, update_viewer_state
from .voice_config import VoiceConfigurationError, redact_secrets
from .voice_service import MEDIA_ROOT, build_episode_voice, get_voice_status


class AutoRunRequest(BaseModel):
    max_turns: int = Field(default=25, ge=1, le=100)


class AutoRunToEndRequest(BaseModel):
    max_rounds: int = Field(default=8, ge=1, le=20)
    max_turns: int = Field(default=250, ge=1, le=2000)
    max_live_calls: int = Field(default=200, ge=0, le=1000)
    max_estimated_cost_cents: float = Field(default=200.0, ge=0, le=10000)


class ResetRequest(BaseModel):
    roster_preset: str | None = None


class LiveSeasonRequest(BaseModel):
    roster: str = Field(default="frontier_live_8", pattern="^(frontier_live_8|cheap_recent_openrouter|lab_mix_openrouter)$")
    season_seed: int | None = Field(default=None, ge=0, le=10_000_000)
    max_cost_cents: float | None = Field(default=None, ge=0, le=2500)
    max_live_calls: int | None = Field(default=None, ge=0, le=2500)


class LLMSettingsRequest(BaseModel):
    provider: str = Field(pattern="^(openrouter|ollama|zai)$")


class ArenaEntryRequest(BaseModel):
    wallet_address: str
    character_name: str
    model_id: str
    soul_md: str
    avatar_seed: str | None = None
    payout_address: str | None = None


class ArenaStartVoteRequest(BaseModel):
    wallet_address: str


class ArenaResolveRequest(BaseModel):
    winner_entry_id: str | None = None


class ViewerStateRequest(BaseModel):
    replay_index: int | None = Field(default=None, ge=0)
    is_playing: bool | None = None
    round_number: int | None = Field(default=None, ge=1)
    phase: str | None = None


APP_ROOT = Path(__file__).resolve().parent.parent
# season directory names are "<timestamp>-<roster>"; reject anything that could leave SEASONS_DIR
_SEASON_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
FRONTEND_DIST = Path(os.environ.get("FRONTEND_DIST", APP_ROOT / "frontend" / "out"))

app = FastAPI(title="Agent Survivor Turn API")
app.mount("/media/voice", StaticFiles(directory=str(MEDIA_ROOT), check_dir=False), name="voice-media")
PAGE_CACHE_CONTROL = "no-cache"
ROOT_FILE_CACHE_CONTROL = "public, max-age=3600"
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"


class ImmutableStaticFiles(StaticFiles):
    """Next.js /_next files: every name carries a content hash or the build id,
    so a new build gets new URLs and old ones never change."""

    def file_response(self, full_path, stat_result, scope, status_code: int = 200) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if response.status_code == 200:
            response.headers["Cache-Control"] = IMMUTABLE_CACHE_CONTROL
        return response


app.mount("/_next", ImmutableStaticFiles(directory=str(FRONTEND_DIST / "_next"), check_dir=False), name="next-static")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# The site's one public address (since 2026-11-30). Every kurult.ai name that reaches
# this app (agentsurvivor.kurult.ai, and llmsurvivor.kurult.ai before it) and the www
# name get a permanent redirect to the same path here, so links already shared keep working.
PUBLIC_HOST = "agentsurvivor.com"
_FORMER_HOSTS = ("www.agentsurvivor.com",)
# Stripe does not follow redirects, so its webhook is answered on any host. The
# Twilio toll-free verification (HH0ba1906cb2704d30cdb606958c5ad2b0, filed 2026-11-30)
# names https://agentsurvivor.kurult.ai/twilio-optin.png as its opt-in image, so
# that file is served at the exact address carrier reviewers were given.
_NO_REDIRECT = ("/api/entries/stripe-webhook", "/api/mail/resend-webhook", "/health", "/twilio-optin.png")


@app.middleware("http")
async def _redirect_to_public_host(request: Request, call_next):
    host = (request.headers.get("host") or "").split(":", 1)[0].lower()
    former = host.endswith(".kurult.ai") or host in _FORMER_HOSTS
    if former and request.url.path not in _NO_REDIRECT:
        target = f"https://{PUBLIC_HOST}{request.url.path}"
        if request.url.query:
            target += f"?{request.url.query}"
        return Response(status_code=301, headers={"Location": target, "Cache-Control": "public, max-age=86400"})
    return await call_next(request)


@app.on_event("startup")
def startup() -> None:
    ensure_database()
    # paid entries run one at a time when no season is playing (backend/entry_queue.py)
    from .entry_queue import start_dispatcher

    start_dispatcher()
    # a season on air is released one round a day (backend/airing_clock.py); only where SURVIVOR_AIRING=1
    from .airing_clock import start_clock

    start_clock()


@app.get("/health")
def health() -> dict[str, str]:
    ensure_database()
    return {"status": "ok"}


@app.get("/api/llm/settings")
def api_llm_settings() -> dict:
    return get_llm_settings().__dict__


@app.post("/api/llm/settings")
def api_llm_settings_update(request: LLMSettingsRequest, _: None = Depends(require_operator)) -> dict:
    os.environ["LLM_PROVIDER"] = request.provider
    if request.provider == PROVIDER_OLLAMA:
        seed_demo(reset=True, roster_preset="local_ollama")
    if request.provider == PROVIDER_ZAI:
        seed_demo(reset=True, roster_preset="zai_glm")
    return get_llm_settings().__dict__


@app.get("/api/state")
def api_state(view: str | None = None) -> dict:
    payload = get_state()
    return public_payload(payload) if view == "public" else payload


@app.get("/api/game/summary")
def api_game_summary() -> dict:
    return get_game_summary()


@app.post("/api/live-season/run")
def api_live_season_run(request: LiveSeasonRequest, _: None = Depends(require_operator)) -> dict:
    """Operator-only. Runs a full live OpenRouter season under hard caps."""
    return run_live_season(
        roster=request.roster,
        season_seed=request.season_seed,
        max_cost_cents=request.max_cost_cents,
        max_live_calls=request.max_live_calls,
    )


# shared with the paid-entry dispatcher, so the two can never start seasons at once
from .season_launch import LAUNCH_LOCK as _launch_lock  # noqa: E402


def _runner_flag() -> dict | None:
    from .live_season import SEASONS_DIR

    try:
        return json.loads((Path(SEASONS_DIR) / "runner_status.json").read_text())
    except Exception:
        return None


def _detached_runner_alive() -> bool:
    """True while scripts/run_public_season.py is running. Seasons can run
    long, so never expire on time alone: the process itself must be alive."""
    flag = _runner_flag()
    if not flag or flag.get("status") != "running":
        return False
    try:
        # this checkout's runner only (its full path), so a run from another checkout never blocks it
        runner = str(APP_ROOT / "scripts" / "run_public_season.py")
        return subprocess.run(["pgrep", "-f", runner], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return True  # can't tell; trust the flag


def _paused_season() -> dict | None:
    """A season that stopped before its end and is waiting to resume (backend/season_run.py)."""
    from . import season_run
    from .live_season import SEASONS_DIR

    for folder, record in season_run.active(Path(SEASONS_DIR)):
        if record.get("status") in ("waiting", "held"):
            return {"season": folder.name, "status": record.get("status"), "resume_after": record.get("resume_after")}
    return None


def _key_season(key: str | None) -> Path | None:
    """The newest unlisted season this key opens (the one a visitor started with the button)."""
    from . import season_visibility
    from .live_season import SEASONS_DIR

    key = _link_key(key)
    if not key or not Path(SEASONS_DIR).exists():
        return None
    for folder in sorted((p for p in Path(SEASONS_DIR).iterdir() if p.is_dir()), reverse=True):
        if (folder / "season.db").exists() and season_visibility.link_key(folder) and season_visibility.can_view(folder, key):
            return folder
    return None


def _someone_elses_season(key: str | None) -> bool:
    """A season is playing that this visitor may not see (another visitor's, a paid entry's)."""
    from . import season_run, season_visibility
    from .live_season import SEASONS_DIR

    return any(not season_visibility.can_view(folder, _link_key(key)) for folder, _ in season_run.active(Path(SEASONS_DIR)))


@app.get("/api/live-season/status")
def api_live_season_status(k: str | None = None) -> dict:
    """Status works across processes: the public runner is detached, so prefer
    its flag file, then fall back to the in-process operator run. A season
    paused between runs (an outage, a restart) still counts as running."""
    flag = _runner_flag()
    if _detached_runner_alive():
        return {"status": "running", "started_at": (flag or {}).get("started_at"), "report": None, "private": _someone_elses_season(k)}
    paused = _paused_season()
    if paused:
        return {"status": "running", "started_at": (flag or {}).get("started_at"), "report": None, "paused": paused, "private": _someone_elses_season(k)}
    inproc = live_season_status()
    if inproc.get("status") == "running":
        return inproc
    if flag and flag.get("status") == "done":
        mine = _key_season(k)
        report = flag.get("report")
        if mine is not None and isinstance(report, dict) and _scorecard_season(report) == mine:
            # the visitor who started this season, with its key: the result and the private link to its report
            return {"status": "done", "started_at": None, "report": {**_public_scorecard(report), "report_url": f"/report/{mine.name}?k={_link_key(k)}"}}
        return {"status": "done", "started_at": None, "report": _public_scorecard(_listed_report(report))}
    return {**inproc, "report": _public_scorecard(_listed_report(inproc.get("report")))} if isinstance(inproc, dict) and inproc.get("report") else inproc


def _listed_report(report: Any) -> Any:
    """A finished season's scorecard, only when anyone may see that season. The
    runner's flag keeps the last scorecard whatever the season's visibility; an
    unlisted season's result (a paid entry's, one waiting to air) must not reach
    every open home page through it."""
    if not isinstance(report, dict) or not report.get("ok"):
        return report
    from . import airing, season_visibility

    folder = _scorecard_season(report)
    if folder is None or not season_visibility.listed(folder) or airing.record(folder.name):
        return None
    return report


def _scorecard_season(report: dict) -> Path | None:
    """The season folder a scorecard belongs to. Its report_url names the folder; its
    season_id is only the start time, which the folder name begins with."""
    from .live_season import SEASONS_DIR

    base = Path(SEASONS_DIR)
    name = str(report.get("report_url") or "").split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    if name and _SEASON_ID.fullmatch(name) and (base / name / "season.db").exists():
        return base / name
    stamp = str(report.get("season_id") or "")
    if stamp and _SEASON_ID.fullmatch(stamp) and base.is_dir():
        for folder in sorted(p for p in base.iterdir() if p.is_dir() and (p.name == stamp or p.name.startswith(stamp + "-"))):
            if (folder / "season.db").exists():
                return folder
    return None


def _public_scorecard(report: Any) -> Any:
    """A scorecard for the public: no file paths, no entry id."""
    if not isinstance(report, dict):
        return report
    out = {k: v for k, v in report.items() if k != "db"}
    if isinstance(out.get("entry"), dict):
        out["entry"] = {k: v for k, v in out["entry"].items() if k != "entry_id"}
    return out


@app.post("/api/live-season/public-run")
def api_live_season_public_run(payload: dict | None = Body(default=None)) -> dict:
    """Public live OpenRouter season under hard budget gates.

    Anyone can click. The runner enforces the per-run cost cap in
    public_gate.PUBLIC_RUN_MAX_COST_CENTS; there is no daily cap. One season
    runs at a time. Runs public_gate.PUBLIC_ROSTER (lab_mix_openrouter, one model per lab).

    Visitors' own OpenRouter keys are not accepted (Danny, 2026-12-01: "remove
    the option to use your own openrouter key"); a body that carries one is refused,
    so a page loaded before the change cannot start a season it thinks is on its key.
    """
    from .live_season import current_status

    if (payload or {}).get("openrouter_key"):
        raise HTTPException(status_code=400, detail="seasons run on our key only; own OpenRouter keys are no longer accepted")

    runner = APP_ROOT / "scripts" / "run_public_season.py"
    seasons_dir = APP_ROOT / "artifacts" / "seasons"
    seasons_dir.mkdir(parents=True, exist_ok=True)
    child_env = dict(os.environ)
    # the season is private to whoever started it: the runner makes it unlisted under this key,
    # and only a request that carries the key sees its feed, result and report
    import secrets

    run_key = secrets.token_urlsafe(18)
    child_env["SURVIVOR_SEASON_KEY"] = run_key

    # One season at a time. The runner is a detached process, so the check must
    # look at the runner itself; the lock closes the gap between check and launch.
    from . import entries_store

    with _launch_lock:
        from . import season_run

        from .live_season import SEASONS_DIR as _seasons

        if _detached_runner_alive() or current_status().get("status") == "running" or season_run.active(Path(_seasons)):
            raise HTTPException(status_code=409, detail="a season is already running, check status")
        from .entry_queue import startable

        # only entries the dispatcher can actually start hold the button back
        if startable() or entries_store.with_status("running"):
            raise HTTPException(status_code=409, detail="paid entries are waiting to play; try again after them")
        (seasons_dir / "runner_status.json").write_text(json.dumps({"status": "running", "started_at": time.time()}))
        # detached so API restarts can't kill it; it writes its report and
        # status into the seasons dir when done
        with open(seasons_dir / "runner.log", "ab") as log_file:
            subprocess.Popen(
                [sys.executable, str(runner)],
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=child_env,
            )
    return {"ok": True, "started": True, "message": "season launched, poll /api/live-season/status", "key": run_key}


@app.get("/api/live-season/feed")
def api_live_season_feed(after: int = 0, season: str | None = None, k: str | None = None, request: Request = None):  # type: ignore[assignment]
    """Public: live event feed for the running (or just-finished) season.

    Reads the newest season db read-only. `after` is the last event id the
    client has seen; only newer events are returned. Visibility filter:
    audience-only, so no private strategy leaks.
    """
    import sqlite3
    from pathlib import Path
    from . import season_visibility
    from .live_season import SEASONS_DIR

    if season is not None:
        cand = Path(SEASONS_DIR) / season
        season_dir = cand if _SEASON_ID.fullmatch(season) and (cand / "season.db").exists() and season_visibility.can_view(cand, _link_key(k)) else None
    elif _key_season(k) is not None:
        season_dir = _key_season(k)  # the season this visitor started with the button
    else:
        # the newest season anyone may see: an unlisted entry's season is never the live default
        dirs = sorted((p for p in Path(SEASONS_DIR).iterdir() if p.is_dir()), reverse=True) if Path(SEASONS_DIR).exists() else []
        season_dir = next((p for p in dirs if season_visibility.listed(p)), None)
    if season_dir is None or not (season_dir / "season.db").exists():
        return {"ok": True, "season_id": None, "running": False, "events": []}
    if _needs_email(season_dir.name, request):
        return _gate_answer(season_dir.name)
    db = season_dir / "season.db"
    events = []
    state = {}
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        players = []
        rows = conn.execute(
            """
            SELECT id, round, kind, title, dialogue, subtitle, visibility, created_at
            FROM StoryEvents
            WHERE id > ? AND visibility = 'audience'
            ORDER BY id DESC
            LIMIT 200
            """,
            (after,),
        ).fetchall()
        for r in reversed(rows):
            events.append(
                {
                    "id": r["id"],
                    "round": r["round"],
                    "kind": r["kind"],
                    "title": r["title"],
                    "dialogue": (r["dialogue"] or "")[:500],
                    "subtitle": r["subtitle"],
                    "created_at": r["created_at"],
                }
            )
        gs = conn.execute(
            "SELECT current_round, phase_step, turn_index FROM GameState WHERE season_id = 1"
        ).fetchone()
        if gs:
            state = {
                "current_round": gs["current_round"],
                "phase_step": gs["phase_step"],
                "turn_index": gs["turn_index"],
            }
        active = conn.execute(
            "SELECT * FROM Agents WHERE status = 'active' ORDER BY agent_id"
        ).fetchall()
        for r in active:
            # event text uses the in-game alias; people also need the real model name
            display_name = r["display_name"] if "display_name" in r.keys() and r["display_name"] else None
            players.append(
                {
                    "agent_id": r["agent_id"],
                    "name": display_name or r["pseudonym"],
                    "alias": r["pseudonym"] if display_name else None,
                    "model": r["model_id"],
                }
            )
        conn.close()
    except Exception:
        pass
    from .live_season import current_status

    running = current_status().get("status") == "running" or _detached_runner_alive()
    return {
        "ok": True,
        "season_id": season_dir.name,
        "running": running,
        "state": state,
        "players": players,
        "events": events,
    }


@app.get("/api/live-season/history")
def api_live_season_history() -> dict:
    """Public: every recorded live season, freshest first, rescored to current index."""
    from pathlib import Path
    from . import season_visibility
    from .live_season import SEASONS_DIR
    from .benchmark_scoring import score_season
    from .season_report import airing_facts

    out = []
    for season_dir in sorted(Path(SEASONS_DIR).iterdir(), reverse=True):
        db = season_dir / "season.db"
        if not db.exists() or not season_visibility.listed(season_dir):
            continue  # an unlisted or withdrawn season is never listed
        try:
            # sqlite3's context manager commits but does not close; close explicitly
            # or every request leaks one file handle per season
            with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
                events = conn.execute("SELECT COUNT(*) FROM StoryEvents").fetchone()[0]
            if events == 0:
                continue  # failed smoke attempt, not a real season
            card = score_season(db)
            billed = prompt_log.totals(season_dir)
            report = {}
            report_path = season_dir / "scorecard.json"
            if report_path.exists():
                try:
                    report = json.loads(report_path.read_text())
                except Exception:
                    report = {}
            out.append(
                {
                    "season_id": season_dir.name,
                    "recorded_at": report.get("generated_at"),
                    "roster": report.get("roster"),
                    "season_seed": report.get("season_seed"),
                    "elapsed_s": report.get("elapsed_s"),
                    # the prompt log's calls and bill, as on the season's report;
                    # the runner's estimates only for a season without a log
                    "cost_cents": round(billed["billed_usd"] * 100, 2) if billed else (report.get("caps") or {}).get("estimated_cost_cents"),
                    "live_calls": billed["calls"] if billed else (report.get("caps") or {}).get("estimated_live_calls"),
                    "cost_basis": "billed" if billed else "estimated",
                    "cap_reached": (report.get("caps") or {}).get("cap_reached"),
                    # where it broke off, never why: an operator's stop note is internal
                    # (the note of the 2026-11-30 stop named bots and was served here)
                    "interrupted": (
                        {k: report["interrupted"].get(k) for k in ("step", "model_id")}
                        if isinstance(report.get("interrupted"), dict)
                        else None
                    ),
                    "ended_as": report.get("ended_as"),
                    # a season released one round a day: which day it is on (backend/airing.py)
                    "airing": airing_facts(season_dir),
                    "index_version": card.get("index_version"),
                    "game": card.get("game"),
                    "rows": card.get("rows"),
                }
            )
        except Exception as exc:
            out.append({"season_id": season_dir.name, "error": str(exc)})
    return {"ok": True, "seasons": out}


@app.get("/api/live-season/narrative/{season_id}")
def api_live_season_narrative(season_id: str, k: str | None = None, request: Request = None):  # type: ignore[assignment]
    """Public: per-round written narrative for one season, from recorded events."""
    from . import live_season, season_visibility
    from .season_narrative import season_narrative

    if not _SEASON_ID.fullmatch(season_id):
        return {"ok": False, "error": "season not found"}
    season_dir = Path(live_season.SEASONS_DIR) / season_id
    if season_dir.exists() and not season_visibility.can_view(season_dir, _link_key(k)):
        return {"ok": False, "error": "season not found"}
    if season_dir.exists() and _needs_email(season_id, request):
        return _gate_answer(season_id)
    try:
        return season_narrative(season_id)
    except FileNotFoundError:
        return {"ok": False, "error": "season not found"}


@app.get("/api/methodology")
def api_methodology() -> dict:
    """Public: the facts the Methodology page prints, read from the running code
    (rules text, switches, reply fields, limits, score weights, rules version)."""
    from .methodology import facts

    return facts()


@app.get("/api/methodology/prompt/{family}")
def api_methodology_prompt(family: str) -> dict:
    """Public: one real prompt and reply of a kind of step, from the reference season's log."""
    from .methodology import prompt_example

    if not re.fullmatch(r"[a-z_]{1,32}", family):
        raise HTTPException(status_code=404, detail="Not Found")
    example = prompt_example(family)
    if example is None:
        raise HTTPException(status_code=404, detail="no recorded example yet")
    return example


# ---------------------------------------------------------------- paid entries
# A buyer picks an OpenRouter model to play one season against the house roster
# (docs/plans/2026-11-25-methodology-page-and-agent-entries.md, "Entries").

_quote_hits: dict[str, list[float]] = {}
_quote_day: list[float] = []
QUOTES_PER_10_MIN = 6
QUOTES_PER_DAY = 200  # every quote that reaches a model makes one real call


def _client_ip(request: Request) -> str:
    # traffic arrives through cloudflared, which names the visitor here
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "")


def _rate_limited(ip: str) -> bool:
    """Per visitor: at most QUOTES_PER_10_MIN tries in ten minutes. Old entries are dropped as it goes."""
    now = time.time()
    if len(_quote_hits) > 5000:
        for key in [k for k, v in _quote_hits.items() if not v or now - v[-1] >= 600]:
            del _quote_hits[key]
    hits = [t for t in _quote_hits.get(ip, []) if now - t < 600]
    hits.append(now)
    _quote_hits[ip] = hits
    return len(hits) > QUOTES_PER_10_MIN


def _daily_budget_spent() -> bool:
    """One more real model call today? Counted only for requests that pass validation."""
    now = time.time()
    _quote_day[:] = [t for t in _quote_day if now - t < 86400]
    if len(_quote_day) >= QUOTES_PER_DAY:
        return True
    _quote_day.append(now)
    return False


def _site() -> str:
    return (os.environ.get("SURVIVOR_PUBLIC_URL") or "https://agentsurvivor.com").rstrip("/")


@app.get("/api/entries/config")
def api_entries_config() -> dict:
    """Public: whether entries are open, the pricing rule, and the queue."""
    from . import entries_store, entry_payments, entry_pricing

    from .model_rosters import LAB_MIX_OPENROUTER_MODELS

    cfg = entry_payments.config()
    return {
        "players": len(LAB_MIX_OPENROUTER_MODELS),
        "open": bool(cfg) and entries_store.is_open(),
        "mode": cfg["mode"] if cfg else None,
        "floor_cents": entry_pricing.FLOOR_CENTS,
        "multiplier": entry_pricing.MULTIPLIER,
        "cap_share": entry_pricing.CAP_SHARE,
        "queued": len(entries_store.with_status("queued")),
        "running": len(entries_store.with_status("running")),
    }


@app.post("/api/entries/quote")
def api_entries_quote(request: Request, payload: dict = Body(...)) -> dict:
    """Public: the price for entering a model, after a live test call. Rate-limited."""
    from .entry_pricing import QuoteError, quote

    from .model_rosters import EntryError, validate_entry

    if _rate_limited(_client_ip(request)):
        raise HTTPException(status_code=429, detail="too many quotes from here; try again in a few minutes")
    model_id = str(payload.get("model_id") or "")
    try:
        validate_entry({"name": "Quote", "model_id": model_id})
    except EntryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if _daily_budget_spent():
        raise HTTPException(status_code=429, detail="quotes are busy today; try again tomorrow")
    try:
        return {"ok": True, **quote(model_id)}
    except QuoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.post("/api/entries")
def api_entries_create(request: Request, payload: dict = Body(...)) -> dict:
    """Public: start an entry. Prices it again, then returns the Stripe Checkout address."""
    from . import entries_store, entry_payments
    from .entry_pricing import QuoteError, quote
    from .model_rosters import EntryError, validate_entry

    if not entry_payments.enabled() or not entries_store.is_open():
        raise HTTPException(status_code=503, detail="entries are closed right now")
    if _rate_limited(_client_ip(request)):
        raise HTTPException(status_code=429, detail="too many tries from here; try again in a few minutes")
    name = str(payload.get("name") or "").strip()
    model_id = str(payload.get("model_id") or "").strip()
    try:
        validate_entry({"name": name, "model_id": model_id})
    except EntryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if _daily_budget_spent():
        raise HTTPException(status_code=429, detail="entries are busy today; try again tomorrow")
    try:
        priced = quote(model_id)
    except QuoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    entry = entries_store.create(
        name=name, model_id=model_id, price_cents=priced["price_cents"], cap_cents=priced["cap_cents"],
        estimate=priced["estimate"], ip=_client_ip(request), mode=(entry_payments.config() or {}).get("mode", "test"),
    )
    try:
        session = entry_payments.create_checkout(entry, site=_site())
    except entry_payments.PaymentError as exc:
        print(f"entries: checkout for {entry['entry_id']} failed: {exc}")
        entries_store.move(entry["entry_id"], ("awaiting_payment",), "expired", note="the payment page could not be opened")
        raise HTTPException(status_code=502, detail="the payment page could not be opened; nothing was charged") from None
    entries_store.update(entry["entry_id"], stripe_session_id=session["id"])
    return {"ok": True, "checkout_url": session["url"], "status_url": f"/entry?t={entry['token']}", "price_cents": entry["price_cents"]}


def _fulfil(session: dict) -> None:
    """A paid Checkout Session: queue its entry (safe to call twice).

    Matched by our own reference on the session (metadata, else client_reference_id),
    so a paid session still finds its entry if saving the session id failed."""
    from . import entries_store

    if session.get("payment_status") not in ("paid", "no_payment_required"):
        return
    entry_id = (session.get("metadata") or {}).get("agent_survivor_entry") or session.get("client_reference_id")
    entry = entries_store.get(str(entry_id)) if entry_id else None
    if not entry or entry.get("stripe_session_id") not in (None, session.get("id")):
        return
    entries_store.move(
        entry["entry_id"], ("awaiting_payment", "expired"), "queued",
        paid_at=time.time(), stripe_payment_intent=session.get("payment_intent"), stripe_session_id=session.get("id"),
    )


@app.get("/api/entries/status")
def api_entries_status(t: str = Query(..., min_length=20, max_length=64)) -> dict:
    """Public with the private token: where an entry stands."""
    from . import entries_store, entry_payments

    entry = entries_store.by_token(t)
    if not entry:
        raise HTTPException(status_code=404, detail="no entry with that link")
    if entry["status"] == "awaiting_payment" and entry.get("stripe_session_id"):
        # if the webhook is late, ask Stripe directly
        try:
            session = entry_payments.get_session(entry["stripe_session_id"])
            _fulfil(session)
            if session.get("status") == "expired":
                entries_store.move(entry["entry_id"], ("awaiting_payment",), "expired")
            entry = entries_store.by_token(t) or entry
        except entry_payments.PaymentError:
            pass
    out = {k: entry[k] for k in ("entry_id", "name", "model_id", "status", "price_cents", "season_id", "note", "created_at", "paid_at", "started_at", "finished_at", "refunded_at")}
    out["queue_position"] = entries_store.queue_position(entry["entry_id"])
    out["estimate"] = {k: entry["estimate"].get(k) for k in ("replaced_model_id", "replaced_because")}
    if entry["season_id"]:
        key = _entry_link_key(entry["season_id"])
        q = f"k={key}" if key else ""
        out["links"] = {"report": f"/report/{entry['season_id']}" + (f"?{q}" if q else ""), "watch": f"/watch?season={entry['season_id']}" + (f"&{q}" if q else "")}
        out["visibility"] = _entry_visibility(entry["season_id"])
    return out


def _entry_season_dir(season_id: str) -> Path | None:
    from . import live_season

    if not season_id or not _SEASON_ID.fullmatch(season_id):
        return None
    season_dir = Path(live_season.SEASONS_DIR) / season_id
    return season_dir if (season_dir / "season.db").exists() else None


def _entry_link_key(season_id: str) -> str | None:
    from . import season_visibility

    season_dir = _entry_season_dir(season_id)
    return season_visibility.link_key(season_dir) if season_dir else None


def _entry_visibility(season_id: str) -> str | None:
    from . import season_visibility

    season_dir = _entry_season_dir(season_id)
    return season_visibility.state(season_dir) if season_dir else None


@app.post("/api/entries/visibility")
def api_entries_visibility(payload: dict = Body(...)) -> dict:
    """The buyer, with the entry's private token, makes its season's report public
    (listed, shareable without a key) or unlisted again (link with key only)."""
    from . import entries_store, season_visibility

    token = str((payload or {}).get("t") or "")
    wanted = str((payload or {}).get("state") or "")
    if not 20 <= len(token) <= 64 or wanted not in ("public", "unlisted"):
        raise HTTPException(status_code=400, detail="send t (the entry link token) and state: public or unlisted")
    entry = entries_store.by_token(token)
    season_dir = _entry_season_dir(entry["season_id"]) if entry and entry.get("season_id") else None
    if season_dir is None:
        raise HTTPException(status_code=404, detail="no season for that entry yet")
    if season_visibility.state(season_dir) == "withdrawn":
        raise HTTPException(status_code=409, detail="this season was withdrawn by the operator")
    record = season_visibility.set_state(season_dir, wanted)
    key = season_visibility.link_key(season_dir)
    return {"state": record["state"], "report": f"/report/{season_dir.name}" + (f"?k={key}" if key else "")}


@app.post("/api/entries/stripe-webhook", include_in_schema=False)
async def api_entries_stripe_webhook(request: Request) -> dict:
    """Stripe: payment events for entries. Verified on the raw body; other products' events are ignored."""
    from . import entries_store, entry_payments

    raw = await request.body()
    try:
        event = entry_payments.verify_webhook(raw, request.headers.get("stripe-signature"))
    except entry_payments.PaymentError:
        raise HTTPException(status_code=400, detail="bad signature") from None
    obj = (event.get("data") or {}).get("object") or {}
    if not entry_payments.is_ours(obj) or entries_store.event_handled(str(event.get("id"))):
        return {"ok": True}
    kind = event.get("type")
    # handling is safe to repeat; the event is recorded only after it succeeds, so a
    # failure here returns 500 and Stripe's retry is handled, not dropped
    if kind in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        _fulfil(obj)
    elif kind == "checkout.session.expired":
        entry_id = (obj.get("metadata") or {}).get("agent_survivor_entry")
        if entry_id:
            entries_store.move(str(entry_id), ("awaiting_payment",), "expired")
    entries_store.seen_event(str(event.get("id")), str(kind))
    return {"ok": True}


@app.post("/api/entries/settings")
def api_entries_settings(payload: dict = Body(...), _: None = Depends(require_operator)) -> dict:
    """Operator: {"open": bool} takes entries, {"paused": bool} stops taking and starting them,
    {"allow_test_runs": bool} lets test-mode entries start real seasons (real model fees)."""
    from . import entries_store

    for key in ("open", "paused", "allow_test_runs"):
        if key in payload and not isinstance(payload[key], bool):
            raise HTTPException(status_code=400, detail=f"{key} must be true or false")
    for key in ("open", "paused", "allow_test_runs"):
        if key in payload:
            entries_store.set_setting(key, "1" if payload[key] else "0")
    return {"ok": True, "open": entries_store.is_open(), "paused": entries_store.paused(), "allow_test_runs": entries_store.runs_test_entries()}


@app.post("/api/entries/{entry_id}/cancel")
def api_entries_cancel(entry_id: str, _: None = Depends(require_operator)) -> dict:
    """Operator: cancel an entry that has not started. Refunds it if it was paid."""
    from . import entries_store
    from .entry_queue import refund_now

    entry = entries_store.get(entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="no such entry")
    if entry["status"] == "awaiting_payment":
        entries_store.move(entry_id, ("awaiting_payment",), "expired", note="cancelled")
        return {"ok": True, "status": "expired"}
    if entry["status"] in ("queued", "refunding"):
        return {"ok": True, "status": refund_now(entry, "cancelled before its season")}
    raise HTTPException(status_code=409, detail=f"an entry that is {entry['status']} cannot be cancelled")


@app.get("/api/live-season/budget")
def api_live_season_budget() -> dict:
    from .public_gate import public_budget_status

    return public_budget_status()


@app.get("/api/live-season/scorecard")
def api_live_season_scorecard() -> dict:
    """Public read-only scorecard of the latest live season."""
    report = live_latest_report()
    if not report.get("ok"):
        raise HTTPException(status_code=404, detail=report.get("error") or "no live season recorded")
    # "db" is the season database's absolute path on this host; keep it off the public API
    return {key: value for key, value in report.items() if key != "db"}


@app.get("/api/model-rosters")
def api_model_rosters() -> dict:
    return {"rosters": list_model_rosters()}


@app.get("/api/viewer-state")
def api_viewer_state() -> dict:
    return {"viewer_state": get_viewer_state()}


@app.post("/api/viewer-state")
def api_viewer_state_update(request: ViewerStateRequest, _: None = Depends(require_operator)) -> dict:
    try:
        return {
            "viewer_state": update_viewer_state(
                replay_index=request.replay_index,
                is_playing=request.is_playing,
                round_number=request.round_number,
                phase=request.phase,
            )
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/episode/current")
def api_episode_current(
    round_number: int | None = Query(default=None, alias="round"),
    phase: str | None = None,
    include_audio: bool = False,
    view: str | None = None,
) -> dict:
    payload = get_episode(round_number, phase, include_audio=include_audio)
    return public_payload(payload) if view == "public" else payload


@app.get("/api/story-events")
def api_story_events(
    round_number: int | None = Query(default=None, alias="round"),
    from_sequence: int = 0,
    phase: str | None = None,
    view: str | None = None,
) -> dict:
    payload = {"events": list_story_events(round_number, from_sequence, phase)}
    return public_payload(payload) if view == "public" else payload


@app.get("/api/rounds/preload-next")
def api_next_round_preload_status() -> dict:
    return {"preload": get_next_round_preload_status()}


@app.post("/api/rounds/preload-next")
def api_next_round_preload(background_tasks: BackgroundTasks, _: None = Depends(require_operator)) -> dict:
    try:
        preload = start_next_round_preload(run_inline=False)
        if preload["status"] == "pending":
            background_tasks.add_task(run_next_round_preload, preload["id"])
        return {"preload": preload}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=redact_llm_secrets(exc)) from exc


@app.post("/api/rounds/next")
def api_start_next_round(_: None = Depends(require_operator)) -> dict:
    try:
        return start_next_round()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/turns/advance")
def api_advance_turn(_: None = Depends(require_operator)) -> dict:
    try:
        return advance_turn()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/turns/auto-run")
def api_auto_run(request: AutoRunRequest, _: None = Depends(require_operator)) -> dict:
    try:
        return auto_run(request.max_turns)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/game/auto-run-to-end")
def api_auto_run_to_end(request: AutoRunToEndRequest, _: None = Depends(require_operator)) -> dict:
    try:
        return auto_run_to_end(
            max_rounds=request.max_rounds,
            max_turns=request.max_turns,
            max_live_calls=request.max_live_calls,
            max_estimated_cost_cents=request.max_estimated_cost_cents,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=redact_llm_secrets(exc)) from exc


@app.post("/api/voice/build-episode")
def api_voice_build_episode(
    round_number: int = Query(default=1, alias="round"),
    phase: str = "tribal",
    _: None = Depends(require_operator),
) -> dict:
    try:
        return build_episode_voice(round_number, phase)
    except VoiceConfigurationError as exc:
        raise HTTPException(status_code=400, detail=redact_secrets(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=redact_secrets(exc)) from exc


@app.get("/api/voice/status")
def api_voice_status(
    round_number: int = Query(default=1, alias="round"),
    phase: str = "tribal",
) -> dict:
    try:
        return get_voice_status(round_number, phase)
    except VoiceConfigurationError as exc:
        raise HTTPException(status_code=400, detail=redact_secrets(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=redact_secrets(exc)) from exc


@app.post("/api/dev/reset")
def api_reset(request: ResetRequest | None = None, _: None = Depends(require_operator)) -> dict:
    roster_preset = request.roster_preset if request else None
    settings = get_llm_settings()
    if settings.provider == PROVIDER_OLLAMA and not roster_preset:
        roster_preset = "local_ollama"
    if settings.provider == PROVIDER_ZAI and not roster_preset:
        roster_preset = "zai_glm"
    try:
        seed_demo(reset=True, roster_preset=roster_preset)
    except FrontierRosterError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return get_state()


@app.get("/api/arena/rooms")
def api_arena_rooms() -> dict:
    return {"rooms": list_rooms()}


@app.get("/api/arena/rooms/{room_id}")
def api_arena_room(room_id: str) -> dict:
    try:
        return get_room(room_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/arena/rooms/{room_id}/entry")
def api_arena_entry(room_id: str, request: ArenaEntryRequest, _: None = Depends(require_operator)) -> dict:
    try:
        return lock_human_entry(
            room_id=room_id,
            wallet_address=request.wallet_address,
            character_name=request.character_name,
            model_id=request.model_id,
            soul_md=request.soul_md,
            avatar_seed=request.avatar_seed,
            payout_address=request.payout_address,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/arena/rooms/{room_id}/start-vote")
def api_arena_start_vote(room_id: str, request: ArenaStartVoteRequest, _: None = Depends(require_operator)) -> dict:
    try:
        return vote_to_start(room_id, request.wallet_address)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/arena/rooms/{room_id}/start")
def api_arena_start(room_id: str, _: None = Depends(require_operator)) -> dict:
    try:
        return start_room(room_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/arena/seasons/{season_id}/manifest")
def api_arena_manifest(season_id: str) -> dict:
    try:
        return get_season_manifest(season_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/arena/seasons/{season_id}/broadcast-events")
def api_arena_broadcast_events(season_id: str, from_sequence: int = 0) -> dict:
    return {"events": list_broadcast_events(season_id, from_sequence)}


@app.post("/api/arena/seasons/{season_id}/resolve")
def api_arena_resolve(season_id: str, request: ArenaResolveRequest, _: None = Depends(require_operator)) -> dict:
    try:
        return resolve_season(season_id, request.winner_entry_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/arena/dev/reset")
def api_arena_reset(_: None = Depends(require_operator)) -> dict:
    seed_arena_demo(reset=True)
    return {"rooms": list_rooms()}


@app.get("/api/operator/frontier-roster")
def api_frontier_roster_current(_: None = Depends(require_operator)) -> dict:
    snapshot = load_frontier_snapshot()
    if snapshot is None:
        return {"snapshot": None, "stale": True, "fresh": False}
    catalog = fetch_openrouter_models(os.environ.get("OPENROUTER_API_KEY"))
    findings = verify_roster_against_catalog(snapshot, catalog)
    return {
        "snapshot": snapshot,
        "stale": bool(findings) or not snapshot_is_fresh(snapshot),
        "findings": findings,
        "fresh": snapshot_is_fresh(snapshot) and not findings,
    }


@app.post("/api/operator/frontier-roster/preview")
def api_frontier_roster_preview(_: None = Depends(require_operator)) -> dict:
    try:
        catalog = fetch_openrouter_models(os.environ.get("OPENROUTER_API_KEY"))
        return select_frontier_roster(catalog)
    except FrontierRosterError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/operator/frontier-roster/lock")
def api_frontier_roster_lock(_: None = Depends(require_operator)) -> dict:
    try:
        catalog = fetch_openrouter_models(os.environ.get("OPENROUTER_API_KEY"))
        snapshot = select_frontier_roster(catalog)
        findings = verify_roster_against_catalog(snapshot, catalog)
        if findings:
            raise FrontierRosterError("freshness check failed before lock")
        save_frontier_snapshot(snapshot)
        seed_demo(reset=True, roster_preset="frontier_live")
        return {"snapshot": snapshot, "state": get_state()}
    except FrontierRosterError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# ---------------------------------------------------------- season report
# The report page shows text the models wrote, so it runs under a policy that
# allows only its own inline script (by hash) and no network requests at all.
def _report_csp() -> str:
    from .season_report import report_csp

    return report_csp(header=True)


REPORT_CSP = _report_csp()
# seasons moved out of the live folder keep working links
ARCHIVE_DIRS = [
    Path(p).expanduser()
    for p in (os.environ.get("SURVIVOR_ARCHIVE_DIRS") or str(Path.home() / "projects" / "agent_survivor_archive" / "seasons-until-2026-11-24")).split(os.pathsep)
    if p
]


def _find_season(season_id: str) -> Path | None:
    from . import live_season

    if not _SEASON_ID.fullmatch(season_id):
        return None
    for root in [Path(live_season.SEASONS_DIR), *ARCHIVE_DIRS]:
        candidate = root / season_id
        if (candidate / "season.db").exists():
            return candidate
    return None


def _link_key(key: Any) -> str | None:
    """The `k` query value, if it is a plausible key (and not a FastAPI default object)."""
    return key if isinstance(key, str) and 8 <= len(key) <= 64 and _SEASON_ID.fullmatch(key) else None


def _report_season_dir(season_id: str | None, key: str | None = None) -> Path:
    from . import live_season, season_visibility

    key = _link_key(key)
    from .season_report import reportable_season_dir

    if season_id is not None and key and _SEASON_ID.fullmatch(season_id):
        # the key of a season on air opens its complete folder, or one day's with -epNN (backend/airing.py)
        from . import airing

        private = airing.private_dir(season_id, key)
        if private is not None:
            return private
    if season_id is None:
        season_dir = reportable_season_dir(Path(live_season.SEASONS_DIR))
    else:
        season_dir = _find_season(season_id)
    # a withdrawn season, or an unlisted one without its key, looks like no season at all
    if season_dir is None or not (season_dir / "season.db").exists() or not season_visibility.can_view(season_dir, key):
        raise HTTPException(status_code=404, detail="season not found")
    return season_dir


# the not-found page has no script at all
NOT_FOUND_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
_NOT_FOUND_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Report not found · Agent Survivor</title>
<style>body{margin:0;background:#f6f8fc;color:#14213d;font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{max-width:560px;margin:18vh auto;padding:0 20px}h1{font-size:28px;margin:0 0 8px}p{color:#5a6b85}a{color:#2f54eb}</style></head>
<body><main><h1>No report here</h1><p>This season does not exist, has been withdrawn, or needs the private link it was shared with.</p>
<p><a href="/results">Results</a> · <a href="/">Agent Survivor</a></p></main></body></html>"""


# ---------------------------------------------------------- the email gate
# A season released one round a day (backend/airing.py) is read with an email:
# without the cookie a visitor gets the public teaser, and the data routes
# answer 401 {"gate": true}. A private ?k= link is never gated.
GATED_CACHE_CONTROL = "private, no-store"


def _reader(request: Request | None) -> dict | None:
    """The subscriber whose cookie came with this request, if it still opens the reports."""
    if request is None:
        return None
    from . import subscribers

    try:
        return subscribers.reader(request.cookies.get(subscribers.COOKIE))
    except Exception:  # noqa: BLE001 - a broken cookie or store reads as "no access", never as an error page
        return None


def _needs_email(season_id: str | None, request: Request | None) -> bool:
    from . import airing

    return bool(season_id) and airing.gated(season_id) and _reader(request) is None


def _gate_answer(season_id: str) -> JSONResponse:
    return JSONResponse(status_code=401, content={"ok": False, "gate": True, "season_id": season_id, "report_url": f"/report/{season_id}"},
                        headers={"Cache-Control": GATED_CACHE_CONTROL, "Vary": "Cookie"})


def _private_key(season_id: str | None, key: str | None) -> bool:
    from . import airing

    return bool(season_id) and airing.private_dir(season_id, _link_key(key)) is not None


@app.get("/api/live-season/report")
def api_live_season_report_latest(request: Request = None):  # type: ignore[assignment]
    """Public: full report data for the newest finished season."""
    from .season_report import cached_season_report

    season_dir = _report_season_dir(None)
    if _needs_email(season_dir.name, request):
        return _gate_answer(season_dir.name)
    return cached_season_report(season_dir)


@app.get("/api/live-season/report/{season_id}")
def api_live_season_report(season_id: str, k: str | None = None, request: Request = None):  # type: ignore[assignment]
    """Public: full report data for one season (scores, votes, challenges, jury).
    An unlisted season needs its link key `k`; a season on air needs the reader's email."""
    from .season_report import cached_season_report

    season_dir = _report_season_dir(season_id, k)
    if not _private_key(season_id, k) and _needs_email(season_id, request):
        return _gate_answer(season_id)
    return cached_season_report(season_dir)


def _not_found_page() -> Response:
    return Response(content=_NOT_FOUND_PAGE, status_code=404, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": NOT_FOUND_CSP})


_TEASER_NOTICES = {
    "email": "That does not look like an email address. Try again.",
    "busy": "Too many tries from here. Try again in a few minutes.",
}


def _day_tease(report: dict[str, Any], story: dict[str, Any] | None) -> dict[str, Any] | None:
    """A day's tease for its link preview: the approved email subject and preview, or
    the rule-built one (backend/day_teaser.py). None if it cannot be built; the
    preview then says only which day it is."""
    if not story:
        return None
    try:
        from . import day_teaser

        return day_teaser.teaser(report, story)
    except Exception:  # noqa: BLE001 - a preview without a tease still gives nothing away
        return None


def _shown_tease(report: dict[str, Any] | None, season_dir: Path | None, day: int | None) -> dict[str, Any] | None:
    """The tease of the day the season page shows: `day` if it is out, else the newest."""
    if not report or season_dir is None:
        return None
    try:
        from . import episode_story
        from .episode_text import days

        released = [d["day"] for d in days(report)]
        shown = day if day in released else (released[-1] if released else None)
        return _day_tease(report, episode_story.build(report, shown, season_dir / "season.db")) if shown else None
    except Exception:  # noqa: BLE001
        return None


def _teaser_page(season_id: str, season_dir: Path | None, request: Request | None, day: int | None = None) -> Response | None:
    """The public page of a season read with an email (backend/season_teaser.py), or
    None when the season has no airing record. `season_dir` is None before its first release."""
    from . import airing, season_teaser
    from .season_report import cached_season_report

    rec = airing.record(season_id)
    if not rec or rec.get("status") not in ("airing", "complete"):
        return None
    report = cached_season_report(season_dir) if season_dir is not None else None
    cards: set[int] = set()
    if season_dir is not None and (season_dir / "share").is_dir():
        cards = {int(f.stem[4:]) for f in (season_dir / "share").glob("day-*.png") if f.stem[4:].isdigit()}
    facts = airing.public_facts(rec)
    notice = _TEASER_NOTICES.get(request.query_params.get("e") or "") if request is not None else None
    welcome = request is not None and request.query_params.get("welcome") in ("1", "2")
    html = season_teaser.render(
        facts, report, site=_site(), day=day, card_days=cards, notice=notice,
        joined=(welcome or _reader(request) is not None) and not notice, mail=_mail_on(),
        share_version=f"?v=e{facts['episode']}" if facts.get("episode") else "",
        tease=_shown_tease(report, season_dir, day),
    )
    headers = {"Cache-Control": GATED_CACHE_CONTROL, "Vary": "Cookie", "Content-Security-Policy": season_teaser.TEASER_CSP,
               "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin"}
    return Response(content=html, media_type="text/html; charset=utf-8", headers=headers)


def _report_page(season_id: str | None, key: str | None = None, request_etag: str | None = None,
                 request: Request | None = None, day: int | None = None) -> Response:
    from . import airing, season_visibility
    from .season_report import cached_season_report, render_report_html, report_csp

    key = _link_key(key)
    private = airing.private_dir(season_id, key) if season_id and key else None
    try:
        season_dir = private or _report_season_dir(season_id, key)
    except HTTPException:
        # a season on air before its first release has no folder yet: its page is the teaser
        rec = airing.record(season_id) if season_id else airing.active()
        teaser = _teaser_page(rec["season"], None, request) if rec and rec.get("status") == "airing" and not rec.get("released") else None
        return teaser or _not_found_page()
    gated = private is None and airing.gated(season_dir.name)
    if gated and (day is not None or _reader(request) is None):
        teaser = _teaser_page(season_dir.name, season_dir, request, day)
        if teaser is not None:
            return teaser
    has_cards = (season_dir / "share" / "season.png").is_file()
    has_video = (season_dir / "share" / "season.mp4").is_file()
    link_key = key if private is not None else season_visibility.link_key(season_dir)
    html = render_report_html(
        cached_season_report(season_dir),
        contact_url=os.environ.get("SURVIVOR_REPORT_CONTACT_URL"),
        site_url=os.environ.get("SURVIVOR_PUBLIC_URL"),
        handle=None,  # no X handle on the report (Danny, 2026-11-30)
        share_base=f"/report/{season_dir.name}/share/" if has_cards else None,
        video=has_video,
        link_key=link_key,
    )
    etag = '"' + hashlib.sha256(html.encode("utf-8")).hexdigest()[:32] + '"'
    # the policy is built from the template being served, so a template change needs no restart
    headers = {"Cache-Control": PAGE_CACHE_CONTROL, "Content-Security-Policy": report_csp(header=True), "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "ETag": etag}
    if gated:
        # the same address answers with the teaser or the report, by cookie: nothing in between may keep a copy
        headers["Cache-Control"] = GATED_CACHE_CONTROL
        headers["Vary"] = "Cookie"
    if request_etag and etag in [t.strip() for t in request_etag.split(",")]:
        return Response(status_code=304, headers=headers)
    if link_key:
        headers["X-Robots-Tag"] = "noindex"  # an unlisted report stays out of search engines
    return Response(content=html, media_type="text/html; charset=utf-8", headers=headers)


def _sign_in(request: Request | None, token: str | None, to: str) -> Response | None:
    """A link from one of our emails (?s=<token>): set the reader's cookie and send
    them to the clean address, so the token is not left in the address bar."""
    if request is None or not token:
        return None
    from . import subscribers

    subscriber = subscribers.by_access_token(token)
    response = Response(status_code=303, headers={"Location": to, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    if subscriber is not None:
        _set_access_cookie(response, subscriber)
    return response


def _mail_on() -> bool:
    """Can a confirmation email go out? While it cannot, nothing tells a reader to look for one."""
    from . import mailer

    try:
        return mailer.enabled()
    except Exception:  # noqa: BLE001 - an unreadable mail file means no mail
        return False


def _set_access_cookie(response: Response, subscriber: dict) -> None:
    from . import subscribers

    value, lasts = subscribers.cookie_for(subscriber, can_confirm=_mail_on())
    response.set_cookie(subscribers.COOKIE, value, max_age=lasts, httponly=True, secure=True, samesite="lax", path="/")


@app.api_route("/report", methods=["GET", "HEAD"], include_in_schema=False)
def season_report_latest_page(request: Request = None) -> Response:  # type: ignore[assignment]
    return _report_page(None, None, request.headers.get("if-none-match") if request is not None else None, request)


@app.api_route("/report/{season_id}", methods=["GET", "HEAD"], include_in_schema=False)
def season_report_page(season_id: str, k: str | None = None, s: str | None = None, request: Request = None) -> Response:  # type: ignore[assignment]
    if isinstance(s, str) and _SEASON_ID.fullmatch(season_id):
        signed_in = _sign_in(request, s, f"/report/{season_id}")
        if signed_in is not None:
            return signed_in
    return _report_page(season_id, k, request.headers.get("if-none-match") if request is not None else None, request)


@app.api_route("/report/{season_id}/day/{day}", methods=["GET", "HEAD"], include_in_schema=False)
def season_report_day_page(season_id: str, day: int, k: str | None = None, s: str | None = None, request: Request = None) -> Response:  # type: ignore[assignment]
    """One released day of a season on air, told in chapters with its pictures
    (backend/season_episode.py). Anyone gets the result, the lead picture and the
    open chapters; the reader's cookie opens the rest. Each day has its own address,
    so a post about day 5 keeps day 5's link preview."""
    from . import airing, episode_story, live_season, season_episode
    from .season_report import cached_season_report

    if isinstance(s, str) and _SEASON_ID.fullmatch(season_id):  # the link in the day's email signs the reader in
        signed_in = _sign_in(request, s, f"/report/{season_id}/day/{int(day)}")
        if signed_in is not None:
            return signed_in
    rec = airing.record(season_id) if _SEASON_ID.fullmatch(season_id) else None
    if not rec or rec.get("status") not in ("airing", "complete"):
        return _not_found_page()
    key = _link_key(k)
    private = airing.private_dir(season_id, key) if key else None
    season_dir = private or Path(live_season.SEASONS_DIR) / season_id
    if not (season_dir / "season.db").exists():
        return Response(status_code=303, headers={"Location": f"/report/{season_id}", "Cache-Control": "no-store"})
    report = cached_season_report(season_dir)
    story = episode_story.build(report, day, season_dir / "season.db")
    if story is None:  # not released yet (or never): the season page says what is out
        return Response(status_code=303, headers={"Location": f"/report/{season_id}", "Cache-Control": "no-store"})
    facts = airing.public_facts(rec)
    from .episode_text import days as released_days

    cards = {int(f.stem[4:]) for f in (season_dir / "share").glob("day-*.png") if f.stem[4:].isdigit()} if (season_dir / "share").is_dir() else set()
    notice = _TEASER_NOTICES.get(request.query_params.get("e") or "") if request is not None else None
    query = f"k={key}" if private is not None else ""
    html = season_episode.render(
        story, facts, site=_site(), reader=private is not None or _reader(request) is not None, released=len(released_days(report)),
        card_days=cards, notice=notice, share_query=query, link_query=query, tease=_day_tease(report, story),
        joined=request is not None and request.query_params.get("welcome") in ("1", "2") and not notice, mail=_mail_on(),
    )
    headers = {"Cache-Control": GATED_CACHE_CONTROL, "Vary": "Cookie", "Content-Security-Policy": season_episode.EPISODE_CSP,
               "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin"}
    if private is not None:
        headers["X-Robots-Tag"] = "noindex"
    return Response(content=html, media_type="text/html; charset=utf-8", headers=headers)


def _stories_season_dir(season_id: str, key: str | None) -> Path | None:
    """The folder whose stories a visitor may read. While a season is on air only the
    holder of its key reads them (the complete season, never one day's cut: the stories
    tell the ending); otherwise the season's own visibility decides, as for its report."""
    from . import airing

    if not _SEASON_ID.fullmatch(season_id):
        return None
    rec = airing.record(season_id)
    if rec and rec.get("status") == "airing":
        private = airing.private_dir(season_id, key) if key else None
        return private if private is not None and "episodes" not in private.parts else None
    try:
        return _report_season_dir(season_id, key)
    except HTTPException:
        return None


def _stories_page(season_id: str, k: str | None, agent_id: str | None) -> Response:
    from . import airing, story_pages
    from .season_report import cached_season_report

    key = _link_key(k)
    season_dir = _stories_season_dir(season_id, key)
    if season_dir is None:
        return _not_found_page()
    report = cached_season_report(season_dir)
    if not report.get("stories"):
        return _not_found_page()
    rec = airing.record(season_id) or {}
    label = rec.get("label") or "Agent Survivor"
    query = f"k={key}" if key else ""
    html = (story_pages.render_index(report, label=label, key_query=query) if agent_id is None
            else story_pages.render_story(report, agent_id, label=label, key_query=query))
    if html is None:
        return _not_found_page()
    headers = {"Cache-Control": GATED_CACHE_CONTROL, "Content-Security-Policy": story_pages.STORY_CSP,
               "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin", "X-Robots-Tag": "noindex"}
    return Response(content=html, media_type="text/html; charset=utf-8", headers=headers)


@app.api_route("/report/{season_id}/stories", methods=["GET", "HEAD"], include_in_schema=False)
def season_stories_index(season_id: str, k: str | None = None) -> Response:
    """Every agent's story for a finished season (backend/story_pages.py)."""
    return _stories_page(season_id, k, None)


@app.api_route("/report/{season_id}/stories/{agent_id}", methods=["GET", "HEAD"], include_in_schema=False)
def season_story_page(season_id: str, agent_id: str, k: str | None = None) -> Response:
    """One agent's story (backend/story_pages.py)."""
    if not re.fullmatch(r"agent-\d{1,3}", agent_id):
        return _not_found_page()
    return _stories_page(season_id, k, agent_id)


# ---------------------------------------------------------- the whole season in pages, behind a password while on air
# The whole season in pages: a cover, a page for each day with its pictures, and the agents'
# stories (backend/narrative_page.py). On air they are read with a password the operator sets
# (backend/page_password.py), and a season with no password set has no such pages. They tell
# the ending, so on air they read the complete season: the password is the whole check, and
# the tries are counted here. Once the season is over they are open, and /results shows the cover.
_pass_hits: dict[str, list[float]] = {}
_pass_wrong: list[float] = []
PASS_TRIES_PER_10_MIN = 8  # one visitor
PASS_WRONG_PER_HOUR = 120  # every visitor together: a short password must not fall to many guessers at once
_NARRATIVE_PICTURE = re.compile(r"^scene-[a-z0-9-]{1,32}\.jpg$")


def _pass_limited(ip: str) -> bool:
    now = time.time()
    _pass_wrong[:] = [t for t in _pass_wrong if now - t < 3600]
    if len(_pass_hits) > 5000:
        for key in [k for k, v in _pass_hits.items() if not v or now - v[-1] >= 600]:
            del _pass_hits[key]
    hits = [t for t in _pass_hits.get(ip, []) if now - t < 600]
    hits.append(now)
    _pass_hits[ip] = hits
    return len(hits) > PASS_TRIES_PER_10_MIN or len(_pass_wrong) >= PASS_WRONG_PER_HOUR


def _narrative_dir(season_id: str) -> Path | None:
    """The complete season's folder, for a season whose page has a password set."""
    from . import airing, page_password

    if not _SEASON_ID.fullmatch(season_id) or not page_password.has(season_id):
        return None
    rec = airing.record(season_id)
    if rec and rec.get("status") == "airing":
        return airing.full_dir(season_id)
    try:
        return _report_season_dir(season_id, None)
    except HTTPException:
        return None


def _narrative_open(season_id: str, request: Request | None) -> bool:
    from . import page_password

    return request is not None and page_password.cookie_opens(season_id, request.cookies.get(page_password.COOKIE))


def _narrative_response(html: str, status_code: int = 200) -> Response:
    from . import narrative_page

    return Response(content=html, status_code=status_code, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": GATED_CACHE_CONTROL, "Vary": "Cookie", "Content-Security-Policy": narrative_page.NARRATIVE_CSP,
                             "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Robots-Tag": "noindex, nofollow"})


def _narrative_label(season_id: str) -> tuple[str, bool]:
    from . import airing

    rec = airing.record(season_id) or {}
    return str(rec.get("label") or "Agent Survivor"), rec.get("status") == "airing"


def _season_over(season_id: str) -> bool:
    """Every day of this season has been released."""
    from . import airing

    return bool(_SEASON_ID.fullmatch(season_id)) and (airing.record(season_id) or {}).get("status") == "complete"


def _narrative_part(report: dict, season_dir: Path, part: str | int, **kwargs: Any) -> str | None:
    """One of a season's pages: "cover", "agents" or a day's number (backend/narrative_page.py)."""
    from . import narrative_page

    if part == "cover":
        return narrative_page.render_cover(report, **{k: v for k, v in kwargs.items() if k in ("label", "on_air", "private", "site", "path", "current")})
    if part == "agents":
        return narrative_page.render_agents(report, **{k: v for k, v in kwargs.items() if k in ("label", "private", "site")})
    return narrative_page.render_day(report, season_dir / "season.db", int(part), **{k: v for k, v in kwargs.items() if k in ("label", "private", "reader", "site", "notice")})


def _narrative_public(season_id: str, request: Request | None, part: str | int = "cover", *, path: str | None = None, current: str | None = None) -> Response | None:
    """A page of a season that is over, for anyone: the open chapters of a day, and
    the rest for a reader who gave an email (as on a daily page). None when the
    season has no public folder or no such page."""
    from . import narrative_page
    from .season_report import cached_season_report

    try:
        season_dir = _report_season_dir(season_id, None)
    except HTTPException:
        return None
    label, _ = _narrative_label(season_id)
    notice = _TEASER_NOTICES.get(request.query_params.get("e") or "") if request is not None else None
    html = _narrative_part(cached_season_report(season_dir), season_dir, part, label=label, private=False, reader=_reader(request) is not None,
                           site=f"https://{PUBLIC_HOST}", path=path, current=current, notice=notice)
    if html is None:
        return None
    return Response(content=html, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": GATED_CACHE_CONTROL, "Vary": "Cookie", "Content-Security-Policy": narrative_page.NARRATIVE_CSP,
                             "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin"})


def _narrative_page(season_id: str, request: Request | None, part: str | int) -> Response:
    """A page of the whole season. Once the season is over, anyone's; on air, the
    password's: without the cookie a right password buys, the form and nothing else."""
    from . import narrative_page
    from .season_report import cached_season_report

    if _season_over(season_id):
        return _narrative_public(season_id, request, part) or _not_found_page()
    season_dir = _narrative_dir(season_id)
    if season_dir is None:
        return _not_found_page()
    label, on_air = _narrative_label(season_id)
    if not _narrative_open(season_id, request):
        home = narrative_page.base(season_id)
        asked = home if part == "cover" else f"{home}/agents" if part == "agents" else f"{home}/day/{int(part)}"
        return _narrative_response(narrative_page.render_gate(season_id, label=label, next_path=asked))
    html = _narrative_part(cached_season_report(season_dir), season_dir, part, label=label, on_air=on_air)
    return _narrative_response(html) if html is not None else _not_found_page()


@app.api_route("/report/{season_id}/narrative", methods=["GET", "HEAD"], include_in_schema=False)
def season_narrative_page(season_id: str, request: Request = None) -> Response:  # type: ignore[assignment]
    """The season's cover: its picture and a card for each day."""
    return _narrative_page(season_id, request, "cover")


@app.api_route("/report/{season_id}/narrative/day/{day}", methods=["GET", "HEAD"], include_in_schema=False)
def season_narrative_day_page(season_id: str, day: int, request: Request = None) -> Response:  # type: ignore[assignment]
    """One day of the whole season, with the bar that leads to every other day."""
    return _narrative_page(season_id, request, day) if 1 <= day <= 99 else _not_found_page()


@app.api_route("/report/{season_id}/narrative/agents", methods=["GET", "HEAD"], include_in_schema=False)
def season_narrative_agents_page(season_id: str, request: Request = None) -> Response:  # type: ignore[assignment]
    """Each agent's story, on one page."""
    return _narrative_page(season_id, request, "agents")


def _mail_preview(season_id: str, day: int, *, plain: bool = False) -> dict | None:
    """The email day `day` will send, built from the folder that day is released from."""
    from . import airing, episode_mail
    from .season_report import cached_season_report

    folder = airing.day_dir(season_id, day)
    if folder is None:
        return None
    sample = {"id": 0, "email": "preview@example.com", "access_token": "preview-link-does-not-sign-in", "unsub_token": "preview-link-does-not-unsubscribe",
              "status": "confirmed"}
    report = cached_season_report(folder)
    rec = airing.record(season_id) or {}
    if not (report.get("airing") or {}).get("label"):
        # the last day is sent from the complete season, whose report takes its airing facts only at release
        report = {**report, "airing": {**(report.get("airing") or {}), "label": rec.get("label") or "Agent Survivor", "episodes": len(rec.get("episodes") or [])}}
    return episode_mail.episode(report, sample, db=folder / "season.db", drafts=not plain, plain=plain)


@app.api_route("/report/{season_id}/narrative/mail", methods=["GET", "HEAD"], include_in_schema=False)
def season_narrative_mail_index(season_id: str, request: Request = None) -> Response:  # type: ignore[assignment]
    """The operator's preview: each day's email, behind the season's password, while it is on air."""
    from . import airing, narrative_page

    rec = airing.record(season_id) if _SEASON_ID.fullmatch(season_id) else None
    if _season_over(season_id) or not rec or _narrative_dir(season_id) is None:
        return _not_found_page()
    label, _ = _narrative_label(season_id)
    if not _narrative_open(season_id, request):
        return _narrative_response(narrative_page.render_gate(season_id, label=label, next_path=f"{narrative_page.base(season_id)}/mail"))
    rows = []
    for episode in rec.get("episodes") or []:
        mail = _mail_preview(season_id, int(episode["episode"]))
        if mail is not None:
            rows.append({"day": int(episode["episode"]), "subject": mail["subject"], **mail["teaser"]})
    return _narrative_response(narrative_page.render_mail_index(season_id, label=label, rows=rows))


@app.api_route("/report/{season_id}/narrative/mail/{day}", methods=["GET", "HEAD"], include_in_schema=False)
def season_narrative_mail_page(season_id: str, day: int, v: str | None = None, request: Request = None) -> Response:  # type: ignore[assignment]
    """One day's email as it will be sent (`?v=rule`: with the rule-built hook)."""
    from . import narrative_page

    if not _SEASON_ID.fullmatch(season_id) or _season_over(season_id) or _narrative_dir(season_id) is None:
        return _not_found_page()
    label, _ = _narrative_label(season_id)
    if not _narrative_open(season_id, request):
        return _narrative_response(narrative_page.render_gate(season_id, label=label, next_path=f"{narrative_page.base(season_id)}/mail"))
    mail = _mail_preview(season_id, day, plain=v == "rule") if 1 <= day <= 99 else None
    return _narrative_response(mail["html"]) if mail is not None else _not_found_page()


@app.post("/report/{season_id}/narrative", include_in_schema=False)
async def season_narrative_unlock(season_id: str, request: Request) -> Response:
    """The password form. A right password sets the cookie and sends the visitor to the page they asked for."""
    from . import narrative_page, page_password

    home = narrative_page.base(season_id)
    if _season_over(season_id):
        return Response(status_code=303, headers={"Location": home, "Cache-Control": "no-store"})
    if _narrative_dir(season_id) is None:
        return _not_found_page()
    label, _ = _narrative_label(season_id)
    fields = await _posted(request)
    # only one of this season's own pages: the form never sends a visitor anywhere else
    asked = fields.get("next") or ""
    to = asked if re.fullmatch(re.escape(home) + r"(?:/day/[1-9]\d?|/agents|/mail)?", asked) else home

    def again(notice: str, status_code: int) -> Response:
        return _narrative_response(narrative_page.render_gate(season_id, label=label, notice=notice, next_path=to), status_code)

    if not _same_site(request):
        return again("Send this form from this page.", 403)
    if _pass_limited(_client_ip(request)):
        return again("Too many tries. Wait ten minutes, then try again.", 429)
    if not page_password.check(season_id, fields.get("password")):
        _pass_wrong.append(time.time())
        return again("That is not the password.", 401)
    value, lasts = page_password.cookie_for(season_id) or ("", 0)
    response = Response(status_code=303, headers={"Location": to, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    response.set_cookie(page_password.COOKIE, value, max_age=lasts, httponly=True, secure=True, samesite="lax", path=home)
    return response


@app.api_route("/report/{season_id}/narrative/share/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def season_narrative_picture(season_id: str, name: str, request: Request = None) -> Response:  # type: ignore[assignment]
    """One of the page's pictures, for a visitor who holds its cookie."""
    season_dir = _narrative_dir(season_id) if _NARRATIVE_PICTURE.fullmatch(name) else None
    if season_dir is None or not _narrative_open(season_id, request):
        raise HTTPException(status_code=404, detail="Not Found")
    image = season_dir / "share" / name
    if not image.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(image, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@app.api_route("/report/{season_id}/share/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def season_report_share_image(season_id: str, name: str, k: str | None = None) -> Response:
    """One share file of a season: an image (season.png, leaderboard.png, moment-1.png,
    model-<id>.png), a scene illustration (scene-<id>.jpg) or the season clip (season.mp4)."""
    from .season_story import SHARE_NAME

    if not SHARE_NAME.fullmatch(name):
        raise HTTPException(status_code=404, detail="Not Found")
    image = _report_season_dir(season_id, k) / "share" / name
    if not image.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    media_type = {".mp4": "video/mp4", ".jpg": "image/jpeg"}.get(image.suffix, "image/png")
    cache = ROOT_FILE_CACHE_CONTROL if not _link_key(k) else "private, max-age=300"
    return FileResponse(image, media_type=media_type, headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"})


# a finished season's raw data, linked from the Methodology page ("check it yourself")
SEASON_DATA_FILES = {
    "report.json": ("report.json", "application/json"),
    "prompts.jsonl.gz": ("prompts.jsonl.gz", "application/gzip"),
    "season.db": ("season.db", "application/vnd.sqlite3"),
    # the strategy judges' prompts, rebuilt for a season whose judge calls were not logged
    "judge-prompts.json": ("judge-prompts.json", "application/json"),
    # which model and provider OpenRouter says served each call
    "served-models.json": ("served-models.json", "application/json"),
    # a paid entry's own prompts and replies, cut from the season's prompt log
    "entry-calls.jsonl.gz": ("entry-calls.jsonl.gz", "application/gzip"),
}
_clean_files: dict[tuple[str, float], bool] = {}


def _safe_to_publish(path: Path) -> bool:
    """No key-shaped strings in the file (checked once per version of the file)."""
    from .prompt_log import has_key_shapes

    key = (str(path), path.stat().st_mtime)
    if key not in _clean_files:
        _clean_files[key] = not has_key_shapes(path)
    return _clean_files[key]


@app.api_route("/report/{season_id}/data/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def season_report_data(season_id: str, name: str, k: str | None = None, request: Request = None) -> Response:  # type: ignore[assignment]
    """Public: one data file of a finished season (report.json, prompts.jsonl.gz, season.db).
    The database is served with puzzle answers blanked (season.public.db)."""
    from .season_report import entry_calls_file, public_season_db

    if name not in SEASON_DATA_FILES:
        raise HTTPException(status_code=404, detail="Not Found")
    season_dir = _report_season_dir(season_id, k)
    if not _private_key(season_id, k) and _needs_email(season_id, request):
        return _gate_answer(season_id)
    try:
        finished = bool(json.loads((season_dir / "scorecard.json").read_text()).get("finished"))
    except (FileNotFoundError, ValueError):
        finished = False
    filename, media_type = SEASON_DATA_FILES[name]
    path = season_dir / filename
    if finished and name == "entry-calls.jsonl.gz":
        path = entry_calls_file(season_dir) or path
    if finished and name == "season.db" and path.is_file():
        try:
            path = public_season_db(season_dir)
        except sqlite3.DatabaseError:
            raise HTTPException(status_code=404, detail="Not Found") from None  # never the raw file instead
    if not finished or not path.is_file() or not _safe_to_publish(path):
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(
        path,
        media_type=media_type,
        filename=f"agent-survivor-{season_dir.name}-{filename}",
        headers={"Cache-Control": ROOT_FILE_CACHE_CONTROL if not _link_key(k) else "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


# ---------------------------------------------------------- sign-up (backend/subscribers.py)
# One field: an email address. Giving it opens the reports at once for 24 hours
# and sends a confirmation; confirming keeps the access and turns on the email
# for each round. Links in email open a page with one button, and only the POST
# acts, so a mail scanner that follows links can neither confirm nor unsubscribe.
_signup_hits: dict[str, list[float]] = {}
SIGNUPS_PER_10_MIN = 8
_RETURN_PATH = re.compile(r"^/(?:report/[A-Za-z0-9_-]{1,80}(?:/narrative(?:/day/[1-9]\d?)?|/day/[1-9]\d?)?|results|watch|history)?$")
_DAY_PATH = re.compile(r"^/report/[A-Za-z0-9_-]{1,80}/day/[1-9]\d?$")


def _signup_limited(ip: str) -> bool:
    now = time.time()
    if len(_signup_hits) > 5000:
        for key in [k for k, v in _signup_hits.items() if not v or now - v[-1] >= 600]:
            del _signup_hits[key]
    hits = [t for t in _signup_hits.get(ip, []) if now - t < 600]
    hits.append(now)
    _signup_hits[ip] = hits
    return len(hits) > SIGNUPS_PER_10_MIN


def _same_site(request: Request) -> bool:
    """A browser names the page a form was posted from. Ours, or none at all (a script), may pass."""
    origin = (request.headers.get("origin") or "").rstrip("/").lower()
    if not origin or origin == "null":
        return not origin
    allowed = {_site().lower(), f"https://{PUBLIC_HOST}", "http://localhost:18800", "http://127.0.0.1:18800", "http://localhost:3000", "http://127.0.0.1:3000"}
    return origin in allowed


async def _posted(request: Request) -> dict[str, str]:
    """The fields of a posted form or JSON body (no form library is installed)."""
    raw = (await request.body())[:8192]
    kind = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if kind == "application/json":
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return {}
        return {str(k): str(v) for k, v in data.items() if isinstance(v, (str, int, float))} if isinstance(data, dict) else {}
    from urllib.parse import parse_qs

    try:
        return {k: v[0] for k, v in parse_qs(raw.decode("utf-8"), keep_blank_values=True).items()}
    except UnicodeDecodeError:
        return {}


def _default_report_path() -> str:
    from . import airing

    rec = airing.active()
    return f"/report/{rec['season']}" if rec else "/report"


@app.post("/api/subscribe", include_in_schema=False)
async def api_subscribe(request: Request) -> Response:
    """Public: ask for each round by email. A form post is sent back to the page it
    came from; a JSON post gets a JSON answer. The answer is the same whether or
    not the address was known."""
    from . import episode_mail, subscribers

    fields = await _posted(request)
    as_json = (request.headers.get("content-type") or "").startswith("application/json")
    back = fields.get("next") or ""
    back = back if _RETURN_PATH.fullmatch(back) and back else _default_report_path()

    def answer(code: str | None, subscriber: dict | None = None) -> Response:
        if as_json:
            status = {None: 200, "email": 400, "busy": 429, "origin": 403}[code]
            response: Response = JSONResponse(status_code=status, content={"ok": code is None, **({"error": _TEASER_NOTICES.get(code, "not allowed")} if code else {})},
                                              headers={"Cache-Control": "no-store"})
        else:
            where = f"{back}?e={code}" if code else f"{back}?welcome={1 if _mail_on() else 2}"
            if _DAY_PATH.fullmatch(back):
                where += "#rest"  # back where the form was: the day's rest, now open, or the form with what went wrong
            response = Response(status_code=303, headers={"Location": where, "Cache-Control": "no-store"})
        if subscriber is not None:
            _set_access_cookie(response, subscriber)
        return response

    if not _same_site(request):
        return answer("origin")
    if _signup_limited(_client_ip(request)):
        return answer("busy")
    if (fields.get("website") or "").strip():
        return answer(None)  # the hidden field was filled in: a program, told nothing
    email = subscribers.normalize(fields.get("email"))
    if not subscribers.valid(email):
        return answer("email")
    subscriber = subscribers.subscribe(email, source=fields.get("source") or back, ip=_client_ip(request))
    if subscriber["status"] == "pending":
        try:
            episode_mail.send_confirmation(subscriber)
        except Exception as exc:  # noqa: BLE001 - the sign-up stands; the confirmation is sent on a later pass
            print(f"subscribe: confirmation not sent: {type(exc).__name__}: {exc}")
    return answer(None, subscriber)


def _message(title: str, text: str, status_code: int = 200, **kwargs: Any) -> Response:
    from . import season_teaser

    return Response(content=season_teaser.message_page(title, text, **kwargs), status_code=status_code, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-store", "Content-Security-Policy": season_teaser.TEASER_CSP, "X-Content-Type-Options": "nosniff",
                             "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})


@app.get("/subscribe/confirm", include_in_schema=False)
def subscribe_confirm_page(t: str | None = None) -> Response:
    from . import subscribers

    subscriber = subscribers.by_access_token(t)
    if subscriber is None:
        return _message("This link does not work", "It may have been cut short when it was copied. Enter your email again on the season page and we will send a new one.", 404,
                        link=(_default_report_path(), "Go to the season page"))
    if subscriber["status"] == "confirmed":
        return _message("You're in", "Each new round reaches your inbox the moment it airs, and the reports are open to you.", link=(_default_report_path(), "Read the report"))
    return _message("Confirm your email", f"Press the button to confirm {subscriber['email']} and follow the season, one email a round.",
                    action="/subscribe/confirm", token=t, button="Confirm my email")


@app.post("/subscribe/confirm", include_in_schema=False)
async def subscribe_confirm(request: Request) -> Response:
    from . import subscribers

    fields = await _posted(request)
    subscriber = subscribers.by_access_token(fields.get("t") or request.query_params.get("t"))
    if subscriber is None:
        return _message("This link does not work", "Enter your email again on the season page and we will send a new one.", 404,
                        link=(_default_report_path(), "Go to the season page"))
    if not subscribers.confirm(subscriber["id"]):
        return _message("This address cannot be confirmed", "It was unsubscribed or could not receive mail. Enter your email again on the season page to start over.",
                        409, link=(_default_report_path(), "Go to the season page"))
    response = Response(status_code=303, headers={"Location": _default_report_path(), "Cache-Control": "no-store"})
    _set_access_cookie(response, subscribers.get(subscriber["id"]) or subscriber)
    return response


@app.get("/unsubscribe", include_in_schema=False)
def unsubscribe_page(t: str | None = None) -> Response:
    from . import subscribers

    subscriber = subscribers.by_unsub_token(t)
    if subscriber is None:
        return _message("This link does not work", "If you still get our email, reply to it and we will take you off the list by hand.", 404)
    if subscriber["status"] == "unsubscribed":
        return _message("You are unsubscribed", "We will not email this address again.")
    return _message("Stop the emails?", f"Press the button and we will stop emailing {subscriber['email']}.", action="/unsubscribe", token=t, button="Unsubscribe")


@app.post("/unsubscribe", include_in_schema=False)
async def unsubscribe(request: Request) -> Response:
    """The button on the page above, and the one-click target mail programs post to
    (the List-Unsubscribe header carries the token in the address)."""
    from . import subscribers

    fields = await _posted(request)
    subscriber = subscribers.by_unsub_token(fields.get("t") or request.query_params.get("t"))
    if subscriber is None:
        return _message("This link does not work", "If you still get our email, reply to it and we will take you off the list by hand.", 404)
    subscribers.unsubscribe(subscriber["id"])
    return _message("You are unsubscribed", "We will not email this address again. You can still read the reports.")


def _airing_state(request: Request | None = None) -> dict[str, Any]:
    """The season on air (or the last one aired): its name, which day it is, when
    each round comes, the released days (headline, opening line, page, lead picture),
    the newest day's figures and the cast with its tie colours and who is out on
    which day. Built only from the public folder, so nothing about rounds not yet
    released. Read by /api/airing and the Results page."""
    from . import airing, episode_story, live_season, scene_art
    from .episode_text import days
    from .season_report import _org, cached_season_report

    rec = airing.active() or next((r for r in reversed(airing.records()) if r.get("status") == "complete"), None)
    body: dict[str, Any] = {"ok": True, "airing": None, "days": [], "numbers": [], "reader": _reader(request) is not None}
    if rec:
        facts = airing.public_facts(rec)
        sid = rec["season"]
        folder = Path(live_season.SEASONS_DIR) / sid
        released: list[dict[str, Any]] = []
        out_on: dict[str, int] = {}
        colours: dict[str, str] = {}
        if (folder / "season.db").exists():
            try:
                report = cached_season_report(folder)
                colours = {m["agent_id"]: scene_art._color(report, m["agent_id"]) for m in report.get("models") or []}
                rounds = {r["round"]: r for r in report.get("rounds") or []}
                listed = days(report) if int(rec.get("released") or 0) else []
                for item in listed:
                    lead = episode_story.plates(report, item.get("round")).get("lead")
                    rnd = rounds.get(item.get("round")) or {}
                    if rnd.get("eliminated_id"):
                        out_on[rnd["eliminated_id"]] = item["day"]
                    released.append({"day": item["day"], "kind": item["kind"], "headline": item["headline"], "url": f"/report/{sid}/day/{item['day']}",
                                     "standfirst": episode_story.standfirst(report, item),
                                     "image": f"/report/{sid}/share/{lead['file']}?v={lead.get('key') or ''}" if lead else None})
                if listed and listed[-1].get("round"):
                    rn = listed[-1]["round"]
                    body["numbers"] = episode_story.numbers(episode_story.round_moves(folder / "season.db", rn, report), rounds.get(rn) or {})
            except Exception:  # noqa: BLE001 - the facts still stand without the released days
                released = []
        facts["cast"] = [
            {"name": p.get("name"), "lab": _org(p.get("model_id")),
             "tie": episode_story.TIE_HEX.get(colours.get(p.get("agent_id") or "") or scene_art.LAB_COLOR.get(_org(p.get("model_id")).lower(), ""), "#8d9ab3"),
             "out_day": out_on.get(p.get("agent_id") or "")}
            for p in facts.get("cast") or []
        ]
        facts["schedule"] = [{"day": e["episode"], "kind": e["kind"], "at": airing.due_at(rec, e["episode"]).isoformat(timespec="minutes")}
                             for e in rec.get("episodes") or []]
        body.update(airing=facts, days=released)
    return body


@app.get("/api/airing")
def api_airing(request: Request = None) -> Response:  # type: ignore[assignment]
    """Public: the season on air, or the last one aired (see _airing_state)."""
    return JSONResponse(content=_airing_state(request), headers={"Cache-Control": GATED_CACHE_CONTROL, "Vary": "Cookie"})


@app.api_route("/results", methods=["GET", "HEAD"], include_in_schema=False)
def results_page(request: Request) -> Response:
    """The season on air, day by day: every released day with its picture, headline
    and opening line, linked to its day page, then the days still to come. The same
    for every visitor (the day pages themselves decide what a reader sees).
    Once the season is over, the cover of the whole season instead, which leads to a
    page for each day (Danny, 2026-12-01)."""
    from . import results_page as page, season_teaser

    state = _airing_state(None)
    facts = state.get("airing") or {}
    if facts.get("complete"):  # _airing_state names a finished season only when none is on air
        # the season is over: Results is the cover of the whole season, a page for each day (backend/narrative_page.py)
        try:
            whole = _narrative_public(str(facts.get("season") or ""), request, "cover", path="/results", current="/results")
        except Exception as exc:  # noqa: BLE001 - Results must always answer: the day-by-day list still stands
            print(f"results: the whole-season page failed: {type(exc).__name__}: {exc}")
            whole = None
        if whole is not None:
            return whole
    return _etagged(page.render(state, site=f"https://{PUBLIC_HOST}"), "text/html; charset=utf-8", PAGE_CACHE_CONTROL, request,
                    {"Content-Security-Policy": season_teaser.TEASER_CSP})


@app.post("/api/mail/resend-webhook", include_in_schema=False)
async def api_mail_webhook(request: Request) -> dict:
    """Resend reports a bounce or a complaint: that address is never mailed again."""
    from . import mailer, subscribers

    raw = await request.body()
    if not mailer.verify_webhook(raw, dict(request.headers)):
        raise HTTPException(status_code=400, detail="bad signature")
    try:
        event = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="bad body") from None
    kind = str(event.get("type") or "")
    if subscribers.seen_event(request.headers.get("svix-id") or "", kind):
        return {"ok": True, "repeat": True}
    status = {"email.bounced": "bounced", "email.complained": "complained"}.get(kind)
    if status:
        to = (event.get("data") or {}).get("to") or []
        for address in to if isinstance(to, list) else [to]:
            subscribers.mark(str(address), status)
    return {"ok": True}


# ---------------------------------------------------------- crawlers (backend/seo.py)
CRAWL_CACHE_CONTROL = "public, max-age=900"


def _etagged(body: str, media_type: str, cache: str, request: Request | None, extra: dict[str, str] | None = None) -> Response:
    etag = '"' + hashlib.sha256(body.encode("utf-8")).hexdigest()[:32] + '"'
    headers = {"Cache-Control": cache, "ETag": etag, "X-Content-Type-Options": "nosniff", **(extra or {})}
    asked = request.headers.get("if-none-match") if request is not None else None
    if asked and etag in [t.strip() for t in asked.split(",")]:
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type=media_type, headers=headers)


@app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
def robots_txt(request: Request) -> Response:
    from .seo import robots_txt as robots

    return _etagged(robots(), "text/plain; charset=utf-8", CRAWL_CACHE_CONTROL, request)


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_xml(request: Request) -> Response:
    from . import live_season
    from .seo import sitemap_xml as sitemap

    return _etagged(sitemap(live_season.SEASONS_DIR), "application/xml; charset=utf-8", CRAWL_CACHE_CONTROL, request)


@app.api_route("/{key}.txt", methods=["GET", "HEAD"], include_in_schema=False)
def indexnow_key(key: str, request: Request) -> Response:
    from .seo import INDEXNOW_KEY

    if key != INDEXNOW_KEY:
        return _frontend_response(f"{key}.txt", request)
    return _etagged(INDEXNOW_KEY, "text/plain; charset=utf-8", CRAWL_CACHE_CONTROL, request)


@app.api_route("/index", methods=["GET", "HEAD"], include_in_schema=False)
def survivor_index_page(request: Request) -> Response:
    """The Agent Survivor Index: every model across the finished public seasons, server-rendered."""
    from . import live_season
    from .seo import render_index_html

    return _etagged(render_index_html(live_season.SEASONS_DIR, FRONTEND_DIST), "text/html; charset=utf-8", PAGE_CACHE_CONTROL, request)


def _resolve_frontend_file(frontend_path: str) -> Path | None:
    if frontend_path.startswith(("api/", "media/")):
        return None

    if frontend_path in {"", "/"}:
        candidate = FRONTEND_DIST / "index.html"
    else:
        safe_path = Path(frontend_path)
        if safe_path.is_absolute() or ".." in safe_path.parts:
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = FRONTEND_DIST / safe_path
        if not candidate.suffix:
            html_candidate = candidate.with_suffix(".html")
            candidate = html_candidate if html_candidate.exists() else candidate / "index.html"
        elif candidate.is_dir():
            candidate = candidate / "index.html"

    if candidate.exists() and candidate.is_file():
        return candidate
    return None


def _page_cache_control(path: Path) -> str:
    # Page HTML and Next's RSC payloads (.txt) keep the same names across
    # builds, so browsers must revalidate them or a deploy stays invisible.
    return PAGE_CACHE_CONTROL if path.suffix in {".html", ".txt"} else ROOT_FILE_CACHE_CONTROL


def _frontend_response(frontend_path: str, request: Request) -> Response:
    if frontend_path == "index/":
        # "/index" is the Index page (survivor_index_page), not the export's home file
        return Response(status_code=301, headers={"Location": "/index", "Cache-Control": "public, max-age=86400"})
    candidate = _resolve_frontend_file(frontend_path)
    status_code = 200
    if candidate is None:
        # static export: there is no client-side router to hand unknown paths to
        not_found = FRONTEND_DIST / "404.html"
        if frontend_path.startswith(("api/", "media/")) or not not_found.is_file():
            raise HTTPException(status_code=404, detail="Not Found")
        candidate, status_code = not_found, 404
    if status_code == 200 and candidate.suffix == ".html":
        # pages get their canonical link (and Methodology its date line) as they are served
        from .seo import decorate_page

        return _etagged(decorate_page(candidate.read_text(), frontend_path), "text/html; charset=utf-8", PAGE_CACHE_CONTROL, request)
    response = FileResponse(
        candidate,
        status_code=status_code,
        headers={"Cache-Control": _page_cache_control(candidate)},
        # stat now so etag/last-modified exist before the not-modified check
        stat_result=os.stat(candidate),
    )
    # StaticFiles.is_not_modified reads no instance state; reuse its etag/date check
    if status_code == 200 and StaticFiles.is_not_modified(None, response.headers, request.headers):  # type: ignore[arg-type]
        return NotModifiedResponse(response.headers)
    return response


@app.get("/{frontend_path:path}", include_in_schema=False)
def serve_frontend(request: Request, frontend_path: str = ""):
    return _frontend_response(frontend_path, request)


@app.head("/{frontend_path:path}", include_in_schema=False)
def head_frontend(request: Request, frontend_path: str = ""):
    return _frontend_response(frontend_path, request)
