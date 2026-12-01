"""Record the exact prompt and reply of every model call in a season.

The Methodology page shows readers and builders the real text a model is
given and what it answered. Replies were always stored; prompts were not.
While a season runs, `recording(season_dir)` wraps
openrouter_client._post_chat_completion, the one function every model call
passes through, and appends one JSON line per call to prompts.jsonl in the
season folder. At the end the file is compressed to prompts.jsonl.gz.

What is kept: the model, the messages sent (with any owner's private playbook
replaced by its sha256 fingerprint), the reply with its `think` field
removed (players are told their private reasoning is never kept), the finish
reason, the model's answering time, and the provider's usage record (token
counts and cost, numbers only) with the call id. A reply that cannot be parsed
is kept as written (reply_raw), with the parser's message: from rules v17 no
reply carries private reasoning, and a slip that does not repeat cannot be
traced without its text (before 2026-11-26 only its length was kept). Any API
key that appears is replaced with [redacted]. Nothing is written to the season
database, so the game itself is unchanged by recording.
"""

from __future__ import annotations

import contextvars
import gzip
import json
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

LOG_NAME = "prompts.jsonl"
GZ_NAME = "prompts.jsonl.gz"

_lock = threading.Lock()


def _playbook_pattern() -> re.Pattern[str]:
    """An owner's playbook block, as backend/playbooks.py writes it into an entry seat's prompt."""
    from .playbooks import BEGIN, END

    head = re.escape(BEGIN).replace(re.escape("{sha}"), r"(?P<sha>[0-9a-f]{64})")
    return re.compile(head + r".*?" + re.escape(END), re.S)


def redact_playbooks(text: str) -> str:
    """Replace every owner's playbook with its fingerprint: prompts.jsonl.gz is public, playbooks are not."""
    return _playbook_pattern().sub(lambda m: f"[private playbook, sha256 {m.group('sha')}]", text)
_STEP = re.compile(r"^This step: (.+)$", re.M)
# private-writing calls (notebook, profiles, plans) name their player in a block, not a line
_PLAYER_BLOCK = re.compile(r'Player:\n\{\n\s*"agent_id": "([^"]+)"')
# a step name for calls whose prompt has no "This step:" line (the strategy judges)
_STEP_LABEL: "contextvars.ContextVar[str | None]" = contextvars.ContextVar("prompt_log_step", default=None)


@contextmanager
def labelled(step: str) -> Iterator[None]:
    """Calls made inside the block are logged with this step name when their prompt names none."""
    token = _STEP_LABEL.set(step)
    try:
        yield
    finally:
        _STEP_LABEL.reset(token)


def agent_of(entry: dict[str, Any], by_alias: dict[str, str]) -> str | None:
    """The agent id a logged call was made for: by the player name it was logged
    under, else by the Player block in its prompt. None for the host and judges."""
    aid = by_alias.get(entry.get("player") or "")
    if aid:
        return aid
    if entry.get("step") == "strategy_judge":
        return None
    for message in entry.get("messages") or []:
        content = message.get("content")
        if message.get("role") == "user" and isinstance(content, str):
            found = _PLAYER_BLOCK.search(content)
            if found:
                return found.group(1)
    return None
_PLAYER = re.compile(r"\bYou are ([A-Z][a-z]+)(?:, a (?:player|juror)\b|\. You have just been voted out)")
_SECRET_ENV = ("OPENROUTER_API_KEY", "ZAI_API_KEY", "GLM_API_KEY")
# key-shaped strings, whatever their source
KEY_SHAPES = re.compile(rb"sk-or-v1-[A-Za-z0-9]{20,}|sk-ant-[A-Za-z0-9_-]{20,}|sk-proj-[A-Za-z0-9_-]{20,}|Bearer [A-Za-z0-9._-]{20,}")


def _scrub(text: str) -> str:
    for name in _SECRET_ENV:
        secret = os.environ.get(name)
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def _clean_reply(content: Any) -> dict[str, Any]:
    """The reply without its private reasoning; one that cannot be read is kept as written."""
    from .openrouter_client import _parse_json_content

    if not isinstance(content, str) or not content.strip():
        return {"reply": None}
    try:
        parsed = _parse_json_content(content)
    except Exception as exc:  # noqa: BLE001 - any unreadable reply is withheld, not raised
        # the parser's message names the problem and its position
        # ("Expecting ',' delimiter: line 3 column 41 (char 97)"); the text shows why
        return {"reply": None, "reply_unreadable_chars": len(content), "reply_error": _parse_error(exc), "reply_raw": _scrub(content)}
    if not isinstance(parsed, dict):
        return {"reply": None, "reply_unreadable_chars": len(content), "reply_raw": _scrub(content)}
    parsed.pop("think", None)
    # "strict": the reply was valid JSON as sent; "lenient": it needed the
    # parser's repairs (a code fence, comments, a stray quote...). A season
    # should need none (2026-11-26).
    try:
        strict = isinstance(json.loads(content), dict)
    except ValueError:
        strict = False
    return {"reply": parsed, "parse": "strict" if strict else "lenient"}


def _parse_error(exc: Exception) -> str:
    import json as _json

    if isinstance(exc, _json.JSONDecodeError):
        return f"{exc.msg} at line {exc.lineno} column {exc.colno} (char {exc.pos})"
    return type(exc).__name__


def _labels(messages: list[dict[str, Any]]) -> dict[str, str | None]:
    text = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
    step = _STEP.search(text)
    player = _PLAYER.search(text)
    return {"step": step.group(1).strip() if step else _STEP_LABEL.get(), "player": player.group(1) if player else None}


def _entry(payload: dict[str, Any], response: dict[str, Any] | None, error: BaseException | None) -> dict[str, Any]:
    messages = payload.get("messages") or []
    entry: dict[str, Any] = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "model": payload.get("model"),
        **_labels(messages),
        "max_tokens": payload.get("max_tokens"),
        "messages": messages,
    }
    if error is not None:
        entry["error"] = type(error).__name__
        return entry
    choice = ((response or {}).get("choices") or [{}])[0]
    entry.update(_clean_reply((choice.get("message") or {}).get("content")))
    entry["finish_reason"] = choice.get("finish_reason")
    # fallbacks the request needed (openrouter_client._post_chat_completion):
    # double room, reasoning off, a transient retry, a provider hold...
    entry["fallbacks"] = list((response or {}).get("_fallbacks") or [])
    entry["model_ms"] = (response or {}).get("_model_ms")
    # what the provider billed for the call, so a report can show measured cost
    usage = (response or {}).get("usage")
    if isinstance(usage, dict):
        entry["usage"] = _numbers(usage)
    if isinstance((response or {}).get("id"), str):
        entry["id"] = response["id"][:120]
    return entry


def _numbers(value: dict[str, Any]) -> dict[str, Any]:
    """Only the numeric parts of a usage record (token counts, cost), nested one level."""
    out: dict[str, Any] = {}
    for key, item in value.items():
        if isinstance(item, bool):
            continue
        if isinstance(item, (int, float)):
            out[key] = item
        elif isinstance(item, dict):
            inner = {k: v for k, v in item.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
            if inner:
                out[key] = inner
    return out


def _write(path: Path, entry: dict[str, Any]) -> None:
    for message in entry.get("messages") or []:
        if isinstance(message.get("content"), str):
            message["content"] = redact_playbooks(message["content"])
    line = _scrub(json.dumps(entry, ensure_ascii=False))
    with _lock, path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def wrap(post: Callable[..., dict[str, Any]], path: Path) -> Callable[..., dict[str, Any]]:
    def logged(payload: dict[str, Any], api_key: str | None) -> dict[str, Any]:
        try:
            response = post(payload, api_key)
        except BaseException as exc:  # recorded, then raised unchanged
            try:
                _write(path, _entry(payload, None, exc))
            finally:
                raise
        try:
            from . import season_run

            season_run.heartbeat()  # the supervisor sees a long step is still working
        except Exception:  # noqa: BLE001 - never stops a season
            pass
        try:
            _write(path, _entry(payload, response, None))
        except Exception as exc:  # noqa: BLE001 - recording must never stop a season
            print(f"prompt log: could not record a call: {type(exc).__name__}")
        return response

    logged.__wrapped__ = post  # type: ignore[attr-defined]
    return logged


def compress(season_dir: Path) -> Path | None:
    raw = season_dir / LOG_NAME
    if not raw.exists():
        return None
    target = season_dir / GZ_NAME
    partial = season_dir / (GZ_NAME + ".partial")
    with raw.open("rb") as src, gzip.open(partial, "wb") as dst:
        shutil.copyfileobj(src, dst)
    raw.unlink()
    os.replace(partial, target)  # a crash between these two leaves .partial, which reopen() keeps
    return target


def reopen(season_dir: Path) -> None:
    """A resumed season keeps one log: unpack the compressed calls of its earlier
    runs ahead of any plain lines a killed run left, so the order stays true."""
    season_dir = Path(season_dir)
    packed, plain = season_dir / GZ_NAME, season_dir / LOG_NAME
    partial = season_dir / (GZ_NAME + ".partial")
    if partial.exists():
        if plain.exists():
            partial.unlink()  # compressing was cut short; the plain log is still whole
        else:
            os.replace(partial, packed)  # cut short after the plain log was removed
    if not packed.exists():
        return
    merged = season_dir / (LOG_NAME + ".merging")
    with merged.open("wb") as dst:
        with gzip.open(packed, "rb") as src:
            shutil.copyfileobj(src, dst)
        if plain.exists():
            with plain.open("rb") as src:
                shutil.copyfileobj(src, dst)
    os.replace(merged, plain)
    packed.unlink()


@contextmanager
def recording(season_dir: Path) -> Iterator[Path]:
    """Record every model call made inside the block to season_dir/prompts.jsonl
    (appended to: a resumed season continues its earlier runs' log)."""
    from . import openrouter_client

    reopen(Path(season_dir))
    path = Path(season_dir) / LOG_NAME
    original = openrouter_client._post_chat_completion
    openrouter_client._post_chat_completion = wrap(original, path)
    try:
        yield path
    finally:
        openrouter_client._post_chat_completion = original
        try:
            compress(Path(season_dir))
        except OSError as exc:
            print(f"prompt log: could not compress: {exc}")


def has_key_shapes(path: Path) -> bool:
    """True when a file holds anything shaped like an API key or bearer token (checked before it is offered for download)."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as handle:  # type: ignore[operator]
        tail = b""
        while chunk := handle.read(1 << 20):
            if KEY_SHAPES.search(tail + chunk):
                return True
            tail = chunk[-200:]
    return False


def totals(season_dir: Path | str) -> dict[str, Any] | None:
    """Every model call of a season and what the providers billed for them,
    from its prompt log (players, private writing, puzzles and host alike).
    The one source for a season's call count and cost on the report and the
    history page; None for a season with no log."""
    season_dir = Path(season_dir)
    plain, packed = season_dir / "prompts.jsonl", season_dir / "prompts.jsonl.gz"
    path = plain if plain.exists() else packed if packed.exists() else None
    if path is None:
        return None
    calls, billed = 0, 0.0
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            calls += 1
            billed += float((entry.get("usage") or {}).get("cost") or 0)
    return {"calls": calls, "billed_usd": round(billed, 4)}
