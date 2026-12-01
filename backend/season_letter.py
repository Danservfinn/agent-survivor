"""The season letter: the readable account that leads a season's report.

A letter is a reviewed Markdown file, backend/letters/<season folder>.md: a
short front matter (title, issue), an opening, then `## ` sections of
paragraphs and `- ` lists, with **bold** and [links](https://...). It is
written by a person or drafted by a model and read by Danny before it is
committed; either way it reaches a report only through `check`:

- every number in it must be one of the figures season_insights.collect
  computed from the season data, and
- every quotation of three or more words must appear word for word in the
  season's own record.

A letter that fails is left out of the report and the problems are printed:
data is never faked (AGENTS.md). Limits of the check: it knows a number is
one the data produced, not that the sentence around it uses it rightly, and
small numbers (a 2, a 5) match many figures. The reading before commit
covers those.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from . import season_insights

LETTERS_DIR = Path(__file__).resolve().parent / "letters"
# A line `{{embed: <part>}}` (or `{{embed: players <model>, <model>}}`) places that part
# of the report under the letter's text at that point: the letter is the report, and
# each section carries the record that backs it. Parts not placed follow, as "The record".
EMBEDS = ("leaderboard", "moments", "players", "finale", "rounds", "insights", "character", "profiles", "method", "chart", "scene")
# `{{embed: chart <name>}}` places one chart of the Insights block (remediation D1)
CHARTS = ("index-parts", "profile", "index-cost", "cost", "challenges", "blocs")
_EMBED = re.compile(r"^\{\{\s*embed:\s*([a-z]+)\s*(.*?)\s*\}\}$")
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
_QUOTE = re.compile(r'"([^"\n]{3,400})"')
_LINK = re.compile(r"\[([^\]]+)\]\((https://[^\s)]+|#[\w-]+)\)")
_INLINE = re.compile(r"\*\*(.+?)\*\*|\[([^\]]+)\]\((https://[^\s)]+|#[\w-]+)\)")


def path_for(season_dir: Path | str) -> Path:
    return LETTERS_DIR / f"{Path(season_dir).name}.md"


def _plain(text: str) -> str:
    """Typographic quotes and dashes as their plain forms, spaces collapsed."""
    for a, b in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("–", "-"), ("—", "-"), ("−", "-")):
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", text)


def _spans(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    pos = 0
    for match in _INLINE.finditer(text):
        if match.start() > pos:
            out.append({"text": text[pos:match.start()]})
        if match.group(1) is not None:
            out.append({"text": match.group(1), "bold": True})
        else:
            out.append({"text": match.group(2), "href": match.group(3)})
        pos = match.end()
    if pos < len(text):
        out.append({"text": text[pos:]})
    return out


_NUMBERED = re.compile(r"^\d+\.\s+")


def _blocks(lines: list[str]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    paragraph: list[str] = []
    items: list[str] = []
    ordered = [False]  # the list being collected is numbered ("1. ") rather than bulleted

    def flush() -> None:
        if paragraph:
            blocks.append({"type": "p", "spans": _spans(" ".join(paragraph))})
            paragraph.clear()
        if items:
            blocks.append({"type": "ol" if ordered[0] else "ul", "items": [_spans(item) for item in items]})
            items.clear()

    for line in lines:
        stripped = line.strip()
        embed = _EMBED.match(stripped)
        if embed:
            flush()
            if embed.group(1) == "chart":
                blocks.append({"type": "embed", "name": "chart", "chart": embed.group(2).strip(), "models": []})
                continue
            if embed.group(1) == "scene":
                # an illustration of a key scene, shown inline where the marker stands (backend/scene_art.py)
                blocks.append({"type": "scene", "scene": embed.group(2).strip()})
                continue
            models = [m.strip() for m in embed.group(2).split(",") if m.strip()]
            blocks.append({"type": "embed", "name": embed.group(1), "models": models})
            continue
        if not stripped:
            flush()
        elif stripped.startswith("- ") or _NUMBERED.match(stripped):
            numbered = not stripped.startswith("- ")
            if paragraph or (items and numbered != ordered[0]):
                flush()
            ordered[0] = numbered
            items.append(_NUMBERED.sub("", stripped, count=1).strip() if numbered else stripped[2:].strip())
        else:
            if items:
                flush()
            paragraph.append(stripped)
    flush()
    return blocks


def parse(markdown: str) -> dict[str, Any]:
    """{"title", "issue", "intro": blocks, "sections": [{"title", "blocks"}]}."""
    meta: dict[str, str] = {}
    body = markdown
    if markdown.startswith("---"):
        head, _, body = markdown[3:].partition("\n---")
        for line in head.strip().splitlines():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    intro: list[str] = []
    sections: list[dict[str, Any]] = []
    current = intro
    for line in body.strip().splitlines():
        if line.startswith("## "):
            sections.append({"title": line[3:].strip(), "lines": []})
            current = sections[-1]["lines"]
        else:
            current.append(line)
    try:
        issue = int(meta.get("issue", ""))
    except ValueError:
        issue = None
    try:
        season = int(meta.get("season", ""))
    except ValueError:
        season = None
    return {
        "title": meta.get("title") or "The season letter",
        "issue": issue,
        "season": season,
        # "season": figures from this season alone; "pool" (default): every finished season with its roster
        "scope": "season" if meta.get("scope") == "season" else "pool",
        "intro": _blocks(intro),
        "sections": [{"title": s["title"], "blocks": _blocks(s["lines"])} for s in sections],
    }


NUMBER_WORDS = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
) if n >= 2}
_NUMBER_WORD = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b")


def allowed_numbers(facts: Any) -> set[str]:
    """Every figure in the facts, in each form a letter may write it."""
    out: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, int):
            out.update({str(abs(value)), f"{abs(value):,}"})
        elif isinstance(value, float):
            out.update({f"{abs(value):g}", f"{abs(value):.1f}", f"{abs(value):.2f}"})
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(facts)
    return out


def season_text(season_dir: Path | str) -> str:
    """Everything said or written in the season, as one searchable text."""
    parts: list[str] = []
    queries = (
        "SELECT dialogue, subtitle, payload FROM StoryEvents",
        "SELECT profile FROM PlayerProfiles",
        "SELECT rationale FROM JuryVotes",
        "SELECT line_text FROM GroupDiscussionParticipants",
        "SELECT text FROM Confessionals",
        "SELECT text FROM Strategies",
        "SELECT plan FROM PrivatePlans",
        "SELECT plan FROM GamePlans",
    )
    with closing(sqlite3.connect(f"file:{Path(season_dir) / 'season.db'}?mode=ro", uri=True)) as conn:
        for sql in queries:
            try:
                rows = conn.execute(sql).fetchall()
            except sqlite3.OperationalError:
                continue
            for row in rows:
                for cell in row:
                    if not cell:
                        continue
                    text = str(cell)
                    if text[:1] in "{[":
                        try:
                            text = json.dumps(json.loads(text), ensure_ascii=False)
                        except ValueError:
                            pass
                    parts.append(text)
    return _plain(" \n ".join(parts))


def check(markdown: str, facts: dict[str, Any], season_dir: Path | str, names: list[str] | None = None) -> list[str]:
    """What stops this letter from being published; empty when nothing does."""
    problems: list[str] = []
    body = markdown.split("\n---", 1)[-1]
    known = set(names or [])
    kept_lines = []
    for line in body.splitlines():
        embed = _EMBED.match(line.strip())
        if not embed:
            kept_lines.append(line)
            continue
        if embed.group(1) not in EMBEDS:
            problems.append(f"the report has no part named {embed.group(1)!r} to place ({', '.join(EMBEDS)})")
        if embed.group(1) == "chart":
            if embed.group(2).strip() not in CHARTS:
                problems.append(f"the report has no chart named {embed.group(2).strip()!r} ({', '.join(CHARTS)})")
            continue
        if embed.group(1) == "scene":
            from .scene_art import SCENE_IDS

            if embed.group(2).strip() not in SCENE_IDS and not re.fullmatch(r"round-\d{1,2}", embed.group(2).strip()):
                problems.append(f"there is no scene named {embed.group(2).strip()!r} ({', '.join(SCENE_IDS)})")
            continue
        for model in (m.strip() for m in embed.group(2).split(",") if m.strip()):
            if embed.group(1) != "players":
                problems.append(f"only players takes model names ({line.strip()})")
            elif known and model not in known:
                problems.append(f"no player named {model!r} in this season")
    text = _plain(_LINK.sub(lambda m: m.group(1), "\n".join(kept_lines)))
    # model names carry digits (GPT-6 Luna, DeepSeek V4.1 Flash): they are names, not figures
    for name in sorted(set(names or []) | set((facts.get("careers") or {})), key=len, reverse=True):
        text = text.replace(name, " ")
    allowed = allowed_numbers(facts)
    for token in sorted(set(_NUMBER.findall(text))):
        if token not in allowed and token.replace(",", "") not in allowed:
            problems.append(f"the number {token} is not a figure the season data produced")
    # a count written as a word is a figure too ("eight votes"); "one" is left out, as it is
    # mostly not a count ("one job", "one game")
    # words inside a quotation are the record's own, checked word for word below
    for word in sorted(set(_NUMBER_WORD.findall(_QUOTE.sub(" ", text).lower()))):
        if str(NUMBER_WORDS[word]) not in allowed:
            problems.append(f"the number {word} ({NUMBER_WORDS[word]}) is not a figure the season data produced")
    record = season_text(season_dir)
    for quote in _QUOTE.findall(text):
        if len(quote.split()) < 3 or "___" in quote:
            continue  # a single word or a fill-in-the-blank cue, not a quotation
        if quote.strip() not in record:
            problems.append(f'the quotation "{quote[:60]}" is not in the season\'s record word for word')
    return problems


def for_report(season_dir: Path | str, seasons_dir: Path | str, report: dict[str, Any]) -> dict[str, Any] | None:
    """The parsed letter for this season's report, or None when there is none or it fails its check."""
    source = path_for(season_dir)
    if not source.exists():
        return None
    markdown = source.read_text()
    facts = season_insights.collect(seasons_dir, season_dir, report, scope=parse(markdown)["scope"])
    problems = check(markdown, facts, season_dir, list((report.get("names") or {}).values()))
    if problems:
        print(f"season letter for {Path(season_dir).name} left out of the report:")
        for problem in problems:
            print(f"  - {problem}")
        return None
    letter = parse(markdown)
    letter["basis"] = facts.get("basis") or {}
    return letter
