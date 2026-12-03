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
    """Text on one line, cut at `limit`. A line the record itself holds cut short
    (the engine keeps a capped copy) is marked with an ellipsis too."""
    text = " ".join(str(text or "").split())
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    if len(text) > 200 and text[-1] not in ".!?…\"'’”)]":
        return text + "…"
    return text


def _sentence(text: str) -> str:
    """A line that follows a full stop starts with a capital (a challenge's headline may not: "no number was picked ...")."""
    return text[:1].upper() + text[1:]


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


# --------------------------------------------------------------- the schemes
LIE_KINDS = {"half": "half-truth", "lie": "lie"}
LIES_SHOWN = 6


def _json(value: Any, default: Any) -> Any:
    import json

    try:
        parsed = json.loads(value) if isinstance(value, str) and value else default
    except ValueError:
        return default
    return default if parsed is None else parsed


def round_moves(db: Any, round_number: int, report: dict[str, Any]) -> dict[str, Any]:
    """Everything a round's record holds about how the players worked each other:
    strategy notes, statements a player marked as not the whole truth (with its own
    reason and the vote it wanted), eavesdropping, idol hunts, the auction, vote
    peeks, ballots shown, challenge moves with their reasons, immunity decisions and
    who turned on whom. Read only from `db`, the shown folder's own database, so a
    cut copy can never reach past its last round. Tables an older season lacks are skipped."""
    import sqlite3
    from contextlib import closing
    from pathlib import Path

    rn = int(round_number)
    out: dict[str, Any] = {"strategies": [], "lies": [], "statements": 0, "spying": [], "idols": [], "auction": [], "peeks": [],
                           "shown": [], "challenge_moves": [], "immunity": [], "turns": []}
    if db is None or not Path(db).exists():
        return out
    rnd = next((r for r in report.get("rounds") or [] if r["round"] == rn), {})
    left = rnd.get("eliminated_id")

    def rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        try:
            return conn.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            return []

    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        # the strategy a player went into the day with. A round's own note is written after
        # its vote (the notebook step), so it knows how the day ended: show the one rewritten
        # the night before, and on day one the game plan written before the first round
        if rn > 1:
            for row in rows(conn, "SELECT agent_id, text FROM Strategies WHERE round = ? ORDER BY id", (rn - 1,)):
                if row["text"]:
                    out["strategies"].append({"who": row["agent_id"], "text": _clip(row["text"], 900)})
        else:
            for row in rows(conn, "SELECT agent_id, plan FROM GamePlans WHERE round = 1 ORDER BY id"):
                plan = _json(row["plan"], {})
                text = (plan.get("how_to_win") or plan.get("identity")) if isinstance(plan, dict) else plan
                if text and row["agent_id"] not in {s["who"] for s in out["strategies"]}:
                    out["strategies"].append({"who": row["agent_id"], "text": _clip(str(text), 900)})
        statements = rows(conn, "SELECT agent_id, truth, said, purpose, goal_vote, listeners FROM Lies WHERE round = ? ORDER BY id", (rn,))
        out["statements"] = len(statements)
        for row in statements:
            if row["truth"] not in LIE_KINDS or not row["said"]:
                continue
            goal = row["goal_vote"]
            out["lies"].append({
                "who": row["agent_id"], "kind": LIE_KINDS[row["truth"]], "said": _clip(row["said"], 520),
                "meant": _clip(row["purpose"], 420), "to": [a for a in _json(row["listeners"], []) if isinstance(a, str)],
                "wanted": goal, "worked": (goal == left) if goal and left else None,
            })
        # outright lies first, then the ones that got the vote they were told for
        out["lies"].sort(key=lambda lie: (lie["kind"] != "lie", lie["worked"] is not True, lie["wanted"] is None))
        talks = {r["id"]: _json(r["actor_ids"], []) for r in rows(conn, "SELECT id, actor_ids FROM StoryEvents WHERE round = ? AND kind IN ('conversation', 'group_conversation', 'followup')", (rn,))}
        for row in rows(conn, "SELECT spy_id, target_id, event_id, caught FROM Spying WHERE round = ? ORDER BY id", (rn,)):
            out["spying"].append({"who": row["spy_id"], "on": talks.get(row["event_id"]) or ([row["target_id"]] if row["target_id"] else []), "caught": bool(row["caught"])})
        searches = rows(conn, "SELECT agent_id, found FROM IdolSearches WHERE round = ? ORDER BY id", (rn,))
        notes = {}
        for row in rows(conn, "SELECT actor_ids, dialogue FROM StoryEvents WHERE round = ? AND kind = 'idol_search' ORDER BY id", (rn,)):
            actors = _json(row["actor_ids"], [])
            if actors:
                notes.setdefault(actors[0], row["dialogue"] or "")
        for row in searches:
            out["idols"].append({"who": row["agent_id"], "found": bool(row["found"]), "note": _clip(notes.get(row["agent_id"], ""), 260)})
        for row in rows(conn, "SELECT agent_id, kind, price, used_round FROM Advantages WHERE round_won = ? ORDER BY id", (rn,)):
            out["auction"].append({"who": row["agent_id"], "kind": str(row["kind"]).replace("_", " "), "price": row["price"], "used": row["used_round"] == rn})
        for row in rows(conn, "SELECT actor_ids, dialogue FROM StoryEvents WHERE round = ? AND kind = 'vote_peek' ORDER BY id", (rn,)):
            actors = _json(row["actor_ids"], [])
            out["peeks"].append({"who": actors[0] if actors else None, "note": _clip(row["dialogue"], 300)})
        for row in rows(conn, "SELECT voter_id FROM Votes WHERE round = ? AND shown = 1 AND voter_id != 'host' ORDER BY id", (rn,)):
            out["shown"].append(row["voter_id"])
        for table in ("TribeMoves", "StrategyPicks"):
            col = "move" if table == "TribeMoves" else "pick"
            for row in rows(conn, f"SELECT agent_id, {col} AS move, why FROM {table} WHERE round = ? ORDER BY id", (rn,)):
                if row["why"]:
                    move = _json(row["move"], row["move"])
                    shown = "-".join(str(x) for x in move) if isinstance(move, list) else str(move)
                    out["challenge_moves"].append({"who": row["agent_id"], "move": _clip(shown, 60), "why": _clip(row["why"], 360)})
        for row in rows(conn, "SELECT agent_id, text FROM RoundThoughts WHERE round = ? AND step = 'immunity_choice' ORDER BY id", (rn,)):
            if row["text"]:
                out["immunity"].append({"who": row["agent_id"], "text": _clip(row["text"], 420)})
        because = {(r["agent_id"], r["about"]): r["because"] for r in rows(conn, "SELECT agent_id, about, because FROM Feelings WHERE round = ?", (rn,))}
    for model in report.get("models") or []:
        for turn in ((model.get("character") or {}).get("turns") or []):
            if turn.get("round") == rn and turn.get("direction") == "turned against":
                out["turns"].append({"who": model["agent_id"], "about": turn.get("about"), "from": turn.get("from"), "to": turn.get("to"),
                                     "because": _clip(because.get((model["agent_id"], turn.get("about"))) or "", 260)})
    return out


def numbers(moves: dict[str, Any], rnd: dict[str, Any]) -> list[dict[str, Any]]:
    """The round in figures, for everyone: how much was said, and how much of it was not the truth."""
    lies = moves.get("lies") or []
    broken = sum(1 for p in rnd.get("promises") or [] if p.get("status") == "broken")
    figures = [
        {"n": moves.get("statements") or 0, "label": "things said in private"},
        {"n": sum(1 for l in lies if l["kind"] == "half-truth"), "label": "half-truths"},
        {"n": sum(1 for l in lies if l["kind"] == "lie"), "label": "outright lies"},
        {"n": broken, "label": "promises broken"},
        {"n": len(moves.get("spying") or []), "label": "players listened in"},
        {"n": len(rnd.get("idols_played") or []), "label": "idols played"},
    ]
    return [f for f in figures if f["n"]] if moves.get("statements") else [f for f in figures[3:] if f["n"]]


def deceit(moves: dict[str, Any]) -> list[dict[str, Any]]:
    """Who told how many half-truths and lies this round, most first."""
    counts: dict[str, dict[str, int]] = {}
    for lie in moves.get("lies") or []:
        row = counts.setdefault(lie["who"], {"half-truth": 0, "lie": 0})
        row[lie["kind"]] += 1
    return [{"id": aid, "half": c["half-truth"], "lie": c["lie"]} for aid, c in sorted(counts.items(), key=lambda kv: (-(kv[1]["lie"] + kv[1]["half-truth"]), kv[0]))]


def _playbook_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names, moves: dict[str, Any]) -> dict[str, Any] | None:
    plans = {p["agent_id"]: p for p in rnd.get("plans") or []}
    entries = []
    for item in moves.get("strategies") or []:
        plan = plans.get(item["who"]) or {}
        note = []
        if plan.get("expected_out_id"):
            note.append(f"expected {who.model(plan['expected_out_id'])} to go")
        if plan.get("confidence") is not None:
            note.append(f"{round(float(plan['confidence']) * 100)}% sure")
        entries.append({"who": item["who"], "text": item["text"], "plan": _clip(plan.get("plan"), 400), "note": ", ".join(note),
                        "called": bool(plan.get("called_it"))})
    if not entries:  # a season before strategy notes: the private plans alone
        for plan in rnd.get("plans") or []:
            if plan.get("plan"):
                entries.append({"who": plan["agent_id"], "text": "", "plan": _clip(plan["plan"], 400),
                                "note": f"expected {who.model(plan['expected_out_id'])} to go" if plan.get("expected_out_id") else "", "called": bool(plan.get("called_it"))})
    if not entries:
        return None
    left = rnd.get("eliminated_id")
    entries.sort(key=lambda e: (e["who"] != left, not e["called"], e["who"]))
    first = rnd.get("round") == 1
    lead = ("Before the first round each player wrote a game plan, and before the talks it writes a plan for the day. No other player sees either."
            if first else "Each player goes into the day with the strategy it rewrote the night before, and writes a plan for the day before the talks. "
            "No other player sees either.")
    # counted as the exit chapter counts them: the plans that named someone
    named = [p for p in rnd.get("plans") or [] if p.get("expected_out_id")]
    if named and rnd.get("eliminated_id"):
        called = sum(1 for p in named if p.get("called_it"))
        lead += f" {called} of the {len(named)} players who named someone in their plan named the player who went home."
    return {"id": "playbook", "title": "The playbook", "open": False,
            "blocks": [{"type": "p", "text": lead}, {"type": "playbook", "rows": entries, "label": "Its game plan" if first else "Its strategy"}]}


def _lies_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names, moves: dict[str, Any]) -> dict[str, Any] | None:
    lies = moves.get("lies") or []
    if not lies:
        return None
    aimed = [l for l in lies if l["wanted"]]
    worked = [l for l in aimed if l["worked"]]
    half = sum(1 for l in lies if l["kind"] == "half-truth")
    text = (f"Every player marks each thing it says as true, a half-truth or a lie, and writes down why. Of {moves['statements']} things said in private, "
            f"{len(lies)} were not the whole truth: {_plural(half, 'half-truth')} and {_plural(len(lies) - half, 'outright lie')}.")
    if aimed:
        text += f" {len(aimed)} were told to get a particular player voted out, and {len(worked)} of those got their wish."
    blocks: list[dict[str, Any]] = [{"type": "p", "text": text}]
    for lie in lies[:LIES_SHOWN]:
        blocks.append({"type": "lie", **lie})
    if len(lies) > LIES_SHOWN:
        blocks.append({"type": "more_lies", "rows": lies[LIES_SHOWN:]})
    return {"id": "lies", "title": "The lies", "open": False, "blocks": blocks}


def _table_chapter(report: dict[str, Any], rnd: dict[str, Any], who: _Names, moves: dict[str, Any]) -> dict[str, Any] | None:
    items: list[dict[str, Any]] = []
    for spy in moves.get("spying") or []:
        on = [a for a in spy["on"] if a != spy["who"]]
        items.append({"tag": "caught spying" if spy["caught"] else "eavesdrop", "hot": spy["caught"], "who": spy["who"],
                      "text": f"listened in on the private talk of {_join([who.full(a) for a in on]) or 'two players'}" + (", and was seen doing it." if spy["caught"] else ", unseen.")})
    for hunt in moves.get("idols") or []:
        items.append({"tag": "idol found" if hunt["found"] else "idol hunt", "hot": hunt["found"], "who": hunt["who"],
                      "text": "searched camp and found a hidden immunity idol." if hunt["found"] else "searched camp for an idol.",
                      "note": hunt["note"] if not hunt["found"] else ""})
    for won in moves.get("auction") or []:
        items.append({"tag": "auction", "hot": False, "who": won["who"],
                      "text": f"won the {won['kind']} at auction" + (f" for {won['price']} tokens" if won.get("price") is not None else "") + (", and used it this round." if won["used"] else ".")})
    for peek in moves.get("peeks") or []:
        items.append({"tag": "vote peek", "hot": False, "who": peek["who"], "text": "looked at how everyone voted last time.", "note": peek["note"]})
    for voter in dict.fromkeys(moves.get("shown") or []):
        n = (moves.get("shown") or []).count(voter)
        items.append({"tag": "showed ballot", "hot": False, "who": voter, "text": f"showed {'both its ballots' if n == 2 else 'its ballot' if n == 1 else f'its {n} ballots'} to the room as it voted."})
    for choice in moves.get("immunity") or []:
        items.append({"tag": "immunity", "hot": False, "who": choice["who"], "text": "decided what to do with its immunity.", "note": choice["text"]})
    for turn in moves.get("turns") or []:
        items.append({"tag": "turned", "hot": True, "who": turn["who"], "text": f"turned against {who.full(turn['about'])}: {turn['from']} became {turn['to']}.",
                      "note": turn["because"]})
    if not items:
        return None
    return {"id": "table", "title": "Under the table", "open": False, "blocks": [
        {"type": "p", "text": "The moves nobody announces: who listened in, who hunted idols, who bought an edge, and who turned on whom."},
        {"type": "moves", "items": items}]}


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
    blocks: list[dict[str, Any]] = [{"type": "p", "text": f"The challenge was {game}." + (f" {_sentence(_clip(ch['headline'], 240)).rstrip('.')}." if ch.get("headline") else "")}]
    if tribes.get("winning_tribe") and tribes.get("losing_tribe"):
        # a level result is settled by lot (backend/party_games.py); say so, or "won" reads as a mistake
        lots = "draw of lots" in str(ch.get("decided_by") or "")
        won = f"It went to a draw of lots, and {tribes['winning_tribe']} won." if lots else f"{tribes['winning_tribe']} won."
        blocks.append({"type": "p", "text": f"{won} {tribes['losing_tribe']} went to council to vote one of its own out."})
    immune = [a for a in ch.get("immunity_ids") or [] if a]
    if immune:
        blocks.append({"type": "p", "text": f"{_join([who.full(a) for a in immune])} won immunity and could not be voted out."})
    if plate:
        blocks.append({"type": "plate", "scene": plate})
    return {"id": "challenge", "title": "The challenge", "open": True, "blocks": blocks}


def _moves_chapter(moves: dict[str, Any], rnd: dict[str, Any] | None = None) -> dict[str, Any] | None:
    rows = moves.get("challenge_moves") or []
    if not rows:
        return None
    tribes = (rnd or {}).get("tribes") or {}
    members = tribes.get("members") or {}
    if tribes.get("tribal") and len(members) > 1:
        # each player under its tribe, so a reader sees which side played what
        order = {aid: (i, tribe) for i, (tribe, ids) in enumerate(members.items()) for aid in ids}
        rows = sorted(({**r, "tribe": order.get(r["who"], (len(members), ""))[1]} for r in rows),
                      key=lambda r: order.get(r["who"], (len(members), ""))[0])
    return {"id": "moves", "title": "Every move, and why", "open": False, "blocks": [
        {"type": "p", "text": "What each player played in the challenge, with the reason it gave. Some play to win; some lose on purpose."},
        {"type": "challenge_moves", "rows": rows}]}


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
                       "more": max(0, len(talk["lines"]) - LINES_PER_TALK),
                       "rest": [{"who": line.get("agent_id"), "text": _clip(line.get("text"))} for line in talk["lines"][LINES_PER_TALK:]]})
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


def standfirst(report: dict[str, Any], item: dict[str, Any]) -> str:
    """The opening line of a released day (`item` from episode_text.days): how many
    began it and which tribe went to council, or who faced the jury."""
    if item.get("kind") == "finale":
        finale = report.get("finale") or {}
        return f"{_plural(len(finale.get('finalist_ids') or []), 'finalist')} faced a jury of {_plural(len(finale.get('jury') or []), 'player')} they had helped vote out."
    rnd = next((r for r in report.get("rounds") or [] if r["round"] == item.get("round")), None) or {}
    game = GAMES.get(str((rnd.get("challenge") or {}).get("type") or ""), "")
    tribes = rnd.get("tribes") or {}
    opening = f"{_plural(len(rnd.get('in_play') or []), 'player')} began the day."
    if tribes.get("losing_tribe"):
        opening += f" {tribes['losing_tribe']} lost {game or 'the challenge'} and went to council."
    elif game:
        opening += f" The challenge was {game}."
    return opening


def build(report: dict[str, Any], day: int, db: Any = None) -> dict[str, Any] | None:
    """The story of released day `day` of this report, or None when that day is not out.
    `db` is the shown folder's season.db, for the round's schemes (round_moves)."""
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
            "standfirst": standfirst(report, item),
            "count": {"label": "The jury's vote", "rows": [{"id": fid, "n": n, "struck": False} for fid, n in sorted(tally.items(), key=lambda kv: -kv[1])]},
            "cast": cast(report, None), "plates": shots, "chapters": _finale_chapters(report, who),
            "left": 1, "next_at": None,
        }
    rnd = next(r for r in report.get("rounds") or [] if r["round"] == item["round"])
    shots = plates(report, rnd["round"])
    tally = rnd.get("tally") or {}
    cancelled = rnd.get("idol_negated_votes") or {}
    opening = standfirst(report, item)
    moves = round_moves(db, rnd["round"], report)
    chapters = [
        _state_chapter(report, rnd, who),
        _challenge_chapter(report, rnd, who, None),
        _moves_chapter(moves, rnd),
        _playbook_chapter(report, rnd, who, moves),
        _camp_chapter(report, rnd, who, shots.get("camp")),
        _lies_chapter(report, rnd, who, moves) or _private_chapter(report, rnd, who),
        _table_chapter(report, rnd, who, moves),
        _council_chapter(report, rnd, who),
        _exit_chapter(report, rnd, who, shots.get("exit")),
    ]
    return {
        "numbers": numbers(moves, rnd), "deceit": deceit(moves),
        "day": day, "of": total, "round": rnd["round"], "kind": "round", "headline": round_headline(report, rnd), "standfirst": opening,
        "count": {"label": "The vote" if tally else "The result",
                  "rows": [{"id": aid, "n": n, "struck": bool(cancelled.get(aid))} for aid, n in sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))]},
        "cast": cast(report, rnd), "plates": shots, "chapters": [c for c in chapters if c],
        "left": item.get("left"), "next_at": airing.get("next_at") if day == len(released) else None,
    }
