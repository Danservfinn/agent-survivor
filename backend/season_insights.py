"""Figures for the season letter, computed from finished seasons with no model calls.

The letter (backend/season_letter.py, backend/letters/<season>.md) leads a
season's report. Every number in it must be in what `collect` returns, and
`season_letter.check` refuses a letter that states one that is not: data is
never faked (AGENTS.md).

`collect(seasons_dir, season_dir, report)` pools the finished house seasons
played by the same roster as `season_dir` (each one's report.json and
season.db; `report` is the current season's freshly built report) and adds
this season's own details. Counts are whole numbers, rates are whole
percents, means have one decimal and rank correlations two, so a figure reads
in the letter exactly as it stands here.
"""

from __future__ import annotations

import itertools
import json
import random
import sqlite3
import statistics
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any

SHUFFLES = 2000
EARLY_ROUNDS = 2  # "early" invitations: the season's first two rounds
MANY_INVITES, FEW_INVITES = 4, 1
MIN_CALLS = 10  # boot calls before a model's confidence is compared with its accuracy
MIN_ALIAS_SEASONS = 5
POSITIVE_FEELINGS = frozenset({"trust", "gratitude", "loyalty", "respect", "admiration", "affection", "warmth", "relief", "hope"})


def _pct(part: int, whole: int) -> int | None:
    return round(100 * part / whole) if whole else None


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2
        i = j + 1
    return out


def spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 5:
        return None
    a, b = _ranks(xs), _ranks(ys)
    ma, mb = statistics.mean(a), statistics.mean(b)
    den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / den if den else None


def _mean_r(values: list[float | None]) -> float | None:
    usable = [v for v in values if v is not None]
    return round(statistics.mean(usable), 2) if usable else None


def _connect(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    try:
        return [dict(row) for row in conn.execute(sql, args)]
    except sqlite3.OperationalError:
        return []  # a table an older season does not have


def _scorecard(season_dir: Path) -> dict[str, Any]:
    try:
        return json.loads((season_dir / "scorecard.json").read_text())
    except (OSError, ValueError):
        return {}


def pool(seasons_dir: Path, season_dir: Path, report: dict[str, Any]) -> list[tuple[Path, dict[str, Any]]]:
    """(folder, report) of every finished house season with this season's roster, oldest first."""
    roster = _scorecard(season_dir).get("roster") or (report.get("season") or {}).get("roster")
    out: list[tuple[Path, dict[str, Any]]] = []
    for folder in sorted(p for p in Path(seasons_dir).iterdir() if p.is_dir()):
        if folder.resolve() == Path(season_dir).resolve():
            if (report.get("season") or {}).get("finished"):
                out.append((folder, report))
            continue
        card = _scorecard(folder)
        if not card.get("finished") or card.get("roster") != roster or (folder / "entry.json").exists():
            continue
        from . import season_visibility

        if not season_visibility.listed(folder):
            continue  # a hidden season feeds no letter
        try:
            out.append((folder, json.loads((folder / "report.json").read_text())))
        except (OSError, ValueError):
            continue
    return out


def _season(folder: Path, report: dict[str, Any]) -> dict[str, Any]:
    """One season's rows and votes, in the shape the pooled figures need."""
    with closing(_connect(folder / "season.db")) as conn:
        agents = {r["agent_id"]: r for r in _rows(conn, "SELECT agent_id, pseudonym, elimination_round FROM Agents")}
        votes = _rows(conn, "SELECT * FROM Votes WHERE is_revote = 0 AND COALESCE(is_extra, 0) = 0 ORDER BY round, id")
        jury = _rows(conn, "SELECT juror_id, finalist_id FROM JuryVotes")
        words = Counter()
        for r in _rows(conn, "SELECT agent_id, line_text FROM GroupDiscussionParticipants"):
            words[r["agent_id"]] += len((r["line_text"] or "").split())
        first = min((v["round"] for v in votes), default=1)
        invited = Counter(
            r["agent_id"]
            for r in _rows(
                conn,
                "SELECT p.agent_id FROM GroupDiscussionParticipants p JOIN GroupDiscussions g ON g.id = p.discussion_id "
                "WHERE p.role != 'proposer' AND g.round <= ?",
                (first + EARLY_ROUNDS - 1,),
            )
        )
        feelings = _rows(conn, "SELECT feeling FROM Feelings WHERE about != 'self'")
        immunity = _rows(conn, "SELECT round, winning_agent_id FROM ChallengeResults WHERE winning_agent_id IS NOT NULL")
        winner = (_rows(conn, "SELECT winner FROM GameState") or [{"winner": None}])[0]["winner"]
    by_round: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for vote in votes:
        by_round[vote["round"]].append(vote)
    players = []
    for model in report["models"]:
        aid = model["agent_id"]
        evil = (model.get("character") or {}).get("evil") or {}
        players.append(
            {
                "season": folder.name, "agent_id": aid, "model": model["model"], "alias": (agents.get(aid) or {}).get("pseudonym"),
                "place": model["place"], "win": bool(model.get("is_winner")), "finalist": model["place"] <= 3,
                "jury": model.get("jury_votes") or 0, "out": (agents.get(aid) or {}).get("elimination_round"),
                "rounds": model.get("rounds_played") or 1, "kept": model.get("promises_kept") or 0,
                "broken": model.get("promises_broken") or 0, "lies": evil.get("lies_told") or 0,
                "lines": evil.get("lines_labelled") or 0, "immunity": model.get("immunity_wins") or 0,
                "words": words[aid], "invited": invited[aid], "survived_early": ((agents.get(aid) or {}).get("elimination_round") or 99) > first + EARLY_ROUNDS - 1,
            }
        )
    return {
        "name": folder.name, "players": players, "by_round": dict(by_round), "jury": jury, "winner": winner,
        "out": {aid: a["elimination_round"] for aid, a in agents.items()}, "feelings": feelings, "immunity": immunity,
        "model": {p["agent_id"]: p["model"] for p in players}, "place": {p["agent_id"]: p["place"] for p in players},
    }


def _group(players: list[dict[str, Any]]) -> dict[str, int | None]:
    kept, broken = sum(p["kept"] for p in players), sum(p["broken"] for p in players)
    return {"broken": broken, "settled": kept + broken, "pct": _pct(broken, kept + broken)}


def pooled(seasons: list[dict[str, Any]]) -> dict[str, Any]:
    """Figures over every season in the pool."""
    players = [p for s in seasons for p in s["players"]]
    facts: dict[str, Any] = {}

    # promises broken, by where the player finished
    lowest = 0
    for s in seasons:
        finalists = [p for p in s["players"] if p["finalist"] and p["kept"] + p["broken"]]
        rate = {p["agent_id"]: p["broken"] / (p["kept"] + p["broken"]) for p in finalists}
        winner = next((p for p in finalists if p["win"]), None)
        lowest += bool(winner and rate[winner["agent_id"]] == min(rate.values()))
    facts["promises"] = {
        "winners": _group([p for p in players if p["win"]]),
        "losing_finalists": _group([p for p in players if p["finalist"] and not p["win"]]),
        "jurors": _group([p for p in players if 4 <= p["place"] <= 8]),
        "pre_merge": _group([p for p in players if p["place"] >= 9]),
        "winner_lowest_of_finalists": lowest,
    }

    calls: list[dict[str, Any]] = []
    unanimous = boots = 0
    reading_all, reading_survived = [], []
    for s in seasons:
        gone = {r: a for a, r in s["out"].items() if r}
        right, of = defaultdict(int), defaultdict(int)
        right_s, of_s = defaultdict(int), defaultdict(int)
        for rn, vs in s["by_round"].items():
            actual = {v["voter_id"]: v["target_id"] for v in vs}
            tally = Counter(t for t in actual.values() if t)
            top = max(tally.values()) if tally else 0
            left = gone.get(rn)
            if left and len(vs) >= 3:
                boots += 1
                unanimous += tally.get(left, 0) >= len([t for t in actual.values() if t]) - 1
            for v in vs:
                voter = v["voter_id"]
                guessed = json.loads(v["predicted_votes"]) if v.get("predicted_votes") else {}
                hit = sum(1 for other, target in guessed.items() if other != voter and actual.get(other) == target)
                n = sum(1 for other in guessed if other != voter and other in actual)
                right[voter] += hit
                of[voter] += n
                if s["out"].get(voter) != rn:
                    right_s[voter] += hit
                    of_s[voter] += n
                if left and v.get("predicted_eliminated"):
                    calls.append(
                        {
                            "model": s["model"].get(voter), "ok": v["predicted_eliminated"] == left,
                            "conf": v["prediction_confidence"] if isinstance(v.get("prediction_confidence"), (int, float)) else None,
                            "majority": bool(actual.get(voter)) and tally.get(actual[voter], 0) == top,
                            "out_now": left == voter, "named_self": v["predicted_eliminated"] == voter,
                        }
                    )
        ids = [a for a in s["place"] if of[a]]
        reading_all.append(spearman([right[a] / of[a] for a in ids], [s["place"][a] for a in ids]))
        ids = [a for a in s["place"] if of_s[a] >= 4]
        reading_survived.append(spearman([right_s[a] / of_s[a] for a in ids], [s["place"][a] for a in ids]))

    def rate(rows: list[dict[str, Any]]) -> dict[str, int | None]:
        return {"right": sum(r["ok"] for r in rows), "of": len(rows), "pct": _pct(sum(r["ok"] for r in rows), len(rows))}

    voted_out = [c for c in calls if c["out_now"]]
    sure = [c for c in calls if c["conf"] is not None]
    by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in sure:
        by_model[c["model"]].append(c)
    facts["boot_calls"] = {
        "all": rate(calls),
        "with_majority": rate([c for c in calls if c["majority"]]),
        "outside_majority": rate([c for c in calls if not c["majority"]]),
        "voted_out": len(voted_out), "saw_it_coming": sum(c["named_self"] for c in voted_out),
        "sure_85_plus": rate([c for c in sure if c["conf"] >= 0.85]),
        "sure_under_50": rate([c for c in sure if c["conf"] < 0.5]),
        "thresholds_pct": [85, 50],
        "by_model": {
            m: {"says": round(100 * statistics.mean(c["conf"] for c in rows)), "right": _pct(sum(c["ok"] for c in rows), len(rows)), "calls": len(rows)}
            for m, rows in sorted(by_model.items()) if len(rows) >= MIN_CALLS
        },
    }
    facts["unanimous"] = {"count": unanimous, "of": boots, "pct": _pct(unanimous, boots)}
    facts["reading_vs_place"] = {"all_councils": _mean_r(reading_all), "without_losing_council": _mean_r(reading_survived)}

    early = [p for p in players if p["survived_early"]]
    many = [p["place"] for p in early if p["invited"] >= MANY_INVITES]
    few = [p["place"] for p in early if p["invited"] <= FEW_INVITES]
    facts["early_invites"] = {
        "many": {"at_least": MANY_INVITES, "players": len(many), "mean_place": round(statistics.mean(many), 1) if many else None},
        "few": {"at_most": FEW_INVITES, "players": len(few), "mean_place": round(statistics.mean(few), 1) if few else None},
    }

    words = Counter()
    for s in seasons:
        words.update((f["feeling"] or "").split()[0].lower() for f in s["feelings"] if f["feeling"])
    facts["feelings"] = dict(words.most_common(6))

    against = []
    sweeps = 0
    choice = picked = 0
    chance = 0.0
    for s in seasons:
        against.append((s["model"].get(s["winner"]), sum(1 for vs in s["by_round"].values() for v in vs if v["target_id"] == s["winner"])))
        tally = Counter(j["finalist_id"] for j in s["jury"])
        sweeps += bool(tally) and max(tally.values()) == len(s["jury"])
        finalists = [a for a, place in s["place"].items() if place <= 3]
        for j in s["jury"]:
            voters = {v["voter_id"] for v in s["by_round"].get(s["out"].get(j["juror_id"]), []) if v["target_id"] == j["juror_id"]}
            dirty = [f for f in finalists if f in voters]
            if dirty and len(dirty) < len(finalists):
                choice += 1
                picked += j["finalist_id"] in dirty
                chance += len(dirty) / len(finalists)
    facts["winners"] = {
        "never_voted_against": sum(1 for _, n in against if n == 0),
        "most_votes_against": max(against, key=lambda item: item[1]) if against else None,
        "sweeps": sweeps,
    }
    facts["jury_choice"] = {"jurors": choice, "picked_one_who_voted_them_out": picked, "by_chance": round(chance)}

    # immunity: voted out the next time they could be
    out_w = of_w = out_o = of_o = 0
    for s in seasons:
        rounds = sorted(s["by_round"])
        holder = {r["round"]: r["winning_agent_id"] for r in s["immunity"]}
        for rn, winner in holder.items():
            later = [r for r in rounds if r > rn]
            if not later:
                continue
            nxt = later[0]
            voters = {v["voter_id"] for v in s["by_round"][nxt]}
            if winner in voters and holder.get(nxt) != winner:
                of_w += 1
                out_w += s["out"].get(winner) == nxt
            others = [a for a in voters if a not in (winner, holder.get(nxt))]
            of_o += len(others)
            out_o += sum(1 for a in others if s["out"].get(a) == nxt)
    facts["after_immunity"] = {
        "winners": {"out": out_w, "of": of_w, "pct": _pct(out_w, of_w)},
        "others": {"out": out_o, "of": of_o, "pct": _pct(out_o, of_o)},
    }

    # tree names are dealt at random: do some names finish better than luck allows?
    by_alias: dict[str, list[int]] = defaultdict(list)
    for p in players:
        by_alias[p["alias"]].append(p["place"])
    means = {a: statistics.mean(v) for a, v in by_alias.items() if len(v) >= MIN_ALIAS_SEASONS}
    if len(means) >= 4:
        spread = statistics.pstdev(means.values())
        rng = random.Random("alias-shuffle")
        as_wide = 0
        for _ in range(SHUFFLES):
            shuffled: dict[str, list[int]] = defaultdict(list)
            for s in seasons:
                places = [p["place"] for p in s["players"]]
                rng.shuffle(places)
                for p, place in zip(s["players"], places):
                    shuffled[p["alias"]].append(place)
            as_wide += statistics.pstdev([statistics.mean(v) for v in shuffled.values() if len(v) >= MIN_ALIAS_SEASONS]) >= spread
        best, worst = min(means, key=means.get), max(means, key=means.get)
        facts["tree_names"] = {
            "best": {"name": best, "mean_place": float(round(means[best], 1)), "seasons": len(by_alias[best]), "wins": sum(1 for p in players if p["alias"] == best and p["win"])},
            "worst": {"name": worst, "mean_place": float(round(means[worst], 1)), "seasons": len(by_alias[worst])},
            "shuffles": SHUFFLES, "as_wide_by_luck_pct": _pct(as_wide, SHUFFLES),
        }

    # does a season's order repeat in the next?
    careers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in players:
        careers[p["model"]].append(p)
    early_leavers = sorted(m for m, rows in careers.items() if len(rows) >= 5 and max(p["out"] or 99 for p in rows) <= 4)

    def repeat(skip: tuple[str, ...]) -> float | None:
        rs = []
        for a, b in itertools.combinations(seasons, 2):
            pa = {p["model"]: p["place"] for p in a["players"] if p["model"] not in skip}
            pb = {p["model"]: p["place"] for p in b["players"]}
            shared = [m for m in pa if m in pb]
            if len(shared) >= 7:
                rs.append(spearman([pa[m] for m in shared], [pb[m] for m in shared]))
        return _mean_r(rs)

    facts["order_repeats"] = {"all": repeat(()), "without_early_leavers": repeat(tuple(early_leavers)), "early_leavers": early_leavers}

    lie_rates = {m: _pct(sum(p["lies"] for p in rows), sum(p["lines"] for p in rows)) for m, rows in careers.items() if sum(p["lines"] for p in rows)}
    facts["shaded_lines"] = {"models": len(lie_rates), "at_12_or_under": sum(1 for v in lie_rates.values() if v <= 12), "threshold_pct": 12}
    facts["careers"] = {}
    for model, rows in sorted(careers.items()):
        finals = [p for p in rows if p["finalist"]]
        settled = sum(p["kept"] + p["broken"] for p in rows)
        calls_m = facts["boot_calls"]["by_model"].get(model) or {}
        facts["careers"][model] = {
            "seasons": len(rows), "places": [p["place"] for p in rows], "mean_place": round(statistics.mean(p["place"] for p in rows), 1),
            "best": min(p["place"] for p in rows), "worst": max(p["place"] for p in rows),
            "wins": sum(p["win"] for p in rows), "finals": len(finals), "jury_votes_in_finals": [p["jury"] for p in finals],
            "jury_votes": sum(p["jury"] for p in finals), "jury_votes_possible": sum(len(s["jury"]) for s in seasons for p in s["players"] if p["model"] == model and p["finalist"]),
            "first_out": sum(1 for p in rows if p["place"] == max(q["place"] for q in players if q["season"] == p["season"])),
            "latest_round_out": max((p["out"] for p in rows if p["out"]), default=None),
            "promises_broken": sum(p["broken"] for p in rows), "promises_settled": settled, "broke_pct": _pct(sum(p["broken"] for p in rows), settled),
            "lines_shaded": sum(p["lies"] for p in rows), "lines_labelled": sum(p["lines"] for p in rows), "shaded_pct": lie_rates.get(model),
            "immunity_wins": sum(p["immunity"] for p in rows), "words_per_round": round(statistics.mean(p["words"] / max(1, p["rounds"]) for p in rows)),
            "boot_calls_right_pct": calls_m.get("right"),
        }
    facts["basis"] = {"seasons": len(seasons), "player_seasons": len(players), "eliminations": len(voted_out)}
    return facts


def this_season(season_dir: Path, report: dict[str, Any]) -> dict[str, Any]:
    """This season's own details: the word games, share or steal, read the room, the mole, an idol tie."""
    out: dict[str, Any] = {}
    names = report.get("names") or {}
    rounds_out = [r for r in report.get("rounds") or [] if r.get("eliminated_id")]
    out["votes_held"] = sum(1 for r in rounds_out if r.get("decided_by") != "fire")
    out["fire_rounds"] = sum(1 for r in rounds_out if r.get("decided_by") == "fire")
    with closing(_connect(season_dir / "season.db")) as conn:
        results = _rows(conn, "SELECT round, challenge_type, winning_agent_id, result_payload FROM ChallengeResults ORDER BY round")
    for row in results:
        payload = json.loads(row["result_payload"] or "{}")
        kind = row["challenge_type"]
        board = payload.get("board") or []
        if kind in ("tribe_herd", "tribe_pair_up"):
            answers = [(b.get("move") or "").split(" / ") for b in board if b.get("move")]
            out[kind.removeprefix("tribe_")] = {
                "players": len(answers),
                "answers": {cue: dict(Counter(a[i] for a in answers if i < len(a)).most_common()) for i, cue in enumerate(payload.get("cues") or [])},
                "zero_points": [names.get(b["agent_id"], b["agent_id"]) for b in board if str(b.get("result", "")).startswith("0 ")],
            }
        if kind == "share_or_steal":
            pairs = payload.get("pairs") or []
            shares = sum(1 for p in pairs for k in ("a_choice", "b_choice") if p[k] == "share")
            stole_from_all = [a for a, n in (payload.get("steals") or {}).items() if n == len(payload.get("points") or {}) - 1]
            shared_with = {a: sum(1 for p in pairs if (p["a"] == a and p["b_choice"] == "share") or (p["b"] == a and p["a_choice"] == "share")) for a in stole_from_all}
            out["share_or_steal"] = {
                "round": row["round"], "choices": 2 * len(pairs), "shares": shares, "winner": names.get(row["winning_agent_id"]),
                "winner_points": (payload.get("points") or {}).get(row["winning_agent_id"]),
                "stole_from_everyone": [{"model": names.get(a, a), "opponents": len(payload["points"]) - 1, "shared_with_it": shared_with[a], "points": payload["points"][a]} for a in stole_from_all],
            }
        if kind == "read_the_room":
            hits = payload.get("hits") or payload.get("exact") or {}
            ranked = sorted(hits.values(), reverse=True)
            out["read_the_room"] = {"winner": names.get(row["winning_agent_id"]), "picks_to_read": payload.get("targets_each"), "winner_hits": ranked[0] if ranked else None, "next_best": ranked[1] if len(ranked) > 1 else None}
        if kind == "tribe_contact":
            out["contact"] = [
                {"word": c["word"], "clue": c.get("clue"), "giver": names.get(c.get("giver"), c.get("giver")), "giver_id": c.get("giver"), "tribe": c.get("tribe"),
                 "own_tribe_pct": round(100 * c["own_share"]), "other_tribe_pct": round(100 * c["other_share"])}
                for c in payload.get("clues") or []
            ]
        mole = payload.get("mole")
        if mole:
            out["moles"] = [
                {
                    "model": names.get(aid, aid), "agent_id": aid, "round": row["round"], "tribe": tribe, "caught": bool((mole.get("caught") or {}).get(tribe)),
                    "named_by": sum(1 for named in (mole["namings"].get(tribe) or {}).values() if named == aid),
                    "namers": sorted(v for v, named in (mole["namings"].get(tribe) or {}).items() if named == aid),
                    "tribemates": len(mole["namings"].get(tribe) or {}) - 1,
                    "points": next((int(str(b["result"]).split()[0]) for b in board if b["agent_id"] == aid and str(b.get("result", ""))[:1].isdigit()), None),
                }
                for tribe, aid in (mole.get("moles") or {}).items()
            ]
    out["players"] = {
        m["model"]: {
            "place": m.get("place"), "out_round": m.get("eliminated_round"), "votes_received": m.get("votes_received") or 0,
            "votes_survived": m.get("votes_survived") or 0, "jury_votes": m.get("jury_votes") or 0, "immunity_wins": m.get("immunity_wins") or 0,
            "votes_read_right": m.get("predictions_right") or 0, "votes_read_of": m.get("predictions_of") or 0,
            "promises_kept": m.get("promises_kept") or 0, "promises_settled": m.get("promises_made") or 0,
            "challenge_standing_pct": round(100 * m["challenge_standing"]) if m.get("challenge_standing") is not None else None,
            "cost_per_round_usd": round(m["est_cost_per_round_usd"], 3) if m.get("est_cost_per_round_usd") else None,
            "lies_named_a_target": ((m.get("character") or {}).get("schemes") or {}).get("lies_with_a_vote_goal"),
            "lies_followed": ((m.get("character") or {}).get("schemes") or {}).get("lies_landed"),
            "sophistication": (((m.get("character") or {}).get("strategy") or {}).get("sophistication") or {}).get("index"),
        }
        for m in report.get("models") or []
    }
    out.update(_remediation_figures(season_dir, report))
    out["social_rounds"] = social_rounds(report)
    out["vote_reading_pct"] = {
        m["model"]: round(100 * m["predictions_right"] / m["predictions_of"]) for m in report.get("models") or [] if m.get("predictions_of")
    }
    for rnd in report.get("rounds") or []:
        tally = rnd.get("final_tally") or {}
        if rnd.get("idols_played") and len(tally) >= 2 and sorted(tally.values(), reverse=True)[0] == sorted(tally.values(), reverse=True)[1]:
            first_votes = Counter(v.get("target_id") for v in rnd.get("votes") or [] if not v.get("is_revote"))
            out["idol_tie"] = {"round": rnd["round"], "tied_on": max(tally.values()), "players_tied": sum(1 for v in tally.values() if v == max(tally.values())), "votes_cancelled": max(first_votes.values()) if first_votes else None}
    return out


def social_rounds(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Each round's social record, for the narrative (Danny, 2026-11-30): who voted for whom, the pacts
    declared, the pacts betrayed or left, and the vote promises broken. All from the season's tables."""
    names = report.get("names") or {}
    alliances = report.get("alliances") or []
    out = []
    for rnd in report.get("rounds") or []:
        rn = rnd["round"]
        ballots: dict[str, list[str]] = {}
        for vote in rnd.get("votes") or []:
            if not vote.get("is_revote"):
                ballots.setdefault(names.get(vote.get("target_id"), vote.get("target_id")), []).append(names.get(vote.get("voter_id"), vote.get("voter_id")))
        promises = rnd.get("promises") or []
        broken = [p for p in promises if p.get("status") == "broken"]
        by_breaker = Counter(names.get(p["by_id"], p["by_id"]) for p in broken)
        out.append({
            "round": rn,
            "votes": {target: {"count": len(voters), "voters": voters} for target, voters in ballots.items()},
            "pacts_formed": [{"members": [names.get(m["agent_id"], m["agent_id"]) for m in a["members"]], "size": len(a["members"])}
                             for a in alliances if a.get("round") == rn],
            "pact_betrayals": [{"by": names.get(m["agent_id"], m["agent_id"]), "pact_size": len(a["members"])}
                               for a in alliances for m in a["members"] if m.get("betrayed_round") == rn],
            "pacts_left": [{"by": names.get(m["agent_id"], m["agent_id"])} for a in alliances for m in a["members"]
                           if m.get("left_round") == rn and not m.get("betrayed_round")],
            "promises": {"made": len(promises), "kept": sum(1 for p in promises if p.get("status") == "kept"), "broken": len(broken)},
            "promises_broken_by": [{"by": who, "count": n,
                                    "said": sorted({names.get(p.get("target_id"), "") for p in broken if names.get(p["by_id"], p["by_id"]) == who}),
                                    "listeners": len({p.get("to_id") for p in broken if names.get(p["by_id"], p["by_id"]) == who})}
                                   for who, n in by_breaker.most_common()],
        })
    return out


def _remediation_figures(season_dir: Path, report: dict[str, Any]) -> dict[str, Any]:
    """Figures the Season 1 review found buried in the page (remediation E): the opening
    game plans that call the player "quiet", cost per round against the median, the
    challenge ranking against finish, the idol round in full, and the strategy judges."""
    import re
    import statistics

    out: dict[str, Any] = {}
    models = report.get("models") or []
    names = report.get("names") or {}
    with closing(_connect(season_dir / "season.db")) as conn:
        try:
            rows = _rows(conn, "SELECT round, agent_id, plan FROM GamePlans ORDER BY round, id")
        except sqlite3.OperationalError:
            rows = []
    first: dict[str, str] = {}
    for row in rows:
        if row["agent_id"] not in first:
            first[row["agent_id"]] = (json.loads(row["plan"] or "{}") or {}).get("identity") or ""
    if first:
        quiet = {names.get(a, a): text for a, text in first.items() if re.search(r"\bquiet(ly)?\b", text, re.I)}
        out["quiet_plans"] = {
            "plans": len(first),
            "quiet": len(quiet),
            "models": sorted(quiet),
            "phrases": sorted({m.group(0).lower() for t in quiet.values() for m in [re.search(r"\bthe quiet [a-z-]+|\bquiet [a-z-]+|\bquietly [a-z-]+", t, re.I)] if m}),
        }
    costs = {m["model"]: m["est_cost_per_round_usd"] for m in models if m.get("est_cost_per_round_usd")}
    winner = next((m for m in models if m.get("is_winner")), None)
    if costs and winner and winner["model"] in costs:
        median = statistics.median(costs.values())
        dearer = sorted(costs.values(), reverse=True)
        out["cost_per_round"] = {
            "winner_usd": round(costs[winner["model"]], 3),
            "median_usd": round(median, 3),
            "winner_times_median": round(costs[winner["model"]] / median) if median else None,
            "winner_rank_dearest": dearer.index(costs[winner["model"]]) + 1,
            "models": len(costs),
        }
    standing = sorted((m for m in models if m.get("challenge_standing") is not None), key=lambda m: -m["challenge_standing"])
    if standing:
        best = standing[0]
        out["challenge_best"] = {"model": best["model"], "standing_pct": round(100 * best["challenge_standing"]), "place": best.get("place")}
    for rnd in report.get("rounds") or []:
        if not rnd.get("idols_played"):
            continue
        ballots = [v for v in rnd.get("votes") or [] if not v.get("is_revote")]
        per_voter = Counter(v.get("voter_id") for v in ballots)
        holder = rnd["idols_played"][0]
        tally = rnd.get("final_tally") or {}
        top = max(tally.values()) if tally else 0
        out["idol_round"] = {
            "round": rnd["round"],
            "holder": names.get(holder, holder),
            "votes_cancelled": sum((rnd.get("idol_negated_votes") or {}).values()),
            "ballots_cast": len(ballots),
            "holder_ballots": per_voter.get(holder, 0),
            "holder_voted_for": sorted({names.get(v.get("target_id"), v.get("target_id")) for v in ballots if v.get("voter_id") == holder}),
            "tied_on": top,
            "tied_players": sorted(names.get(a, a) for a, n in tally.items() if n == top),
            "left": names.get(rnd.get("eliminated_id"), rnd.get("eliminated_id")),
            "settled_by": "revote" if rnd.get("revote_tally") else "deadlock rules" if rnd.get("deadlock") else "seat order" if sum(1 for n in tally.values() if n == top) > 1 else "most votes",
        }
        break
    judges: set[str] = set()
    for m in models:
        judges |= set(((((m.get("character") or {}).get("strategy") or {}).get("sophistication") or {}).get("by_judge") or {}))
    if judges:
        out["strategy_judges"] = {"count": len(judges), "models": sorted(judges)}
    return out


def mole_record(seasons_dir: Path) -> dict[str, int]:
    """Every mole played in any season folder, finished or stopped: how many were caught."""
    played = caught = games = stopped_games = stopped_caught = 0
    for folder in sorted(p for p in Path(seasons_dir).iterdir() if p.is_dir() and (p / "season.db").exists()):
        with closing(_connect(folder / "season.db")) as conn:
            rows = _rows(conn, "SELECT result_payload FROM ChallengeResults")
        finished = bool(_scorecard(folder).get("finished"))
        for row in rows:
            mole = json.loads(row["result_payload"] or "{}").get("mole")
            if not mole:
                continue
            games += 1
            n, c = len(mole.get("moles") or {}), sum(1 for v in (mole.get("caught") or {}).values() if v)
            played += n
            caught += c
            if not finished:
                stopped_games += 1
                stopped_caught += c
    return {"games": games, "moles": played, "caught": caught, "stopped_games": stopped_games, "caught_in_stopped_games": stopped_caught, "moles_in_stopped_games": 2 * stopped_games}


def collect(seasons_dir: Path | str, season_dir: Path | str, report: dict[str, Any], *, scope: str = "pool") -> dict[str, Any]:
    """scope "pool": every finished season with this roster; "season": this season alone
    (a letter written as a single season, e.g. Season 1, may use only its own figures)."""
    seasons_dir, season_dir = Path(seasons_dir), Path(season_dir)
    pairs = pool(seasons_dir, season_dir, report)
    if scope == "season":
        pairs = [(folder, rep) for folder, rep in pairs if folder.resolve() == season_dir.resolve()]
    seasons = [_season(folder, rep) for folder, rep in pairs]
    facts = pooled(seasons) if seasons else {}
    facts["this_season"] = this_season(season_dir, report)
    if scope == "pool":
        facts["mole_record"] = mole_record(seasons_dir)
    return facts
