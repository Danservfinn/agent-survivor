"""Entry check: can a model play Agent Survivor, and on which providers?

    python3 -m backend.model_check <model_id> [--providers A,B] [--max-providers 6] [--write-pins]

Sends the same thirteen real prompts (backend/fixtures/model_check_prompts.json.gz,
one per kind of call: vote, talk choice, talk line, whisper, round plan, game
plan, notebook, tribe huddle, auction, and the game moves: lowest unique
number, two-thirds guess, battlefield split, minority side) through the engine's own request path to each provider of the model,
one provider at a time. A call passes when the reply is usable as sent: valid
against its schema on the first answer, with no fallback beyond a retry after
a provider error. A provider passes when every call does and the model, if it
reasons, reasoned on at least three calls in four. The model can play when at
least one provider passes; --write-pins keeps the fastest passing providers
(up to four) in backend/provider_pins.json.

JSON mode and structured outputs are not required: a model whose providers
offer neither is checked by the engine's own validator like any other, and
plays if its replies hold up (rules v33). Before this check, faulty providers
were found one season at a time (Krea answered DeepSeek V4.1 Flash with no
reasoning, Google let GPT-6 Luna leave out a key, 2026-11-26/27).
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import live_cost
from . import openrouter_client as oc
from . import reply_types

FIXTURES = Path(__file__).with_name("fixtures") / "model_check_prompts.json.gz"
ENDPOINTS_URL = "https://openrouter.ai/api/v1/models/{model}/endpoints"
# a provider retry after a provider error is not the model's fault and not a
# failure of the provider's service quality on its own
ALLOWED_FALLBACKS = ("transient_retry",)
MIN_REASONING_SHARE = 0.75
# A model's own lab serves it as designed. The newest Claude and GPT models reason
# adaptively, only when a call needs it: on its own lab's endpoint Claude Fable 5.2
# reasoned on 1 of 13 check calls and GPT-6.2 Astra on 1 of 13, and in the first
# frontier season Claude Sonnet 5.5 reasoned on 8% of calls and GPT-6.2 Sol on 46%
# (2026-11-30). The reasoning-share rule catches a third party that drops reasoning;
# it is not applied to the lab's own endpoint.
FIRST_PARTY = {"anthropic": ("Anthropic",), "openai": ("OpenAI",), "google": ("Google", "Google AI Studio")}


def load_cases() -> list[dict[str, Any]]:
    with gzip.open(FIXTURES, "rt") as fh:
        return json.load(fh)["cases"]


def eligible_providers(model_id: str, limit: int | None = 6) -> list[dict[str, Any]]:
    """The model's providers at an allowed precision, most reliable first."""
    url = ENDPOINTS_URL.format(model=model_id)
    with urllib.request.urlopen(url, timeout=30) as response:
        endpoints = json.loads(response.read().decode("utf-8"))["data"]["endpoints"]
    allowed = set(oc.PROVIDER_ROUTING["quantizations"])
    seen: dict[str, dict[str, Any]] = {}
    for endpoint in endpoints:
        name = endpoint.get("provider_name")
        if not name or name in seen or (endpoint.get("quantization") or "unknown") not in allowed:
            continue
        params = set(endpoint.get("supported_parameters") or [])
        seen[name] = {
            "provider": name,
            "uptime_1d": endpoint.get("uptime_last_1d"),
            "json_mode": "response_format" in params,
            "structured_outputs": "structured_outputs" in params,
            "reasoning": "reasoning" in params,
        }
    ranked = sorted(seen.values(), key=lambda e: -(e["uptime_1d"] or 0))
    return ranked if limit is None else ranked[:limit]


def provider_format(info: dict[str, Any]) -> str:
    """The strongest reply format a provider honours."""
    return "schema" if info.get("structured_outputs") else "json" if info.get("json_mode") else "none"


def _payload(model_id: str, provider: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model_id,
        "messages": case["messages"],
        "max_tokens": case.get("max_tokens") or 800,
        "_providers": [provider["provider"]],
        "_format": provider_format(provider),
        "_schema_hints": case.get("hints") or {},
    }
    if case.get("reply_keys"):
        payload["_reply_keys"] = case["reply_keys"]
    if case.get("reasoning_room"):
        payload["_reasoning_room"] = case["reasoning_room"]
    return payload


def check_call(model_id: str, provider: dict[str, Any], case: dict[str, Any], api_key: str) -> dict[str, Any]:
    """One prompt to one provider: whether the reply was usable as sent."""
    payload = _payload(model_id, provider, case)
    started = time.perf_counter()
    result: dict[str, Any] = {"kind": case["kind"], "provider": provider["provider"]}
    try:
        response = oc._post_chat_completion(payload, api_key)
    except BaseException as exc:  # noqa: BLE001 - an unreachable provider is a failure, not a crash
        return {**result, "ok": False, "why": f"{type(exc).__name__}: {str(exc)[:160]}", "seconds": round(time.perf_counter() - started, 1)}
    fallbacks = [f for f in response.get("_fallbacks") or [] if not f.startswith(ALLOWED_FALLBACKS)]
    keys, schema = oc._reply_contract(payload)
    found = oc._reply_problems(response, schema) if schema else []
    usage = response.get("usage") or {}
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    why = "; ".join(fallbacks[:2] + found[:2])
    return {
        **result,
        "ok": not fallbacks and not found,
        "why": why,
        "seconds": round(time.perf_counter() - started, 1),
        "reasoning_tokens": reasoning,
        "cost": float(usage.get("cost") or 0),
        "served_by": response.get("provider"),
    }


def first_party(model_id: str, provider: str) -> bool:
    return provider in FIRST_PARTY.get(model_id.split("/", 1)[0], ())


def check_model(
    model_id: str,
    providers: list[str] | None = None,
    max_providers: int | None = 6,
    kinds: list[str] | None = None,
    api_key: str | None = None,
    max_workers: int = 16,
    reply_format: str | None = None,
) -> dict[str, Any]:
    """reply_format "json": check with JSON mode even where a provider takes a schema (Claude
    Fable 5.2 returned empty replies to two prompts under the strict schema and answered them in
    JSON mode, 2026-11-30); the pin then records "json" for that provider."""
    api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is required")
    live_cost.get_pricing_table()
    reasons = bool(live_cost.supports(model_id, "reasoning"))
    listed = eligible_providers(model_id, limit=None if providers else max_providers)
    if providers:
        listed = [p for p in listed if p["provider"] in providers]
    if reply_format == "json":
        listed = [{**p, "structured_outputs": False} for p in listed]
    cases = [c for c in load_cases() if not kinds or c["kind"] in kinds]
    jobs = [(p, case) for p in listed for case in cases]
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        calls = list(pool.map(lambda job: check_call(model_id, job[0], job[1], api_key), jobs))
    report: dict[str, Any] = {"model": model_id, "reasons": reasons, "checked": time.strftime("%Y-%m-%d"), "providers": {}}
    for info in listed:
        mine = [c for c in calls if c["provider"] == info["provider"]]
        failures = [f"{c['kind']}: {c['why']}" for c in mine if not c["ok"]]
        reasoned = [c for c in mine if c.get("reasoning_tokens")]
        if reasons and mine and len(reasoned) < MIN_REASONING_SHARE * len(mine) and not first_party(model_id, info["provider"]):
            failures.append(f"reasoned on only {len(reasoned)} of {len(mine)} calls")
        report["providers"][info["provider"]] = {
            **info,
            "passed": sum(c["ok"] for c in mine),
            "of": len(mine),
            "ok": bool(mine) and not failures,
            "failures": failures,
            "median_s": round(statistics.median(c["seconds"] for c in mine), 1) if mine else None,
            "format": provider_format(info),
            "cost": round(sum(c.get("cost") or 0 for c in mine), 4),
        }
    passing = sorted((p for p in report["providers"].values() if p["ok"]), key=lambda p: p["median_s"] or 0)
    report["passing"] = [p["provider"] for p in passing]
    report["ok"] = bool(passing)
    report["cost"] = round(sum(c.get("cost") or 0 for c in calls), 4)
    return report


def write_pins(report: dict[str, Any], max_providers: int = 4, path: Path | None = None) -> list[str]:
    """Keep the fastest passing providers for the model; a model with none is unpinned."""
    path = path or oc.PROVIDER_PINS_PATH
    data = json.loads(path.read_text()) if path.exists() else {"models": {}}
    chosen = report["passing"][:max_providers]
    entry = {
        "providers": chosen,
        "formats": {name: report["providers"][name]["format"] for name in chosen},
        "failed": {name: "; ".join(p["failures"])[:300] for name, p in report["providers"].items() if not p["ok"]},
        "checked": report["checked"],
    }
    if chosen:
        data.setdefault("models", {})[report["model"]] = entry
    else:
        data.setdefault("models", {}).pop(report["model"], None)
    path.write_text(json.dumps(data, indent=2) + "\n")
    return chosen


def _print(report: dict[str, Any]) -> None:
    print(f"{report['model']}  reasons={report['reasons']}  can play: {'YES' if report['ok'] else 'NO'}  cost ${report['cost']:.3f}")
    for name, p in report["providers"].items():
        flags = ",".join(f for f in ("json_mode", "structured_outputs") if p[f]) or "no JSON mode"
        print(f"  {'PASS' if p['ok'] else 'FAIL'} {name:20s} {p['passed']}/{p['of']}  median {p['median_s']}s  [{flags}]")
        for failure in p["failures"][:4]:
            print(f"       - {failure}")
    print(f"  passing, fastest first: {', '.join(report['passing']) or 'none'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Can a model play Agent Survivor, and on which providers?")
    parser.add_argument("model")
    parser.add_argument("--providers", help="comma-separated provider names to check (default: the most reliable)")
    parser.add_argument("--max-providers", type=int, default=6, help="how many providers to check when none are named")
    parser.add_argument("--kinds", help="comma-separated call kinds (default: all thirteen)")
    parser.add_argument("--write-pins", action="store_true", help="keep the fastest passing providers in provider_pins.json")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    parser.add_argument("--format", choices=("json",), help="check in JSON mode even where a provider takes a schema")
    args = parser.parse_args(argv)
    report = check_model(
        args.model,
        providers=args.providers.split(",") if args.providers else None,
        max_providers=args.max_providers,
        kinds=args.kinds.split(",") if args.kinds else None,
        reply_format=args.format,
    )
    print(json.dumps(report, indent=2)) if args.json else _print(report)
    if args.write_pins:
        print("pinned:", ", ".join(write_pins(report)) or "none (model removed from pins)")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
