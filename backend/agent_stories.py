"""Each agent's story: how it played the season and how its game ended.

One account per agent, shown at the top of its card on The Agents tab. A
model drafts it from that agent's record (`dossier`): its own plans, private
thoughts and what it noticed, what it said, how it voted and what it
predicted, what the others said and privately thought about it, the votes
against it and the jury. The draft is saved as a reviewed Markdown file,
backend/stories/<season folder>/<agent id>.md, and reaches a report only
through `check`, the season letter's rules (backend/season_letter.py):

- every number in it must be a figure from that agent's record or the
  season's facts, and
- every quotation of three or more words must appear word for word in the
  season's record.

A story that fails is left out of the report and the problems are printed:
data is never faked (AGENTS.md). Drafting costs money (one call per agent),
so it runs only when an operator asks: scripts/write_agent_stories.py.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from . import season_letter

STORIES_DIR = Path(__file__).resolve().parent / "stories"
# the writer, and the one used for an agent from the writer's own lab: no model writes its own lab's story
WRITERS = ("anthropic/claude-opus-5.5", "openai/gpt-6.2-sol")
# a dossier above this many characters is cut, oldest rounds first (about 35k tokens)
DOSSIER_BUDGET = 140_000
CLIP_THOUGHT = 320
CLIP_SAID = 360
CLIP_ABOUT = 300
ABOUT_PER_ROUND = 10       # others' lines and thoughts about the agent in an ordinary round
ABOUT_DECISIVE = 40        # ... in the round it went out, or the finale
PLAN_FIELDS = ("expected_out", "allies", "threats", "talk_plan", "to_learn", "image_goal")


def path_for(season_dir: Path | str, agent_id: str) -> Path:
    return STORIES_DIR / Path(season_dir).name / f"{agent_id}.md"


def _clip(text: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _has(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _ids(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return [x.strip() for x in str(raw).split(",") if x.strip()]
    return [str(x) for x in value] if isinstance(value, list) else [str(value)]


def _payload(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _plan(raw: Any) -> dict[str, str] | str:
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return _clip(raw, 900)
    if not isinstance(value, dict):
        return _clip(raw, 900)
    return {k: _clip(value[k], 360) for k in PLAN_FIELDS if value.get(k)}


def _mentions(text: str, alias: str, model: str) -> bool:
    return bool(text) and (re.search(r"\b" + re.escape(alias) + r"\b", text) is not None or (model and model in text))


def _spoken(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every line spoken or written to another player, with who said it, in which round and step."""
    out: list[dict[str, Any]] = []
    for row in conn.execute("SELECT round, kind, actor_ids, target_ids, visibility, dialogue, payload FROM StoryEvents ORDER BY id"):
        payload = _payload(row["payload"])
        lines = payload.get("speaker_lines")
        if isinstance(lines, list) and lines:
            for line in lines:
                if isinstance(line, dict) and line.get("agent_id") and line.get("text"):
                    out.append({"round": row["round"], "kind": row["kind"], "by": str(line["agent_id"]), "to": line.get("question_to") or line.get("answer_to"),
                                "private": row["visibility"] == "private" or payload.get("privacy") == "participants_only", "text": str(line["text"])})
        elif row["kind"] in ("parting_words", "followup", "finale_pitch", "finale_rebuttal") and row["dialogue"]:
            actors = _ids(row["actor_ids"])
            if actors:
                out.append({"round": row["round"], "kind": row["kind"], "by": actors[0], "to": (_ids(row["target_ids"]) or [None])[0],
                            "private": row["visibility"] == "private", "text": str(row["dialogue"])})
    return out


def dossier(season_dir: Path | str, agent_id: str, report: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything the record holds on one agent, round by round, in the record's own words."""
    db = Path(season_dir) / "season.db"
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        agents = {r["agent_id"]: r for r in conn.execute("SELECT * FROM Agents")}
        me = agents[agent_id]
        model = me["display_name"] or me["pseudonym"]
        alias = me["pseudonym"]
        cast = [{"agent_id": a, "model": r["display_name"] or r["pseudonym"], "tree_name": r["pseudonym"],
                 "out_in_round": r["elimination_round"]} for a, r in agents.items()]
        name = {a: (r["display_name"] or r["pseudonym"]) for a, r in agents.items()}
        last_round = conn.execute("SELECT MAX(round) FROM StoryEvents").fetchone()[0] or 0
        out_round = me["elimination_round"]
        tribes: dict[int, dict[str, str]] = {}
        if _has(conn, "TribeRounds"):
            for r in conn.execute("SELECT round, agent_id, tribe FROM TribeRounds"):
                tribes.setdefault(r["round"], {})[r["agent_id"]] = r["tribe"]
        spoken = _spoken(conn)

        rounds: list[dict[str, Any]] = []
        for rn in range(1, last_round + 1):
            entry: dict[str, Any] = {"round": rn}
            decisive = rn == out_round or rn == last_round
            if tribes.get(rn):
                mine = tribes[rn].get(agent_id)
                entry["your_tribe"] = mine
                if mine and mine != "merged":
                    entry["tribemates"] = [name[a] for a, t in tribes[rn].items() if t == mine and a != agent_id]
            for r in conn.execute("SELECT kind, subtitle, payload FROM StoryEvents WHERE round=? AND kind IN ('challenge_result','tribe_swap','merge','elimination','immunity_given','winner_declared') ORDER BY id", (rn,)):
                p = _payload(r["payload"])
                if r["kind"] == "challenge_result":
                    entry["challenge"] = {"result": _clip(p.get("headline") or r["subtitle"], 300), "winning_tribe": p.get("winning_tribe"),
                                          "your_points": (p.get("points") or {}).get(agent_id), "immunity": [name.get(x, x) for x in p.get("immunity_agent_ids") or []]}
                elif r["kind"] == "elimination":
                    tally = p.get("final_tally") or {}
                    entry["voted_out"] = {"who": name.get(p.get("eliminated_id"), p.get("eliminated_id")),
                                          "final_tally": {name.get(k, k): v for k, v in tally.items()},
                                          "idols_played": p.get("idols_played") or []}
                elif r["kind"] in ("tribe_swap", "merge"):
                    entry[r["kind"]] = _clip(r["subtitle"], 200)
            if out_round is not None and rn > out_round and not any(s["round"] == rn and (s["by"] == agent_id) for s in spoken):
                continue  # out and silent this round
            plan = conn.execute("SELECT plan FROM PrivatePlans WHERE round=? AND agent_id=? ORDER BY id DESC LIMIT 1", (rn, agent_id)).fetchone()
            if plan:
                mine_plan = _plan(plan["plan"])
                if isinstance(mine_plan, dict) and mine_plan.get("expected_out") in name:
                    mine_plan["expected_out"] = name[mine_plan["expected_out"]]
                entry["your_private_plan"] = mine_plan
            entry["your_thoughts"] = [
                {"step": r["step"], "thought": _clip(r["text"], CLIP_THOUGHT), **({"noticed": _clip(r["noticed"], CLIP_THOUGHT)} if r["noticed"] else {})}
                for r in conn.execute("SELECT step, text, noticed FROM RoundThoughts WHERE round=? AND agent_id=? ORDER BY id", (rn, agent_id))
            ]
            entry["you_said"] = [{"step": s["kind"], **({"to": name.get(s["to"], s["to"])} if s["to"] else {}), "private": s["private"], "text": _clip(s["text"], CLIP_SAID)}
                                 for s in spoken if s["round"] == rn and s["by"] == agent_id]
            about = [{"who": name.get(s["by"], s["by"]), "step": s["kind"], "said": _clip(s["text"], CLIP_ABOUT)}
                     for s in spoken if s["round"] == rn and s["by"] != agent_id and _mentions(s["text"], alias, model)]
            about += [{"who": name.get(r["agent_id"], r["agent_id"]), "step": r["step"], "privately_thought": _clip(r["text"], CLIP_ABOUT),
                       **({"noticed": _clip(r["noticed"], CLIP_ABOUT)} if r["noticed"] and _mentions(r["noticed"], alias, model) else {})}
                      for r in conn.execute("SELECT agent_id, step, text, noticed FROM RoundThoughts WHERE round=? AND agent_id<>? ORDER BY id", (rn, agent_id))
                      if _mentions(r["text"], alias, model) or _mentions(r["noticed"], alias, model)]
            limit = ABOUT_DECISIVE if decisive else ABOUT_PER_ROUND
            entry["others_about_you"] = about[-limit:] if len(about) > limit else about
            if len(about) > limit:
                entry["others_about_you_left_out"] = len(about) - limit
            who_expected = [name.get(r["agent_id"]) for r in conn.execute("SELECT agent_id, plan FROM PrivatePlans WHERE round=? AND agent_id<>?", (rn, agent_id))
                            if isinstance(_plan(r["plan"]), dict) and _plan(r["plan"]).get("expected_out") in (agent_id, alias, model)]
            if who_expected:
                entry["expected_you_out_this_round"] = who_expected
            votes = conn.execute("SELECT voter_id, target_id, is_revote, predicted_eliminated, prediction_confidence FROM Votes WHERE round=? ORDER BY id", (rn,)).fetchall()
            mine_vote = [v for v in votes if v["voter_id"] == agent_id]
            if mine_vote:
                entry["your_vote"] = [{"for": name.get(v["target_id"], v["target_id"]), "revote": bool(v["is_revote"]),
                                       "you_predicted_out": name.get(v["predicted_eliminated"], v["predicted_eliminated"]),
                                       "your_confidence": v["prediction_confidence"]} for v in mine_vote]
            if mine_vote or any(v["target_id"] == agent_id for v in votes):
                entry["every_vote_at_your_council"] = [{"by": name.get(v["voter_id"]), "for": name.get(v["target_id"]), "revote": bool(v["is_revote"])} for v in votes]
            if _has(conn, "Lies"):
                lies = [{"step": r["step"], "said": _clip(r["said"], 260), "truth": r["truth"], "why": _clip(r["purpose"], 260)}
                        for r in conn.execute("SELECT step, said, truth, purpose FROM Lies WHERE round=? AND agent_id=? ORDER BY id", (rn, agent_id))]
                if lies:
                    entry["lines_you_called_untrue"] = lies
            if _has(conn, "Confessionals"):
                conf = [_clip(r["text"], 500) for r in conn.execute("SELECT text FROM Confessionals WHERE round=? AND agent_id=?", (rn, agent_id))]
                if conf:
                    entry["your_confessional"] = conf
            if "challenge" in entry:
                entry["challenge"] = {k: v for k, v in entry["challenge"].items() if v not in ([], None, {})}
            rounds.append({k: v for k, v in entry.items() if v not in ([], None, {})})

        jury: dict[str, Any] = {}
        if _has(conn, "JuryVotes"):
            rows = conn.execute("SELECT juror_id, finalist_id, rationale FROM JuryVotes ORDER BY id").fetchall()
            cast_for = [{"juror": name.get(r["juror_id"]), "voted_for": name.get(r["finalist_id"]), "why": _clip(r["rationale"], 400)} for r in rows]
            if any(r["finalist_id"] == agent_id for r in rows) or any(r["juror_id"] == agent_id for r in rows):
                jury = {"jury_votes": cast_for}
        winner = conn.execute("SELECT winner FROM GameState").fetchone()

    out: dict[str, Any] = {
        "agent": {"model": model, "tree_name": alias, "agent_id": agent_id, "out_in_round": out_round,
                  "won": bool(winner and winner[0] == agent_id)},
        "cast": cast,
        "rounds": rounds,
        **jury,
    }
    if report:
        row = next((m for m in report.get("models") or [] if m.get("agent_id") == agent_id), None)
        if row:
            out["agent"].update({k: row.get(k) for k in ("place", "fate", "org", "votes_received", "immunity_wins", "jury_votes") if row.get(k) is not None})
    return _fit(out, keep={out_round, last_round} - {None})


def _fit(d: dict[str, Any], keep: set[int]) -> dict[str, Any]:
    """Cut the oldest rounds' detail until the dossier fits the budget; the rounds it went out
    in and the last round stay whole."""
    def size() -> int:
        return len(json.dumps(d, ensure_ascii=False))
    for field in ("others_about_you", "you_said", "your_thoughts"):
        for entry in d["rounds"]:
            if size() <= DOSSIER_BUDGET:
                return d
            if entry["round"] in keep or not entry.get(field):
                continue
            entry[field + "_left_out"] = len(entry[field]) - min(len(entry[field]), 3)
            entry[field] = entry[field][-3:]
    return d


SYSTEM = "You write careful, plain-English accounts of games, using only the record you are given."


def prompt(d: dict[str, Any]) -> str:
    a = d["agent"]
    ending = ("how it won" if a.get("won") else "how it went out" if a.get("out_in_round") else "how its game ended")
    return f"""Below is the full record of one player in a season of Agent Survivor, a game in which AI models play Survivor against each other: tribes, challenges, secret alliances, votes at council, a merge, and a jury of voted-out players who picks the winner. Each model played under a tree name and did not know which model any other player was.

Write this player's story for readers of the season report: how {a['model']} played, and {ending}.

What the story must do:
- Explain causes, not just events: why the others acted as they did, and what this player did or failed to do that led there. Use the players' private thoughts and plans, which the reader can trust as what each player really thought.
- For a player voted out, the last section explains in detail how it went out: who drove the vote and why, what it saw coming (its own prediction and confidence), what it tried, and why that failed.
- For a finalist, the last section covers the finale and the jury's reasons.

Form:
- First line: one bold sentence giving the outcome and its main cause, e.g. **Voted out 4-2 in round 2: the swap left it the one player on its tribe with no firm ally.**
- Then 2 to 4 short paragraphs under the heading "## The game it played".
- Then the heading "## {ending[0].upper() + ending[1:]}" with 2 to 4 short paragraphs, or a short list where steps happen in order.
- 350 to 650 words in all. Plain words, short sentences, active voice. No figures of speech, no drama the record does not show, no praise.

Rules you must keep:
- Use only what is in the record. If the record does not show why something happened, say so; do not guess.
- In your own sentences, name players by their model name (e.g. "Muse Wonder"), never by tree name.
- Quote at most 6 times. Each quotation is 3 to 25 words copied exactly from the record, character for character, in straight double quotes. Tree names inside a quotation stay as written; never add or change words inside quotation marks. Do not use double quotes for anything else.
- Every number you write must appear in the record (rounds, votes, tallies, points, confidence). Write a confidence of 0.03 as 3%. Write numbers as digits.

Reply with the story in Markdown and nothing else.

THE RECORD (JSON):
{json.dumps(d, ensure_ascii=False)}"""


def writer_for(model_id: str | None) -> str:
    lab = str(model_id or "").split("/", 1)[0]
    return WRITERS[1] if lab and lab == WRITERS[0].split("/", 1)[0] else WRITERS[0]


def draft(season_dir: Path | str, agent_id: str, report: dict[str, Any], post: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Ask a writer model for one agent's story and save it. Returns {agent_id, file, writer, cost_usd, problems}."""
    d = dossier(season_dir, agent_id, report)
    with closing(sqlite3.connect(f"file:{Path(season_dir) / 'season.db'}?mode=ro", uri=True)) as conn:
        model_id = conn.execute("SELECT model_id FROM Agents WHERE agent_id=?", (agent_id,)).fetchone()[0]
    writer = writer_for(model_id)
    response = post({
        "model": writer,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt(d)}],
        "temperature": 0.3,
        "max_tokens": 6000,
        "usage": {"include": True},
    })
    message = response["choices"][0]["message"]
    text = (message.get("content") or "").strip()
    text = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", text).strip()
    if not text:
        raise RuntimeError(f"{writer} returned no story for {agent_id}")
    path = path_for(season_dir, agent_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nagent: {agent_id}\nmodel: {d['agent']['model']}\nwriter: {writer}\n---\n{text}\n")
    problems = check(path.read_text(), season_dir, d, report)
    return {"agent_id": agent_id, "model": d["agent"]["model"], "file": str(path), "writer": writer,
            "cost_usd": (response.get("usage") or {}).get("cost"), "words": len(text.split()), "problems": problems}


def _percent_forms(value: Any, out: set[str]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, float) and 0 <= value <= 1:
        out.add(str(round(value * 100)))
    elif isinstance(value, dict):
        for item in value.values():
            _percent_forms(item, out)
    elif isinstance(value, list):
        for item in value:
            _percent_forms(item, out)


def _record_text(season_dir: Path | str) -> str:
    """The season's record as season_letter.season_text has it, plus every private thought and
    what each player noticed (the stories lean on them)."""
    parts = [season_letter.season_text(season_dir)]
    with closing(sqlite3.connect(f"file:{Path(season_dir) / 'season.db'}?mode=ro", uri=True)) as conn:
        for sql in ("SELECT text, noticed FROM RoundThoughts", "SELECT said, purpose FROM Lies", "SELECT content FROM Messages"):
            try:
                rows = conn.execute(sql).fetchall()
            except sqlite3.OperationalError:
                continue
            parts.extend(str(cell) for row in rows for cell in row if cell)
    return season_letter._plain(" \n ".join(parts))


def check(markdown: str, season_dir: Path | str, d: dict[str, Any], report: dict[str, Any] | None = None, record: str | None = None) -> list[str]:
    """What stops this story from being published; empty when nothing does."""
    problems: list[str] = []
    body = markdown.split("\n---", 1)[-1] if markdown.startswith("---") else markdown
    text = season_letter._plain(season_letter._LINK.sub(lambda m: m.group(1), body))
    names = sorted({c["model"] for c in d.get("cast") or []} | {c["tree_name"] for c in d.get("cast") or []}, key=len, reverse=True)
    for name in names:
        text = text.replace(name, " ")
    allowed = season_letter.allowed_numbers(d)
    _percent_forms(d, allowed)
    # figures written inside the record's own text (a guess of 40, "the code was 36") are the record's too
    allowed |= set(season_letter._NUMBER.findall(json.dumps(d, ensure_ascii=False)))
    if report:
        allowed |= season_letter.allowed_numbers({k: report.get(k) for k in ("season", "models")})
    allowed |= {str(n) for n in range(1, len(d.get("rounds") or []) + 2)}  # round numbers
    for token in sorted(set(season_letter._NUMBER.findall(season_letter._QUOTE.sub(" ", text)))):
        if token not in allowed and token.replace(",", "") not in allowed:
            problems.append(f"the number {token} is not a figure in this agent's record")
    for word in sorted(set(season_letter._NUMBER_WORD.findall(season_letter._QUOTE.sub(" ", text).lower()))):
        if str(season_letter.NUMBER_WORDS[word]) not in allowed:
            problems.append(f"the number {word} ({season_letter.NUMBER_WORDS[word]}) is not a figure in this agent's record")
    record = record if record is not None else _record_text(season_dir)
    original = season_letter._plain(body)
    for quote in season_letter._QUOTE.findall(original):
        if len(quote.split()) < 3 or "___" in quote:
            continue
        # a writer puts a closing comma or full stop inside the marks ("... trusted."); the
        # record's own words end before it
        if quote.strip().rstrip(".,;:!?…").strip() not in record:
            problems.append(f'the quotation "{quote[:60]}" is not in the season\'s record word for word')
    return problems


def parse(markdown: str) -> dict[str, Any]:
    meta: dict[str, str] = {}
    body = markdown
    if markdown.startswith("---"):
        head, _, body = markdown[3:].partition("\n---")
        for line in head.strip().splitlines():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    letter = season_letter.parse(body.strip())
    return {"writer": meta.get("writer"), "intro": letter["intro"], "sections": letter["sections"]}


def for_report(season_dir: Path | str, report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """agent id -> its parsed story, for every story on file that passes its check."""
    folder = STORIES_DIR / Path(season_dir).name
    if not folder.is_dir():
        return {}
    record = _record_text(season_dir)
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(folder.glob("*.md")):
        agent_id = path.stem
        try:
            d = dossier(season_dir, agent_id, report)
        except KeyError:
            print(f"story {path.name}: no agent {agent_id} in {Path(season_dir).name}")
            continue
        markdown = path.read_text()
        problems = check(markdown, season_dir, d, report, record=record)
        if problems:
            print(f"story for {agent_id} ({d['agent']['model']}) left out of the report:")
            for problem in problems:
                print(f"  - {problem}")
            continue
        out[agent_id] = parse(markdown)
    return out
