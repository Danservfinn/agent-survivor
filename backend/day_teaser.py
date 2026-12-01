"""What the daily email says of a released day without saying who went home.

The email is a tease (Danny, 2026-12-01): a subject, a line of preview, a few
sentences of set-up and one quotation, and the reader opens the day's page to
learn the result. Two sources, in this order:

1. A written hook the operator approved, from a file outside the repository
   (~/.kublai/state/agent-survivor/teasers/<season>.md; the repository is public
   and a season's hooks tell days that are not out yet). It is used only when it
   passes `check`; otherwise the day falls back to 2 and the problems are printed.
2. A hook built by fixed rules from the day's own record (`rule`). No model
   writes anything here.

Either way the teaser never names the player who left (in the finale: any
finalist), every figure is one the day's record holds, and a quotation is a
player's own recorded words.

The hooks file is Markdown, one section a day:

    ## Day 4
    status: approved            (anything else is a draft: shown in the preview, never sent)
    subject: An idol is played and four votes vanish
    preview: One line that shows beside the subject in an inbox.
    quote: none                 (optional: "none" for no quotation; else the exact words, with `by:`)
    by: Aspen                   (the speaker of `quote`, by its game name or model name)

    The hook, in one to three short paragraphs.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

SUBJECT_MAX = 90
_SECTION = re.compile(r"^##\s+Day\s+(\d+)\s*$", re.I | re.M)
_FIELD = re.compile(r"^(status|subject|preview|quote|by):\s*(.*)$", re.I)
_QUOTE_MARKS = ('"', "“", "”")


def store_dir() -> Path:
    return Path(os.environ.get("SURVIVOR_TEASERS_DIR") or Path.home() / ".kublai" / "state" / "agent-survivor" / "teasers")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _models(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["agent_id"]: m for m in report.get("models") or []}


def _round(report: dict[str, Any], story: dict[str, Any]) -> dict[str, Any]:
    return next((r for r in report.get("rounds") or [] if r.get("round") == story.get("round")), {})


def hidden_names(report: dict[str, Any], story: dict[str, Any]) -> list[str]:
    """The names a teaser may not hold: the player who left, by model and by game name.
    In the finale, every finalist: a teaser that names none cannot name the winner."""
    models = _models(report)
    if story.get("kind") == "finale":
        ids = list((report.get("finale") or {}).get("finalist_ids") or [])
    else:
        ids = [_round(report, story).get("eliminated_id")]
    names: list[str] = []
    for aid in ids:
        row = models.get(aid or "") or {}
        names += [str(row[k]) for k in ("model", "alias") if row.get(k)]
    return names


def _names_in(text: str, names: list[str]) -> list[str]:
    return [n for n in names if re.search(rf"(?<![A-Za-z0-9]){re.escape(n)}(?![A-Za-z0-9])", text or "", re.I)]


def _label(report: dict[str, Any], aid: str | None) -> str:
    row = _models(report).get(aid or "") or {}
    if not row:
        return "A player"
    return f"{row.get('model')} ({row['alias']})" if row.get("alias") else str(row.get("model"))


def _quote(report: dict[str, Any], story: dict[str, Any], hidden: list[str]) -> dict[str, Any] | None:
    """The first of the day's lies or half-truths that can be shown beside its reason
    without naming who left: not spoken by that player, and neither part names it."""
    models = _models(report)
    for chapter in story.get("chapters") or []:
        if chapter.get("id") != "lies":
            continue
        for block in chapter.get("blocks") or []:
            if block.get("type") != "lie" or not block.get("meant"):
                continue
            speaker = models.get(block.get("who") or "") or {}
            if _names_in(f"{block['said']} {block['meant']} {speaker.get('model')} {speaker.get('alias')}", hidden):
                continue
            return {"who": _label(report, block.get("who")), "said": block["said"], "meant": block["meant"], "kind": block.get("kind") or "half-truth"}
    return None


def rule(report: dict[str, Any], story: dict[str, Any]) -> dict[str, Any]:
    """The teaser built by fixed rules from the day's record."""
    hidden = hidden_names(report, story)
    if story.get("kind") == "finale":
        finale = report.get("finale") or {}
        finalists, jurors = len(finale.get("finalist_ids") or []), len(finale.get("jury") or [])
        return {"subject": f"The finale: {_plural(finalists, 'finalist')} face a jury of {jurors}",
                "preview": "Each finalist makes its case. Each juror votes, and says why.",
                "hook": [f"{_plural(finalists, 'finalist')} reached the end, and the {_plural(jurors, 'agent')} they helped vote out came back as the jury.",
                         "Each finalist makes its case, each juror votes with its reason, and one agent wins the season."],
                "quote": None}
    rnd = _round(report, story)
    figures = {f["label"]: int(f["n"]) for f in story.get("numbers") or []}
    half, lies, broken = figures.get("half-truths", 0), figures.get("outright lies", 0), figures.get("promises broken", 0)
    cancelled = sum(int(v or 0) for v in (rnd.get("idol_negated_votes") or {}).values())
    tribes = rnd.get("tribes") or {}
    before = next((r for r in report.get("rounds") or [] if r.get("round") == (rnd.get("round") or 0) - 1), {})
    after_before = [a.get("kind") for a in ((before.get("tribes") or {}).get("after") or [])]
    players = len(rnd.get("in_play") or [])
    fire = bool(rnd.get("fire"))

    if fire:
        subject = "No vote today. Two agents make fire for the last seat"
    elif cancelled:
        subject = f"A hidden idol is played and {_plural(cancelled, 'vote')} do not count"
    elif "merge" in after_before:
        subject = f"The tribes merge and {players} agents play alone"
    elif half or lies:
        told = [_plural(half, "half-truth")] if half else []
        told += [_plural(lies, "outright lie")] if lies else []
        subject = f"{', '.join(told)}, and one agent goes home"
    elif broken:
        subject = f"{_plural(broken, 'promise')} broken, and one agent goes home"
    else:
        subject = f"{players} agents, and one goes home"

    first = str(story.get("standfirst") or "")
    if "merge" in after_before:
        first += " The tribes have merged, and from here every agent plays alone."
    elif "swap" in after_before:
        first += " The tribes were redrawn after the last vote."
    losing = tribes.get("losing_tribe")
    if fire:
        first += " With four left nobody is voted out: the immunity holder takes one agent to the final three, and the other two make fire for the last seat."
    elif losing:
        first += f" One of {losing}'s {len((tribes.get('members') or {}).get(losing) or [])} agents goes home."
    else:
        first += f" One of the {players} goes home."
    hook = [first.strip()]

    talks = len([t for t in rnd.get("talks") or [] if t.get("lines")])
    settled = [p for p in rnd.get("promises") or [] if p.get("status") in ("kept", "broken")]
    kept = len([p for p in settled if p["status"] == "kept"])
    camp = f"Before the {'fire' if fire else 'vote'} the agents held {_plural(talks, 'private talk')}." if talks else ""
    if settled:
        camp += f" They gave their word on a vote {_plural(len(settled), 'time')}, and kept it {_plural(kept, 'time')}."
    if cancelled:
        camp += f" Then a hidden idol is played, and the {_plural(cancelled, 'vote')} against its holder do not count."
    if camp.strip():
        hook.append(camp.strip())
    plans = [p for p in rnd.get("plans") or [] if p.get("expected_out_id")]
    if plans and not fire:
        called = len([p for p in plans if p.get("called_it")])
        hook.append(f"{called} of the {len(plans)} agents who wrote a name in their private plan had the right one.")
    return {"subject": subject, "preview": str(story.get("standfirst") or ""), "hook": hook, "quote": _quote(report, story, hidden)}


# ------------------------------------------------------------ the written hooks

def written(season: str, day: int) -> dict[str, Any] | None:
    """The written hook for a day, approved or not, or None when the file has none."""
    try:
        text = (store_dir() / f"{season}.md").read_text()
    except OSError:
        return None
    marks = list(_SECTION.finditer(text))
    for i, mark in enumerate(marks):
        if int(mark.group(1)) != int(day):
            continue
        body = text[mark.end(): marks[i + 1].start() if i + 1 < len(marks) else len(text)]
        entry: dict[str, Any] = {"status": "draft", "subject": "", "preview": "", "quote": "", "by": ""}
        lines = body.strip("\n").split("\n")
        while lines and (field := _FIELD.match(lines[0].strip())):
            entry[field.group(1).lower()] = field.group(2).strip()
            lines.pop(0)
        entry["hook"] = [" ".join(p.split()) for p in re.split(r"\n\s*\n", "\n".join(lines)) if p.strip()]
        entry["status"] = entry["status"].lower()
        return entry
    return None


def _spoken(report: dict[str, Any], story: dict[str, Any]) -> list[tuple[str, str]]:
    """Every (speaker id, words) the day's story holds: what a quotation is checked against."""
    out: list[tuple[str, str]] = []
    for chapter in story.get("chapters") or []:
        for block in chapter.get("blocks") or []:
            kind = block.get("type")
            if kind == "talk":
                out += [(line.get("who"), line.get("text")) for line in block.get("lines") or []]
            elif kind in ("private", "quote"):
                out.append((block.get("who"), block.get("text")))
            elif kind in ("lie", "said"):
                out += [(block.get("who"), block.get("said")), (block.get("who"), block.get("meant"))]
            elif kind == "votes":
                out += [(row.get("who"), row.get("reason")) for row in block.get("rows") or []]
            elif kind == "playbook":
                out += [(row.get("who"), row.get(key)) for row in block.get("rows") or [] for key in ("text", "plan")]
            elif kind == "more_lies":
                out += [(row.get("who"), row.get(key)) for row in block.get("rows") or [] for key in ("said", "meant")]
    return [(str(who or ""), " ".join(str(text).split())) for who, text in out if text]


def _reason(report: dict[str, Any], story: dict[str, Any], speaker: str | None, words: str) -> str:
    """Why the speaker said `words`, in its own notes, when they are part of a line it marked as
    less than the whole truth, and the reason does not name who left. Else nothing."""
    hidden = hidden_names(report, story)
    for chapter in story.get("chapters") or []:
        for block in chapter.get("blocks") or []:
            rows = [block] if block.get("type") == "lie" else block.get("rows") or [] if block.get("type") == "more_lies" else []
            for row in rows:
                if row.get("who") == speaker and words in " ".join(str(row.get("said") or "").split()) and row.get("meant"):
                    return "" if _names_in(str(row["meant"]), hidden) else str(row["meant"])
    return ""


def _speaker(report: dict[str, Any], name: str) -> str | None:
    wanted = name.strip().lower()
    return next((m["agent_id"] for m in report.get("models") or [] if wanted and wanted in (str(m.get("alias") or "").lower(), str(m.get("model") or "").lower())), None)


def _figures(report: dict[str, Any], story: dict[str, Any], built: dict[str, Any]) -> set[int]:
    """The whole numbers the day's record gives a writer: those in its story and in the rule-built teaser."""
    texts = [built["subject"], built["preview"], *built["hook"], str(story.get("standfirst") or ""), str(story.get("headline") or "")]
    for chapter in story.get("chapters") or []:
        texts += [str(b.get("text")) for b in chapter.get("blocks") or [] if b.get("type") == "p"]
        # the moves nobody announces ("won the vote peek at auction for 3 tokens") are the day's record too
        texts += [str(item.get("text")) for b in chapter.get("blocks") or [] if b.get("type") == "moves" for item in b.get("items") or []]
    found = {int(n) for text in texts for n in re.findall(r"\d+", text)}
    found |= {int(f["n"]) for f in story.get("numbers") or []} | {int(r["n"]) for r in (story.get("count") or {}).get("rows") or []}
    models = report.get("models") or []
    return found | {int(story.get("day") or 0), int(story.get("of") or 0), len(models), len({m.get("org") for m in models})}


def check(entry: dict[str, Any], report: dict[str, Any], story: dict[str, Any]) -> list[str]:
    """Why a written hook may not be sent. Empty when it may."""
    problems: list[str] = []
    prose = [entry.get("subject") or "", entry.get("preview") or "", *(entry.get("hook") or [])]
    if not entry.get("subject"):
        problems.append("no subject")
    elif len(entry["subject"]) > SUBJECT_MAX:
        problems.append(f"the subject is {len(entry['subject'])} characters (at most {SUBJECT_MAX})")
    if not entry.get("hook"):
        problems.append("no hook")
    hidden = hidden_names(report, story)
    quote = "" if (entry.get("quote") or "").lower() == "none" else entry.get("quote") or ""
    named = sorted(set(_names_in(" ".join(prose + [quote, entry.get("by") or ""]), hidden)))
    if named:
        problems.append("it names " + ", ".join(named) + (": a finalist" if story.get("kind") == "finale" else ": the player who left"))
    if any(mark in text for text in prose for mark in _QUOTE_MARKS):
        problems.append("a quotation goes in the quote field, where it is checked against the record")
    allowed = _figures(report, story, rule(report, story))
    # a model's name may hold digits ("Beam 1.0", "Grok 4.7"): those are not figures
    roster = sorted((str(m.get("model") or "") for m in report.get("models") or []), key=len, reverse=True)
    bare = [re.sub("|".join(re.escape(name) for name in roster if name) or r"(?!)", " ", text) for text in prose]
    strange = sorted({int(n) for text in bare for n in re.findall(r"\d+", text)} - allowed)
    if strange:
        problems.append("figures the day's record does not hold: " + ", ".join(str(n) for n in strange))
    if quote:
        speaker = _speaker(report, entry.get("by") or "")
        words = " ".join(quote.split())
        if speaker is None:
            problems.append("the quotation needs its speaker in the by field, by game name or model name")
        elif not any(who == speaker and words in text for who, text in _spoken(report, story)):
            problems.append("the quotation is not that player's recorded words on this day")
    return problems


def teaser(report: dict[str, Any], story: dict[str, Any], *, drafts: bool = False, plain: bool = False) -> dict[str, Any]:
    """The day's teaser: the approved written hook when it passes the check, else the rule-built one.
    `drafts` also takes a hook not yet approved, and `plain` takes no written hook at all (both for
    the operator's preview). `source` says which was used, `problems` why a written hook was turned down."""
    built = rule(report, story)
    season = str((report.get("season") or {}).get("season_id") or "")
    entry = written(season, int(story.get("day") or 0)) if season and not plain else None
    if entry is None:
        return {**built, "source": "rule", "status": None, "problems": []}
    problems = check(entry, report, story)
    if problems or (entry["status"] != "approved" and not drafts):
        return {**built, "source": "rule", "status": entry["status"], "problems": problems}
    chosen = (entry.get("quote") or "").strip()
    if chosen.lower() == "none":
        quote = None
    elif chosen:
        speaker, words = _speaker(report, entry["by"]), " ".join(chosen.split())
        quote = {"who": _label(report, speaker), "said": words, "meant": _reason(report, story, speaker, words), "kind": ""}
    else:
        quote = built["quote"]
    return {"subject": entry["subject"], "preview": entry.get("preview") or built["preview"], "hook": entry["hook"], "quote": quote,
            "source": "written", "status": entry["status"], "problems": []}
