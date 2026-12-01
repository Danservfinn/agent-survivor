"""Plain sentences about a released day of a season, built by fixed rules from
the report data: the teaser page, the page title, link previews and the daily
email all say the same thing. Nothing here calls a model, and nothing is said
that the season's record does not hold.
"""

from __future__ import annotations

from typing import Any


def _name(report: dict[str, Any], agent_id: str | None) -> str:
    return str((report.get("names") or {}).get(agent_id) or "A player") if agent_id else "A player"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def round_headline(report: dict[str, Any], rnd: dict[str, Any]) -> str:
    """Who went home in a round and how, e.g. 'Beam 1.0 is voted out, 7-1'."""
    out_id = rnd.get("eliminated_id")
    if not out_id:
        return "Nobody goes home"
    out = _name(report, out_id)
    if rnd.get("decided_by") == "fire" or (rnd.get("fire") or {}).get("loser_id"):
        return f"{out} loses the fire challenge"
    cancelled = {k: v for k, v in (rnd.get("idol_negated_votes") or {}).items() if v and k != out_id}
    if cancelled:
        holder, votes = max(cancelled.items(), key=lambda kv: kv[1])
        return f"{out} is voted out after {_name(report, holder)}'s hidden idol cancels {_plural(int(votes), 'vote')}"
    tally = str(rnd.get("tally_text") or "").strip()
    return f"{out} is voted out, {tally}" if tally else f"{out} is voted out"


def finale_headline(report: dict[str, Any]) -> str | None:
    """'Mistral Large 4 wins the season on a 3-2-0 jury vote', or None with no winner."""
    season = report.get("season") or {}
    finale = report.get("finale") or {}
    winner_id = season.get("winner_id") or finale.get("winner_id")
    if not winner_id or not season.get("winner"):
        return None
    tally = finale.get("tally") or {}
    if winner_id in tally:
        ordered = sorted(tally.items(), key=lambda kv: (kv[0] != winner_id, -kv[1]))
        score = "-".join(str(n) for _, n in ordered)
        if (finale.get("runoff") or {}).get("ballots"):
            # a tie at the top is not a win: the runoff decided it
            return f"{season['winner']} wins the season in a jury runoff after a {score} split"
        return f"{season['winner']} wins the season on a {score} jury vote"
    return f"{season['winner']} wins the season"


def days(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The released days in order: one per round that sent someone home, then the
    finale once it is out. Each has its number, round and headline."""
    out = []
    for rnd in report.get("rounds") or []:
        if rnd.get("eliminated_id"):
            out.append({"day": len(out) + 1, "round": rnd["round"], "kind": "round", "headline": round_headline(report, rnd),
                        "left": len([a for a in rnd.get("in_play") or [] if a != rnd["eliminated_id"]])})
    last = finale_headline(report)
    if last:
        out.append({"day": len(out) + 1, "round": None, "kind": "finale", "headline": last, "left": 1})
    return out


def latest_headline(report: dict[str, Any]) -> str | None:
    released = days(report)
    return released[-1]["headline"] if released else None
