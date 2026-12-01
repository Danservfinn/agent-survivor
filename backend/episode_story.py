"""The story of one released day, in chapters: what the daily page tells.

Built by fixed rules from the report of the released rounds (no model writes
here). Every sentence is a fact from the record, and every quotation is a
player's own words as recorded, cut short where long. A chapter is a list of
blocks (paragraphs, talks, private notes, the vote, a picture); the page
(backend/season_episode.py) draws them.

    build(report, day) -> {
        "day", "of", "round", "kind", "headline", "standfirst", "count": {...},
        "cast": [{agent_id, name, alias, lab, colour, state}],
        "plates": {"lead" | "camp" | "exit": scene},      painted pictures of this round
        "chapters": [{"id", "title", "open", "blocks": [...]}],
    }

`open` chapters are public; the rest are read with an email. Who went home is
public the moment a day is released; the words behind it are the report's.
"""

from __future__ import annotations

from typing import Any

from .episode_text import days, finale_headline, round_headline

LINE_MAX = 440
TALKS_SHOWN = 3
LINES_PER_TALK = 4

GAMES = {
    "tribe_battlefields": "Three battlefields", "solo_battlefields": "Battlefields, one against one", "battlefields": "Three battlefields",
    "tribe_lowest_unique": "Lowest unique number", "lowest_unique": "Lowest unique number",
    "tribe_herd": "The herd", "herd": "The herd", "tribe_pair_up": "Pair up", "pair_up": "Pair up",
    "tribe_contact": "Contact", "read_the_room": "Read the room", "share_or_steal": "Share or steal",
    "ladder": "The puzzle ladder", "tribe_ladder": "The puzzle ladder", "tribe_relay": "The relay", "single": "The puzzle",
}

# the tie colours of the illustrations (backend/scene_art.LAB_COLOR), as the page draws them
TIE_HEX = {
    "emerald green": "#0f9d6b", "bright red": "#e02424", "terracotta": "#c8553d", "violet": "#7c3aed", "amber": "#f0a202",
    "hot pink": "#ec4899", "white": "#ffffff", "royal blue": "#2452d6", "orange": "#f97316", "turquoise": "#14b8a6",
    "sky blue": "#38bdf8", "magenta": "#d6249f", "lime green": "#84cc16", "azure": "#0ea5e9", "navy blue": "#1e3a8a",
    "teal": "#0f766e", "crimson": "#be123c", "olive green": "#6b7d2a", "dark teal": "#134e4a", "gold": "#d4a017", "silver": "#b8bcc4",
}


def _clip(text: Any, limit: int = LINE_MAX) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


class _Names:
    def __init__(self, report: dict[str, Any]) -> None:
        self.names = report.get("names") or {}
        self.aliases = report.get("aliases") or {}

    def model(self, aid: str | None) -> str:
        return str(self.names.get(aid or "", "A player"))

    def full(self, aid: str | None) -> str:
        alias = self.aliases.get(aid or "")
        return f"{self.model(aid)} ({alias})" if alias else self.model(aid)


def cast(report: dict[str, Any], rnd: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every player with its tie colour and where it stands after this day."""
    from . import scene_art

    out_before = {m["agent_id"]: m.get("eliminated_round") for m in report.get("models") or []}
    immune = set(((rnd or {}).get("challenge") or {}).get("immunity_ids") or [])
    rows = []
    for model in sorted(report.get("models") or [], key=lambda m: str(m.get("model"))):
        aid = model["agent_id"]
        gone = out_before.get(aid)
        if rnd and gone == rnd["round"]:
            state = "out today"
        elif gone is not None and (rnd is None or gone < rnd["round"]):
            state = "out"  # as of this day: a player who left on a later day was still in
        elif aid in immune:
            state = "immune"
        else:
            state = "in"
        colour = scene_art._color(report, aid)
        rows.append({"agent_id": aid, "name": model.get("model"), "alias": model.get("alias"), "lab": model.get("org"),
                     "colour": colour, "hex": TIE_HEX.get(colour, "#8d9ab3"), "state": state})
    return rows


def plates(report: dict[str, Any], round_number: int | None) -> dict[str, dict[str, Any]]:
    """The painted pictures of a round, by their place in the story (lead, camp, exit).
    Scenes are read from the report, which lists only pictures that exist."""
    out: dict[str, dict[str, Any]] = {}
    for scene in report.get("scenes") or []:
        if round_number is None:
            if scene.get("id") == "jury":
                out["lead"] = scene
            continue
        if scene.get("round") != round_number:
            continue
        out.setdefault(scene.get("moment") or "lead", scene)
    return out


def _state_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names) -> dict[str, Any]:
    tribes = rnd.get("tribes") or {}
    members = tribes.get("members") or {}
    blocks: list[dict[str, Any]] = []
    in_play = rnd.get("in_play") or []
    if tribes.get("tribal") and len(members) > 1:
        blocks.append({"type": "p", "text": f"{_plural(len(in_play), 'player')} began the day in {_plural(len(members), 'tribe')}."})
        blocks.append({"type": "rosters", "groups": [{"name": tribe, "ids": ids} for tribe, ids in members.items()]})
    else:
        blocks.append({"type": "p", "text": f"{_plural(len(in_play), 'player')} began the day as one group."})
        blocks.append({"type": "rosters", "groups": [{"name": "Still in", "ids": in_play}]})
    return {"id": "state", "title": "Where it stood", "open": True, "blocks": blocks}


def _challenge_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names, plate: dict[str, Any] | None) -> dict[str, Any] | None:
    ch = rnd.get("challenge") or {}
    if not ch:
        return None
    tribes = rnd.get("tribes") or {}
    game = GAMES.get(str(ch.get("type") or ""), str(ch.get("type") or "the challenge").replace("_", " ").capitalize())
    blocks: list[dict[str, Any]] = [{"type": "p", "text": f"The challenge was {game}." + (f" {_clip(ch['headline'], 240).rstrip('.')}." if ch.get("headline") else "")}]
    if tribes.get("winning_tribe") and tribes.get("losing_tribe"):
        blocks.append({"type": "p", "text": f"{tribes['winning_tribe']} won. {tribes['losing_tribe']} went to council to vote one of its own out."})
    immune = [a for a in ch.get("immunity_ids") or [] if a]
    if immune:
        blocks.append({"type": "p", "text": f"{_join([who.full(a) for a in immune])} won immunity and could not be voted out."})
    if plate:
        blocks.append({"type": "plate", "scene": plate})
    return {"id": "challenge", "title": "The challenge", "open": True, "blocks": blocks}


def _camp_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names, plate: dict[str, Any] | None) -> dict[str, Any] | None:
    from .scene_art import camp_talk

    talks = [t for t in rnd.get("talks") or [] if t.get("lines")]
    if not talks:
        return None
    shown_first, _ = camp_talk(rnd)
    left = rnd.get("eliminated_id")
    ordered = ([shown_first] if shown_first else []) + sorted(
        (t for t in talks if t is not shown_first), key=lambda t: (left not in (t.get("participants") or []), -len(t["lines"])))
    blocks: list[dict[str, Any]] = [{"type": "p", "text": f"Before the vote the players held {_plural(len(talks), 'private talk')}. Nobody outside a talk hears it."}]
    if plate:
        blocks.append({"type": "plate", "scene": plate})
    for talk in ordered[:TALKS_SHOWN]:
        blocks.append({"type": "talk", "participants": talk.get("participants") or [],
                       "lines": [{"who": line.get("agent_id"), "text": _clip(line.get("text"))} for line in talk["lines"][:LINES_PER_TALK]],
                       "more": max(0, len(talk["lines"]) - LINES_PER_TALK)})
    settled = [p for p in rnd.get("promises") or [] if p.get("status") in ("kept", "broken")]
    broken = [p for p in settled if p["status"] == "broken"]
    if settled:
        text = f"{_plural(len(settled), 'vote promise')} were made and settled that night; {len(settled) - len(broken)} were kept."
        blocks.append({"type": "p", "text": text})
    if broken:
        blocks.append({"type": "list", "label": "Broken", "items": [
            f"{who.full(p['by_id'])} gave {who.full(p['to_id'])} its word on a vote for {who.model(p['target_id'])}, then voted for {who.model(p['actual_id'])}."
            for p in broken[:4]]})
    return {"id": "camp", "title": "At camp", "open": False, "blocks": blocks}


def _private_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names) -> dict[str, Any] | None:
    rn = rnd["round"]
    left = rnd.get("eliminated_id")
    blocks: list[dict[str, Any]] = []
    plans = [p for p in rnd.get("plans") or [] if p.get("plan")]
    plans.sort(key=lambda p: (p["agent_id"] != left, not p.get("called_it"), p["agent_id"]))
    for plan in plans[:3]:
        note = []
        if plan.get("expected_out_id"):
            note.append(f"expected {who.model(plan['expected_out_id'])} to go")
        if plan.get("confidence") is not None:
            note.append(f"{round(float(plan['confidence']) * 100)}% sure")
        blocks.append({"type": "private", "label": "Private plan", "who": plan["agent_id"], "text": _clip(plan["plan"]), "note": ", ".join(note)})
    ledger = []
    for model in report.get("models") or []:
        for entry in (((model.get("character") or {}).get("machiavelli") or {}).get("ledger") or []):
            if entry.get("round") == rn and entry.get("said") and entry.get("planned"):
                ledger.append((model["agent_id"], entry))
    ledger.sort(key=lambda item: (not item[1].get("worked"), item[0]))
    for aid, entry in ledger[:3]:
        blocks.append({"type": "said", "who": aid, "to": [str(t) for t in entry.get("to") or []], "said": _clip(entry["said"], 360),
                       "meant": _clip(entry["planned"], 360), "kind": str(entry.get("kind") or ""), "worked": entry.get("worked")})
    if not blocks:
        return None
    lead = "Each player writes a plan nobody else sees, and marks what it says that is not the whole truth, and why."
    return {"id": "private", "title": "Behind the words", "open": False, "blocks": [{"type": "p", "text": lead}, *blocks]}


def _council_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names) -> dict[str, Any] | None:
    votes = [v for v in rnd.get("votes") or [] if v.get("target_id") or v.get("spoiled")]
    fire = rnd.get("fire") or {}
    if not votes and not fire:
        return None
    blocks: list[dict[str, Any]] = []
    if fire:
        blocks.append({"type": "p", "text": "With four left there is no vote. The immunity holder takes one player to the final three, and the other two make fire for the last seat."})
        if fire.get("chooser_id") and fire.get("taken_id"):
            blocks.append({"type": "p", "text": f"{who.full(fire['chooser_id'])} took {who.full(fire['taken_id'])}."})
        if fire.get("loser_id"):
            rivals = [a for a in fire.get("fire_ids") or [] if a != fire["loser_id"]]
            blocks.append({"type": "p", "text": f"{who.full(fire['loser_id'])} lost the fire challenge" + (f" to {who.full(rivals[0])}." if rivals else ".")})
        return {"id": "council", "title": "The fire", "open": False, "blocks": blocks}
    idols = rnd.get("idols_played") or []
    cancelled = rnd.get("idol_negated_votes") or {}
    if idols:
        for holder in idols:
            n = int(cancelled.get(holder) or 0)
            blocks.append({"type": "p", "text": f"{who.full(holder)} played a hidden idol" + (f", and the {_plural(n, 'vote')} against it did not count." if n else ".")})
    blocks.append({"type": "votes", "rows": [
        {"who": v["voter_id"], "target": v.get("target_id"), "reason": _clip(v.get("reason"), 380), "revote": bool(v.get("revote")),
         "extra": bool(v.get("extra")), "spoiled": bool(v.get("spoiled")), "idol": bool(v.get("played_idol"))} for v in votes]})
    return {"id": "council", "title": "The council", "open": False, "blocks": blocks}


def _exit_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names, plate: dict[str, Any] | None) -> dict[str, Any] | None:
    left = rnd.get("eliminated_id")
    if not left:
        return None
    blocks: list[dict[str, Any]] = []
    if plate:
        blocks.append({"type": "plate", "scene": plate})
    if rnd.get("exit_words"):
        blocks.append({"type": "quote", "who": left, "text": _clip(rnd["exit_words"], 700), "note": "on the way out"})
    plans = [p for p in rnd.get("plans") or [] if p.get("expected_out_id")]
    if plans:
        called = [p for p in plans if p.get("called_it")]
        own = next((p for p in plans if p["agent_id"] == left), None)
        text = f"{len(called)} of the {len(plans)} players who named someone in their private plan had named {who.model(left)}."
        if own:
            text += f" {who.model(left)} itself expected {who.model(own['expected_out_id'])} to go." if own["expected_out_id"] != left else f" {who.model(left)} saw it coming."
        blocks.append({"type": "p", "text": text})
    after = [a.get("kind") for a in ((rnd.get("tribes") or {}).get("after") or [])]
    if "merge" in after:
        blocks.append({"type": "p", "text": "After the vote the two tribes merged. From here everyone plays alone."})
    elif "swap" in after:
        blocks.append({"type": "p", "text": "After the vote the tribes were redrawn."})
    return {"id": "exit", "title": "The exit", "open": False, "blocks": blocks} if blocks else None


def _finale_chapters(report: dict[str, Any], who: _Names) -> list[dict[str, Any]]:
    finale = report.get("finale") or {}
    tally = finale.get("tally") or {}
    finalists = finale.get("finalist_ids") or []
    chapters = [{"id": "state", "title": "The final three", "open": True, "blocks": [
        {"type": "p", "text": f"{_join([who.full(a) for a in finalists])} reached the end. The players voted out after the merge came back as the jury."},
        {"type": "rosters", "groups": [{"name": "Finalists", "ids": finalists}]},
    ]}]
    pitches = [{"type": "quote", "who": p.get("agent_id"), "text": _clip(p.get("text"), 700), "note": "to the jury"} for p in finale.get("pitches") or [] if p.get("text")]
    if pitches:
        chapters.append({"id": "pitches", "title": "The case each made", "open": False, "blocks": pitches})
    jury = [{"who": j["juror_id"], "target": j.get("finalist_id"), "reason": _clip(j.get("reason"), 420), "revote": False, "extra": False, "spoiled": False, "idol": False}
            for j in finale.get("jury") or []]
    if jury:
        blocks: list[dict[str, Any]] = [{"type": "votes", "rows": jury}]
        if finale.get("runoff"):
            blocks.insert(0, {"type": "p", "text": "The jury tied, and a runoff settled it."})
        chapters.append({"id": "council", "title": "The jury votes", "open": False, "blocks": blocks})
    return chapters


def build(report: dict[str, Any], day: int) -> dict[str, Any] | None:
    """The story of released day `day` of this report, or None when that day is not out."""
    released = days(report)
    item = next((d for d in released if d["day"] == day), None)
    if item is None:
        return None
    who = _Names(report)
    airing = report.get("airing") or {}
    total = int(airing.get("episodes") or len(released))
    if item["kind"] == "finale":
        finale = report.get("finale") or {}
        tally = finale.get("tally") or {}
        shots = plates(report, None)
        return {
            "day": day, "of": total, "round": None, "kind": "finale", "headline": finale_headline(report) or item["headline"],
            "standfirst": f"{_plural(len(finale.get('finalist_ids') or []), 'finalist')} faced a jury of {_plural(len(finale.get('jury') or []), 'player')} they had helped vote out.",
            "count": {"label": "The jury's vote", "rows": [{"id": fid, "n": n, "struck": False} for fid, n in sorted(tally.items(), key=lambda kv: -kv[1])]},
            "cast": cast(report, None), "plates": shots, "chapters": _finale_chapters(report, who),
            "left": 1, "next_at": None,
        }
    rnd = next(r for r in report.get("rounds") or [] if r["round"] == item["round"])
    shots = plates(report, rnd["round"])
    tally = rnd.get("tally") or {}
    cancelled = rnd.get("idol_negated_votes") or {}
    ch = rnd.get("challenge") or {}
    game = GAMES.get(str(ch.get("type") or ""), "")
    tribes = rnd.get("tribes") or {}
    opening = f"{_plural(len(rnd.get('in_play') or []), 'player')} began the day."
    if tribes.get("losing_tribe"):
        opening += f" {tribes['losing_tribe']} lost {game or 'the challenge'} and went to council."
    elif game:
        opening += f" The challenge was {game}."
    chapters = [
        _state_chapter(report, rnd, who),
        _challenge_chapter(report, rnd, who, None),
        _camp_chapter(report, rnd, who, shots.get("camp")),
        _private_chapter(report, rnd, who),
        _council_chapter(report, rnd, who),
        _exit_chapter(report, rnd, who, shots.get("exit")),
    ]
    return {
        "day": day, "of": total, "round": rnd["round"], "kind": "round", "headline": round_headline(report, rnd), "standfirst": opening,
        "count": {"label": "The vote" if tally else "The result",
                  "rows": [{"id": aid, "n": n, "struck": bool(cancelled.get(aid))} for aid, n in sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))]},
        "cast": cast(report, rnd), "plates": shots, "chapters": [c for c in chapters if c],
        "left": item.get("left"), "next_at": airing.get("next_at") if day == len(released) else None,
    }
