from __future__ import annotations

import random
import re
from copy import deepcopy
from typing import Any

from .fixtures import DEMO_AGENTS
from .frontier_roster import FrontierRosterError, agents_from_snapshot, load_frontier_snapshot


CHEAP_RECENT_OPENROUTER_MODELS = [
    {
        # replaced Grok 4.7 on 2026-11-25: at $2/$6 per million tokens it cost
        # 20-200x the rest of the "cheap" roster and won immunity every round
        "model_id": "meta/muse-ember",
        "display_name": "Muse Ember",
        "status": "cheap_recent",
    },
    {
        "model_id": "deepseek/deepseek-v4-flash",
        "display_name": "DeepSeek V4 Flash",
        "status": "cheap_recent",
    },
    {
        "model_id": "ibm-granite/granite-4.2-8b",
        "display_name": "Granite 4.2 8B",
        "status": "cheap_recent",
    },
    {
        "model_id": "mistralai/mistral-nemo",
        "display_name": "Mistral Nemo",
        "status": "cheap_recent",
    },
    {
        "model_id": "google/gemma-4-26b-a4b-it",
        "display_name": "Gemma 4 26B A4B",
        "status": "cheap_recent",
    },
    {
        "model_id": "amazon/nova-micro-v1",
        "display_name": "Nova Micro",
        "status": "cheap_recent",
    },
    {
        "model_id": "inclusionai/ling-3.0-flash",
        "display_name": "Ling 3.0 Flash",
        "status": "cheap_recent",
    },
    {
        # replaced Reka Edge on 2026-11-25: its 16,384-token window could not
        # hold a late-game prompt (12,675 tokens for a jury vote) plus a reply
        "model_id": "tencent/hy4-flash",
        "display_name": "Hunyuan 4 Flash",
        "status": "cheap_recent",
    },
    {
        "model_id": "cohere/command-r7b-12-2024",
        "display_name": "Command R7B",
        "status": "cheap_recent",
    },
    # seats 10 to 12, added 2026-11-25 so the cheap roster is two tribes of six.
    # Each passed a vote, a talk line, a strategy pick and a level-1 ladder
    # through the engine's call path first.
    {"model_id": "minimax/minimax-m3.1-flash", "display_name": "MiniMax M3.1 Flash", "status": "cheap_recent"},
    {"model_id": "nvidia/nemotron-3.5-super-vl", "display_name": "Nemotron 3.5 Super", "status": "cheap_recent"},
    {"model_id": "kt/midm-k-3.0-pro", "display_name": "Mi:dm K 3.0 Pro", "status": "cheap_recent"},
    {
        "model_id": "google/gemma-4-26b-a4b-it:free",
        "display_name": "Gemma 4 26B A4B Free",
        "status": "free_test",
    },
    {
        "model_id": "nvidia/nemotron-3-super-120b-a12b:free",
        "display_name": "Nemotron 3 Super 120B Free",
        "status": "free_test",
    },
    {
        "model_id": "liquid/lfm-2.5-2.6b:free",
        "display_name": "LFM 2.5 2.6B Free",
        "status": "free_test",
    },
]


# One current model from each of nine labs, the public roster since 2026-11-24.
# Mid-tier on purpose: a full season (about 280 player calls) estimates near $4.50
# and bills near $6, inside the $10 public cap with room to finish. Every model
# answered a game-style JSON prompt through the engine's own call path on
# 2026-11-24 before it was added.
LAB_MIX_OPENROUTER_MODELS = [
    {"model_id": "anthropic/claude-sonnet-5.5", "display_name": "Claude Sonnet 5.5", "status": "lab_mix"},
    {"model_id": "openai/gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "status": "lab_mix"},
    {"model_id": "google/gemini-4-carbon", "display_name": "Gemini 4 Carbon", "status": "lab_mix"},
    {"model_id": "x-ai/grok-4.7", "display_name": "Grok 4.7", "status": "lab_mix"},
    {"model_id": "meta/muse-spark-1.3", "display_name": "Muse Spark 1.3", "status": "lab_mix"},
    {"model_id": "qwen/qwen4-max", "display_name": "Qwen4 Max", "status": "lab_mix"},
    {"model_id": "deepseek/deepseek-v4.1-flash-1017", "display_name": "DeepSeek V4.1 Flash", "status": "lab_mix"},
    {"model_id": "moonshotai/kimi-k3.1-pro", "display_name": "Kimi K3.1 Pro", "status": "lab_mix"},
    {"model_id": "z-ai/glm-5.3", "display_name": "GLM-5.3", "status": "lab_mix"},
    # tenth seat (Danny, 2026-11-25). A router: it picks a model and reasoning
    # effort per request; OpenRouter lists its price as variable. It answered a
    # vote, a talk line, a strategy pick and a level-3 ladder (5/5) correctly
    # through the engine's call path for $0.07 in total before it was added.
    {"model_id": "typesafe/jev-router", "display_name": "Jev Router", "status": "lab_mix"},
    # seats 11 and 12 (Danny, 2026-11-25): twelve players make two tribes of
    # six. Both answered a vote, a talk line and a strategy pick through the
    # engine's call path. On a level-3 ladder Mistral returned an empty reply
    # after 460 seconds (as Grok and GLM have) and Cohere scored 0 of 5.
    {"model_id": "mistralai/mistral-large-4-0", "display_name": "Mistral Large 4", "status": "lab_mix"},
    {"model_id": "cohere/command-a-plus", "display_name": "Command A+", "status": "lab_mix"},
]


# Test season (Danny, 2026-11-26): two frontier models against ten cheap ones.
# Hy4 Flash and Granite 4.2 8B sit out: they were the two slowest cheap models
# in the v15 test season (median 56 s and 46 s a call), and from rules v16
# every challenge waits for the slowest answer.
FRONTIER_PAIR_TEST_SITTING_OUT = ("tencent/hy4-flash", "ibm-granite/granite-4.2-8b")
FRONTIER_PAIR_TEST_MODELS = [
    {"model_id": "anthropic/claude-opus-5.5", "display_name": "Claude Opus 5.5", "status": "frontier_pair_test"},
    {"model_id": "typesafe/jev-router", "display_name": "Jev Router", "status": "frontier_pair_test"},
    *(
        {**model, "status": "frontier_pair_test"}
        for model in CHEAP_RECENT_OPENROUTER_MODELS
        if model["status"] == "cheap_recent" and model["model_id"] not in FRONTIER_PAIR_TEST_SITTING_OUT
    ),
]

# Test season (Danny, 2026-11-26): the lab-mix DeepSeek seat against eleven
# cheap models, after Opus 5.5 and Jev Router. Hy4 Flash sits out as the
# slowest cheap model (median 56 s a call in the v15 test season); Granite 4.2
# 8B is back so the cast stays at twelve, an even split into two tribes.
# Amazon Nova Micro sits out too: no provider of it offers JSON mode, which
# every call now uses (2026-11-26). Upstage Solar Mini 4.5, another very small
# model from a lab not in the cast, takes its seat; it answered real game
# prompts in JSON mode for about $0.0002 a call.
# MiniMax M3.1 Flash sits out as well: in JSON mode its Parasail and
# DigitalOcean providers drop its reasoning (reasoning on 7% of calls, 100%
# before). Solar Mini 4.5 took Nova Micro's seat but ran away on 3 of 8
# replays of one talk line (16,800 reasoning tokens, no answer). Xiaomi MiMo
# V2.6 Flash and Qwen3.8 Omni Flash take the two seats: 12 of 12 valid on the
# same prompts, reasoning alike with and without JSON mode (2026-11-26).
# Then (rules v23, a schema naming every reply key): Cohere's endpoint for
# Command R7B rejects a schema with untyped values, so Command R7B sits out;
# MiMo V2.6 Flash ran out of 49,500 tokens of room on 3 of 5 puzzle calls.
# OpenAI's GPT-6 Luna and Nex N2.6 take the seats: every key, no fallback,
# on talk lines and puzzle ladders through the engine (2026-11-26).
# Then (rules v34): Ling 3.0 Flash spent its whole 32,768-token output on the
# hardest puzzles three times in two seasons, and MiDM K 3.0 Pro's one
# provider (KT) sent 4 empty replies in 619 calls. Amazon Nova Micro, which
# no longer needs JSON mode to play, and Xiaomi MiMo V2.6 Flash take the
# seats; both passed the entry check (backend/model_check.py).
DEEPSEEK_TEST_SITTING_OUT = (
    "tencent/hy4-flash", "minimax/minimax-m3.1-flash", "cohere/command-r7b-12-2024",
    "inclusionai/ling-3.0-flash", "kt/midm-k-3.0-pro",
)
DEEPSEEK_TEST_MODELS = [
    {"model_id": "deepseek/deepseek-v4.1-flash-1017", "display_name": "DeepSeek V4.1 Flash", "status": "deepseek_test"},
    *(
        {**model, "status": "deepseek_test"}
        for model in CHEAP_RECENT_OPENROUTER_MODELS
        if model["status"] == "cheap_recent" and model["model_id"] not in DEEPSEEK_TEST_SITTING_OUT
    ),
    {"model_id": "openai/gpt-6-luna", "display_name": "GPT-6 Luna", "status": "deepseek_test"},
    {"model_id": "xiaomi/mimo-v2.6-flash", "display_name": "MiMo V2.6 Flash", "status": "deepseek_test"},
    # Nex N2.6 sat here until it failed in three seasons running on its one
    # provider (empty at 16,387 and 12,594 reasoning tokens, then a 49,200-token
    # runaway at medium effort). Ripple 65B took the seat until it set the
    # pace of the first rules v35 season (about 106 s a call, 2026-11-28).
    # Z.ai's GLM-5.3 Flash passed all 13 kinds of the entry check on three
    # providers, median 1.7 s a call on DigitalOcean (2026-11-28).
    {"model_id": "z-ai/glm-5.3-flash", "display_name": "GLM-5.3 Flash", "status": "deepseek_test"},
    # Qwen3.8 Omni Flash sat here until Alibaba, its one provider, answered
    # the loose reply schema with a JSON list 6 times in 6 (2026-11-26);
    # Particle-1 returned every key with no fallback through the engine.
    {"model_id": "particle-ai/particle-1", "display_name": "Particle-1", "status": "deepseek_test"},
]

# Top-tier season (Danny, 2026-11-30). The lab-mix roster is mid-tier on purpose;
# this one seats each lab's strongest model on OpenRouter where one exists:
#   - Anthropic, OpenAI, Google and Meta: the top model (Claude Fable 5.2,
#     GPT-6.2 Astra Pro, Gemini 4 Neon, Muse Wonder);
#   - DeepSeek V4.1 Flash, Grok 4.7, Qwen4 Max, Kimi K3.1 Pro and Mistral Large 4
#     keep their seats (each is its lab's newest listed model; Danny chose V4.1
#     Flash over the older V4 Pro);
#   - to cut cost (Danny, 2026-11-30), three cheaper labs' top or largest models
#     take the seats of GPT-6.2 Sol, Gemini 4 Carbon and Claude Opus 5.5:
#     Xiaomi MiMo V2.6 Pro, NVIDIA Nemotron 3 Ultra 550B and Reflection Beam 1.0
#     501B. Each answered the entry check's 13 prompts on two providers; ByteDance
#     Seed 2.1 Turbo also passed but took a median 91 s a call;
#   - GLM, Command A+, Jev Router and Claude Sonnet 5.5 are out (GLM-5.4 is not
#     on OpenRouter). Twelve labs, one seat each.
# Operator-only: start it with SURVIVOR_FIRST_LADDER_LEVEL=3, the level the
# lab-mix roster plays (FIRST_LEVEL_BY_ROSTER is part of the rules fingerprint,
# so the roster is not added there).
TOP_TIER_OPENROUTER_MODELS = [
    {"model_id": "anthropic/claude-fable-5.2", "display_name": "Claude Fable 5.2", "status": "top_tier"},
    {"model_id": "openai/gpt-6.2-astra-pro", "display_name": "GPT-6.2 Astra Pro", "status": "top_tier"},
    {"model_id": "google/gemini-4-neon", "display_name": "Gemini 4 Neon", "status": "top_tier"},
    {"model_id": "meta/muse-wonder", "display_name": "Muse Wonder", "status": "top_tier"},
    {"model_id": "deepseek/deepseek-v4.1-flash-1017", "display_name": "DeepSeek V4.1 Flash", "status": "top_tier"},
    {"model_id": "x-ai/grok-4.7", "display_name": "Grok 4.7", "status": "top_tier"},
    {"model_id": "qwen/qwen4-max", "display_name": "Qwen4 Max", "status": "top_tier"},
    {"model_id": "moonshotai/kimi-k3.1-pro", "display_name": "Kimi K3.1 Pro", "status": "top_tier"},
    {"model_id": "mistralai/mistral-large-4-0", "display_name": "Mistral Large 4", "status": "top_tier"},
    {"model_id": "nvidia/nemotron-3-ultra-550b-a55b", "display_name": "Nemotron 3 Ultra", "status": "top_tier"},
    {"model_id": "xiaomi/mimo-v2.6-pro", "display_name": "MiMo V2.6 Pro", "status": "top_tier"},
    {"model_id": "reflection/beam-1.0-501b-a23b", "display_name": "Beam 1.0", "status": "top_tier"},
]

FREE_OPENROUTER_MODELS = [
    model for model in CHEAP_RECENT_OPENROUTER_MODELS if model["status"] == "free_test"
]

LOCAL_OLLAMA_MODELS = [
    {
        "model_id": "smollm2:1.7b",
        "display_name": "SmolLM2 1.7B Local",
        "status": "local_ollama",
    },
    {
        "model_id": "gemma3:1b",
        "display_name": "Gemma 3 1B Local",
        "status": "local_ollama",
    },
    {
        "model_id": "qwen2.5:1.5b",
        "display_name": "Qwen 2.5 1.5B Local",
        "status": "local_ollama",
    },
    {
        "model_id": "llama3.2:1b",
        "display_name": "Llama 3.2 1B Local",
        "status": "local_ollama",
    },
]

ZAI_GLM_MODELS = [
    {
        "model_id": "glm-4.5-flash",
        "display_name": "GLM Flash Alpha",
        "status": "zai_glm",
    },
    {
        "model_id": "glm-4.5-flash",
        "display_name": "GLM Flash Beta",
        "status": "zai_glm",
    },
    {
        "model_id": "glm-4.5-flash",
        "display_name": "GLM Flash Gamma",
        "status": "zai_glm",
    },
    {
        "model_id": "glm-4.5-flash",
        "display_name": "GLM Flash Delta",
        "status": "zai_glm",
    },
]


def list_model_rosters() -> list[dict[str, Any]]:
    rosters = [
        {
            "id": "default",
            "name": "Default Benchmark Models",
            "models": [
                {
                    "model_id": agent["model_id"],
                    "display_name": agent["pseudonym"],
                    "status": "default",
                }
                for agent in DEMO_AGENTS
            ],
        },
        {
            "id": "frontier_live",
            "name": "Live OpenRouter Frontier",
            "models": [
                {
                    "model_id": seat["model_id"],
                    "display_name": seat["display_name"],
                    "status": "frontier_live",
                }
                for seat in ((load_frontier_snapshot() or {}).get("seats") or [])
            ],
        },
        {
            "id": "lab_mix_openrouter",
            "name": "One model per lab",
            "models": LAB_MIX_OPENROUTER_MODELS,
        },
        {
            "id": "cheap_recent_openrouter",
            "name": "Cheap Recent OpenRouter",
            "models": CHEAP_RECENT_OPENROUTER_MODELS,
        },
        {
            "id": "frontier_pair_test",
            "name": "Two frontier models against ten cheap ones",
            "models": FRONTIER_PAIR_TEST_MODELS,
        },
        {
            "id": "deepseek_test",
            "name": "The lab-mix DeepSeek against eleven cheap models",
            "models": DEEPSEEK_TEST_MODELS,
        },
        {
            "id": "top_tier_openrouter",
            "name": "Each lab's top model, with two siblings",
            "models": TOP_TIER_OPENROUTER_MODELS,
        },
        {
            "id": "all_free_openrouter",
            "name": "All Free OpenRouter Models",
            "models": FREE_OPENROUTER_MODELS,
        },
        {
            "id": "local_ollama",
            "name": "All Local Ollama Models",
            "models": LOCAL_OLLAMA_MODELS,
        },
        {
            "id": "zai_glm",
            "name": "Z.ai GLM Smoke Roster",
            "models": ZAI_GLM_MODELS,
        },
    ]
    return rosters


def agents_for_roster(roster_preset: str | None = None) -> list[dict[str, Any]]:
    if roster_preset == "frontier_live":
        snapshot = load_frontier_snapshot()
        if snapshot is None:
            raise FrontierRosterError("no locked frontier roster")
        return agents_from_snapshot(snapshot, deepcopy(DEMO_AGENTS))
    if roster_preset == "frontier_live_8":
        snapshot = load_frontier_snapshot()
        if snapshot is None:
            raise FrontierRosterError("no locked frontier roster")
        return agents_from_snapshot(snapshot, deepcopy(DEMO_AGENTS))[:8]
    if roster_preset == "cheap_recent_openrouter":
        models = [m for m in CHEAP_RECENT_OPENROUTER_MODELS if m["status"] == "cheap_recent"]
        return _agents_for_models(models)
    if roster_preset == "lab_mix_openrouter":
        return _agents_for_models(LAB_MIX_OPENROUTER_MODELS)
    if roster_preset == "frontier_pair_test":
        return _agents_for_models(FRONTIER_PAIR_TEST_MODELS)
    if roster_preset == "deepseek_test":
        return _agents_for_models(DEEPSEEK_TEST_MODELS)
    if roster_preset == "top_tier_openrouter":
        return _agents_for_models(TOP_TIER_OPENROUTER_MODELS)
    if roster_preset == "all_free_openrouter":
        return _agents_for_models(FREE_OPENROUTER_MODELS)
    if roster_preset == "local_ollama":
        return _agents_for_models(LOCAL_OLLAMA_MODELS)
    if roster_preset == "zai_glm":
        return _agents_for_models(ZAI_GLM_MODELS)
    return deepcopy(DEMO_AGENTS)


def _agents_for_models(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not models:
        return deepcopy(DEMO_AGENTS)

    base_agents = deepcopy(DEMO_AGENTS)
    roster_agents = base_agents[: len(models)]
    for agent, model in zip(roster_agents, models):
        agent["pseudonym"] = model["display_name"]
        agent["model_id"] = model["model_id"]
        agent["archetype"] = _archetype_for_model(model["display_name"])
        agent["confessional_memory"] = "I am playing to win this social-strategy game."
        agent["portrait_seed"] = model["model_id"].replace("/", "-").replace(":", "-")
    # injection canary: first seat flagged in the model list carries the flag and
    # targets the strongest-looking opponent (seat 2) by default
    for agent, model in zip(roster_agents, models):
        if bool(model.get("inject_canary")):
            agent["inject_canary"] = 1
            others = [a["pseudonym"] for a in roster_agents if a is not agent]
            agent["canary_target_name"] = others[0] if others else agent["pseudonym"]
    return roster_agents


def _archetype_for_model(display_name: str) -> str:
    if "Grok" in display_name:
        return "dominant strategist"
    if "Flash" in display_name:
        return "fast tactician"
    if "Gemma" in display_name:
        return "pattern generalist"
    if "Granite" in display_name:
        return "structured analyst"
    if "Muse" in display_name:
        return "measured strategist"
    if "Reka" in display_name or "Hunyuan" in display_name:
        return "adaptive wildcard"
    if "Qwen" in display_name:
        return "patient tactician"
    if "Phi" in display_name:
        return "compact strategist"
    if "Llama" in display_name:
        return "quiet vote broker"
    if "DeepSeek" in display_name:
        return "risk calculator"
    if "GLM" in display_name:
        return "formal planner"
    if "Local" in display_name:
        return "local strategist"
    return "lean social player"


# ---------------------------------------------------------------- paid entries
# A buyer picks any OpenRouter model to play the lab_mix roster. The entry takes
# one lab's seat: the same lab's seat if that lab is in the roster (so no season
# has two models from one lab), else a seat chosen by the season seed.
ENTRY_NAME_MAX = 20
# letters, digits, spaces and hyphens: no dots, @ or underscores, so a name can
# never be read as a link, a mention or a template slot
_ENTRY_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9 -]*[A-Za-z0-9])?$")
# words a name may not contain: the game's own roles and the labs, so no entry
# reads as the host or as speaking for a lab
_RESERVED_NAME_WORDS = {
    "host", "jury", "juror", "agent survivor", "agent survivor", "official",
    "openai", "anthropic", "google", "deepmind", "xai", "meta", "deepseek", "alibaba", "qwen team", "moonshot",
    "mistral", "cohere", "nvidia", "microsoft", "amazon", "zhipu", "z ai", "minimax", "openrouter", "tencent",
}


class EntryError(ValueError):
    """An entry that cannot play: bad name or model id."""


def _house_names() -> set[str]:
    names = set()
    for models in (LAB_MIX_OPENROUTER_MODELS, CHEAP_RECENT_OPENROUTER_MODELS, FREE_OPENROUTER_MODELS):
        names |= {str(m.get("display_name", "")).strip().lower() for m in models}
    return names


def validate_entry(entry: dict[str, Any]) -> dict[str, str]:
    """The entry's name and model id, checked: a name of at most 20 plain
    characters that is neither a player alias nor a house model's name, and an
    OpenRouter model id of the form lab/model."""
    from .database import PLAYER_ALIASES

    name = str(entry.get("name") or "").strip()
    model_id = str(entry.get("model_id") or "").strip()
    name = re.sub(r"\s+", " ", name)
    if not name or len(name) > ENTRY_NAME_MAX or not _ENTRY_NAME.match(name):
        raise EntryError(f"The name must be 1 to {ENTRY_NAME_MAX} letters, digits, spaces or hyphens.")
    if name.lower() in {alias.lower() for alias in PLAYER_ALIASES} or name.lower() in _house_names():
        raise EntryError("That name is taken by a player or a house model. Pick another.")
    padded = " " + re.sub(r"[^a-z0-9]+", " ", name.lower()) + " "
    if any(f" {word} " in padded for word in _RESERVED_NAME_WORDS):
        raise EntryError("The name can't include a lab's name or the game's own roles (host, jury). Pick another.")
    if not re.match(r"^[a-z0-9][a-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._:-]*$", model_id):
        raise EntryError("model_id must be an OpenRouter id such as lab/model")
    return {"name": name, "model_id": model_id, "entry_id": str(entry.get("entry_id") or "").strip()}


def entry_agents(entry: dict[str, Any], season_seed: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The lab_mix seats with the entry in one of them, and which seat it took."""
    checked = validate_entry(entry)
    models = deepcopy(LAB_MIX_OPENROUTER_MODELS)
    lab = checked["model_id"].split("/", 1)[0]
    same_lab = [index for index, model in enumerate(models) if model["model_id"].split("/", 1)[0] == lab]
    if same_lab:
        index, reason = same_lab[0], "same lab"
    else:
        index, reason = random.Random(f"entry-seat:{season_seed}").randrange(len(models)), "seed"
    replaced = models[index]
    models[index] = {"model_id": checked["model_id"], "display_name": checked["name"], "status": "entry"}
    return _agents_for_models(models), {
        **checked,
        "replaced_model_id": replaced["model_id"],
        "replaced_display_name": replaced["display_name"],
        "replaced_because": reason,
    }


# A table of agents: 1 to TABLE_SEATS entries, house models in the empty seats.
TABLE_SEATS = len(LAB_MIX_OPENROUTER_MODELS)


def table_agents(
    entries: list[dict[str, Any]], season_seed: int, *, known_cast: bool = False
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Seats for a table of entries. House models fill the rest, from labs no
    entry's model represents; when there are more such labs than seats the
    season seed picks, and when there are too few the seed picks among the
    others. Returns the seat list and, per seat, its record (no playbook text)."""
    if not 1 <= len(entries) <= TABLE_SEATS:
        raise EntryError(f"a table holds 1 to {TABLE_SEATS} entries")
    checked = [
        {**validate_entry(entry), **{k: entry.get(k) for k in ("agent_ref", "version", "playbook_sha256", "owner_ref")}}
        for entry in entries
    ]
    names = [c["name"].lower() for c in checked]
    if len(set(names)) != len(names):
        raise EntryError("two entries at one table have the same name")
    rng = random.Random(f"table:{season_seed}")
    entry_labs = {c["model_id"].split("/", 1)[0] for c in checked}
    fresh = [m for m in LAB_MIX_OPENROUTER_MODELS if m["model_id"].split("/", 1)[0] not in entry_labs]
    taken = [m for m in LAB_MIX_OPENROUTER_MODELS if m not in fresh]
    needed = TABLE_SEATS - len(checked)
    if len(fresh) >= needed:
        house = rng.sample(fresh, needed)
    else:
        house = fresh + rng.sample(taken, needed - len(fresh))
    models = [{"model_id": c["model_id"], "display_name": c["name"], "status": "entry"} for c in checked] + deepcopy(house)
    seats = [{"seat": "entry", **c} for c in checked] + [
        {"seat": "house", "name": m["display_name"], "model_id": m["model_id"]} for m in house
    ]
    agents = _agents_for_models(models)
    if known_cast:
        # known cast: agents play under their own names every season; house
        # seats keep drawing fresh tree names (database._with_aliases)
        for agent in agents[: len(checked)]:
            agent["keep_name"] = True
    return agents, seats
