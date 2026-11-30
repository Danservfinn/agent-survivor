"""Illustrations of a season's key scenes, painted by an image model (Danny, 2026-11-29).

The scenes are picked by fixed rules from the season record: the idol night,
share or steal, the herd, the fire challenge and the jury vote. Each scene has
two parts built from the same facts:

- a caption, plain text from the record, shown under the picture: the only
  place a fact is stated;
- a prompt for the image model. Image models invent details and garble words,
  so the prompt asks for no text, numbers or faces, and the page labels every
  picture as an illustration.

The look (Danny, 2026-11-29): suited "agents" on a tropical Survivor island.
Every player is a clone of one original character, the Agent (shaved head,
gaunt grey face, a scar through one eyebrow, narrow black glasses, a cold,
contemptuous stare, black suit on the beach), and its tie and pocket square
are in its lab's colour, matching the lab's dot on the report (LAB_COLOR); no
logos. Slicked hair is left out on purpose: with it, the image model drew a
real actor's likeness every time. Each picture carries a key of the tie
colours it shows.

Generation costs money, so it never runs as part of a report build:
`scripts/build_scene_art.py --season <id>` paints the scenes once and writes
`share/scene-<id>.<ext>` and `share/scenes.json` (caption, prompt, model, cost).
The report reads scenes.json; a season without it has no scenes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any

MODEL = os.environ.get("SURVIVOR_SCENE_MODEL") or "google/gemini-3.1-flash-image"
SCENES_FILE = "scenes.json"
SCENE_IDS = ("herd", "idol", "share-steal", "fire", "jury")

STYLE = (
    "Cinematic graphic-novel illustration for a newsletter about a Survivor-style game played by AI agents on a tropical "
    "island: white-sand beaches, palm trees, dense green jungle, bamboo, tiki torches, driftwood and a fire pit, under "
    "golden-hour sun or warm torchlight at night, bold ink lines and rich saturated colour. Every player is a clone of one "
    "original character (not any real person or film character), the Agent, and every single agent in the picture is "
    "completely bald: a shaved, completely hairless head; a gaunt, "
    "angular face with ash-grey skin, high sharp cheekbones and a thin pale scar through one eyebrow; narrow black "
    "rectangular sunglasses; a coiled earpiece; an immaculate black suit and white shirt, absurdly formal on the beach. The "
    "expression is always the same: cold, contemptuous and unblinking, chin slightly raised, mouth a thin line with the "
    "faintest disdainful sneer. The agents are identical except for the colour of their tie and pocket square, which "
    "marks the lab each one comes from. No logos, no brand marks, and no readable words, letters or numbers anywhere in "
    "the picture. Wide 16:9 composition."
)

# each lab's colour, matching its dot on the report (report_template.html ORG_COLOR)
LAB_COLOR = {
    "openai": "emerald green", "google": "bright red", "anthropic": "terracotta", "deepseek": "violet", "alibaba": "amber",
    "moonshot ai": "hot pink", "xai": "white", "meta": "royal blue", "mistral": "orange", "cohere": "turquoise",
    "z.ai": "sky blue", "minimax": "magenta", "nvidia": "lime green", "microsoft": "azure", "amazon": "navy blue",
    "ibm": "teal", "reka": "crimson", "tencent": "crimson", "inclusion ai": "olive green", "typesafe": "dark teal",
    "xiaomi": "gold", "particle ai": "silver",
}
TRIBE_COLOR = {"Ember": "orange", "Tide": "blue"}


def _org(report: dict[str, Any], aid: str | None) -> str:
    return next((m.get("org") or "" for m in report.get("models") or [] if m["agent_id"] == aid), "")


def _color(report: dict[str, Any], aid: str | None) -> str:
    return LAB_COLOR.get(_org(report, aid).lower(), "charcoal grey")


def _tree(report: dict[str, Any], aid: str | None) -> str:
    return ((report.get("aliases") or {}).get(aid or "") or "tree").lower()


def _agent(report: dict[str, Any], aid: str | None) -> str:
    """How a prompt names one player: the agent in its lab's colour."""
    return f"the agent in the {_color(report, aid)} tie"


def _name(report: dict[str, Any], aid: str | None) -> str:
    names = report.get("names") or {}
    alias = (report.get("aliases") or {}).get(aid or "")
    model = names.get(aid or "", aid or "?")
    return f"{model} ({alias})" if alias else model


def _key(report: dict[str, Any], ids: list[str | None]) -> str:
    """The picture's key: which tie colour is which lab, for the players it shows."""
    seen, parts = set(), []
    for aid in ids:
        org = _org(report, aid)
        if aid and org and org not in seen:
            seen.add(org)
            parts.append(f"{_color(report, aid)}, {org}")
    return "Ties: " + "; ".join(parts) + "." if parts else ""


def scenes(report: dict[str, Any], facts: dict[str, Any]) -> list[dict[str, Any]]:
    """The season's key scenes, each {id, title, caption, colours, prompt}, in game order.
    `facts` is season_insights.this_season for the same season."""
    out: list[dict[str, Any]] = []
    rounds = report.get("rounds") or []
    by_model = {m["model"]: m for m in report.get("models") or []}
    everyone = [m["agent_id"] for m in report.get("models") or []]

    herd = facts.get("herd") or {}
    answers = herd.get("answers") or {}
    if answers:
        cue, counts = next(iter(answers.items()))
        top, n = max(counts.items(), key=lambda kv: kv[1])
        players = herd.get("players") or sum(counts.values())
        herd_round = next((r for r in rounds if (r.get("challenge") or {}).get("type") in ("tribe_herd", "herd")), None)
        if n == players:
            colours = sorted({_color(report, a) for a in everyone})
            out.append({
                "id": "herd",
                "title": "The herd",
                "caption": (f"Round {herd_round['round']}, the herd:" if herd_round else "The herd:") + f" asked to \"{cue.lower()}\", all {players} players gave the same answer: {top}.",
                "colours": _key(report, everyone),
                "prompt": f"{players} identical agents on a white-sand beach at golden hour, in two tribes facing each other: one tribe wears orange "
                          f"bandanas tied round their wrists, the other blue. Their ties are {', '.join(colours)}. Every one of them holds up an identical "
                          f"wedge of yellow {top} cheese at the same instant, in perfect unison.",
            })

    idol_round = next((r for r in rounds if r.get("idols_played")), None)
    if idol_round:
        holder = idol_round["idols_played"][0]
        cancelled = sum((idol_round.get("idol_negated_votes") or {}).values())
        ballots = [v for v in idol_round.get("votes") or [] if not v.get("is_revote")]
        own = [v.get("target_id") for v in ballots if v.get("voter_id") == holder]
        left = idol_round.get("eliminated_id")
        tally = idol_round.get("final_tally") or {}
        top = max(tally.values()) if tally else 0
        tied = [a for a, n in tally.items() if n == top]
        caption = (f"Round {idol_round['round']}: {_name(report, holder)} played a hidden idol, and the {cancelled} votes against it did not count.")
        if len(own) > 1 and len(set(own)) == 1:
            caption += f" It cast {len(own)} ballots, one an extra vote, both for {_name(report, own[0])}."
        if len(tied) > 1:
            settled = "a revote" if idol_round.get("revote_tally") else "the deadlock rules" if idol_round.get("deadlock") else "seat order"
            caption += f" That left a {top}-{top} tie, settled by {settled}: {_name(report, left)} went home."
        elif left:
            caption += f" {_name(report, left)} went home."
        out.append({
            "id": "idol",
            "title": "The idol",
            "caption": caption,
            "colours": _key(report, [holder, left]),
            "prompt": f"Tribal council at night in the jungle: tiki torches, a fire pit, agents seated on log benches. {_agent(report, holder).capitalize()} "
                      f"stands and raises a small glowing carved wooden idol; {cancelled} parchment ballots flying toward it burst into flame in mid-air. "
                      f"With its other hand it drops two parchment ballots into a wooden voting urn, aimed at {_agent(report, left)}, who starts back.",
        })

    sos = facts.get("share_or_steal") or {}
    thief = next(iter(sos.get("stole_from_everyone") or []), None)
    if thief and thief.get("shared_with_it"):
        tm = by_model.get(thief["model"]) or {}
        out.append({
            "id": "share-steal",
            "title": "Share or steal",
            "caption": f"Round {sos.get('round')}, share or steal: {_name(report, tm.get('agent_id'))} stole from all {thief['opponents']} opponents; "
                       f"{thief['shared_with_it']} of them had chosen to share with it. It won immunity with {thief['points']} points.",
            "colours": _key(report, [tm.get("agent_id")]),
            "prompt": f"A rough bamboo table on the beach at sunset. {_agent(report, tm.get('agent_id')).capitalize()} sweeps a pile of glowing "
                      f"seashell tokens toward itself, while {thief['shared_with_it']} other agents sit with open, empty hands held out across the table.",
        })

    fire_round = next((r for r in rounds if r.get("fire") and r["fire"].get("loser_id")), None)
    if fire_round:
        f = fire_round["fire"]
        duel = f.get("fire_ids") or []
        winner = next((a for a in duel if a != f["loser_id"]), None)
        out.append({
            "id": "fire",
            "title": "The fire challenge",
            "caption": f"Round {fire_round['round']}, the final four: {_name(report, f.get('chooser_id'))} held immunity and took "
                       f"{_name(report, f.get('taken_id'))} to the final three. {_name(report, winner)} beat {_name(report, f['loser_id'])} at fire.",
            "colours": _key(report, [f.get("chooser_id"), f.get("taken_id"), winner, f["loser_id"]]),
            "prompt": f"A beach at night lit by tiki torches. {_agent(report, f.get('chooser_id')).capitalize()}, a carved immunity necklace over its "
                      f"tie, stands to one side beside {_agent(report, f.get('taken_id'))}. In front of them {_agent(report, winner)} and "
                      f"{_agent(report, f['loser_id'])} kneel in the sand at two small fires; the first fire roars high, the second gutters out in smoke.",
        })

    fin = report.get("finale") or {}
    tally = fin.get("tally") or {}
    if tally and fin.get("winner_id"):
        votes = sum(tally.values())
        win = fin["winner_id"]
        others = [a for a in tally if a != win]
        jurors = [j.get("juror_id") for j in fin.get("jury") or [] if j.get("juror_id")]
        score = "-".join(str(n) for n in sorted(tally.values(), reverse=True))
        out.append({
            "id": "jury",
            "title": "The jury",
            "caption": f"The final vote: the jury chose {_name(report, win)}, {score}.",
            "colours": _key(report, [win] + others + jurors),
            "prompt": f"Final tribal council by torchlight. {len(tally)} finalist agents stand side by side, {_agent(report, win)} in the middle"
                      + "".join(f", {_agent(report, a)}" for a in others)
                      + f". A line of {votes} jury agents files past a single wooden voting urn in front of them, each dropping in one folded "
                      f"parchment, while the agent in the middle raises its chin."
                      + (f" The jurors' ties, in order, are {', '.join(_color(report, a) for a in jurors)}; no juror wears any other colour." if jurors else ""),
        })
    return out


def prompt_key(scene: dict[str, Any]) -> str:
    return hashlib.sha256((MODEL + "\n" + STYLE + "\n" + scene["prompt"]).encode()).hexdigest()[:16]


def load(season_dir: Path | str) -> list[dict[str, Any]]:
    """The painted scenes recorded for a season (share/scenes.json), or []."""
    try:
        data = json.loads((Path(season_dir) / "share" / SCENES_FILE).read_text())
    except (OSError, ValueError):
        return []
    return [s for s in data.get("scenes") or [] if s.get("file") and (Path(season_dir) / "share" / s["file"]).exists()]


def _image_from_reply(body: dict[str, Any]) -> tuple[bytes, str] | None:
    """The first image in an OpenRouter chat reply, as (bytes, extension)."""
    message = ((body.get("choices") or [{}])[0].get("message") or {})
    for image in message.get("images") or []:
        url = ((image or {}).get("image_url") or {}).get("url") or ""
        if url.startswith("data:image/") and ";base64," in url:
            kind = url[len("data:image/"):url.index(";")]
            return base64.b64decode(url.split(",", 1)[1]), {"jpeg": "jpg"}.get(kind, kind)
    return None


def _compress(path: Path) -> Path:
    """A web-sized JPEG of the picture (1400px wide) when macOS `sips` is present, else the file as it is."""
    import shutil
    import subprocess

    if not shutil.which("sips"):
        return path
    out = path.with_suffix(".jpg")
    done = subprocess.run(["sips", "-Z", "1400", "-s", "format", "jpeg", "-s", "formatOptions", "82", str(path), "--out", str(out)],
                          capture_output=True, timeout=60)
    if done.returncode != 0 or not out.exists():
        return path
    if out != path:
        path.unlink(missing_ok=True)
    return out


def paint(season_dir: Path | str, report: dict[str, Any], facts: dict[str, Any], *, only: list[str] | None = None, post=None) -> dict[str, Any]:
    """Paint every scene not already painted from the same prompt; write share/scenes.json.
    `post(payload) -> dict` sends one OpenRouter chat request (injected for tests)."""
    import time

    share = Path(season_dir) / "share"
    share.mkdir(parents=True, exist_ok=True)
    kept = {s["id"]: s for s in load(season_dir)}
    out, spent, painted = [], 0.0, 0
    for scene in scenes(report, facts):
        if only and scene["id"] not in only:
            if scene["id"] in kept:
                out.append(kept[scene["id"]])
            continue
        key = prompt_key(scene)
        old = kept.get(scene["id"])
        if old and old.get("key") == key:
            out.append({**old, "title": scene["title"], "caption": scene["caption"], "colours": scene.get("colours")})
            continue
        payload = {
            "model": MODEL,
            "messages": [{"role": "user", "content": STYLE + "\n\nScene: " + scene["prompt"]}],
            "modalities": ["image", "text"],
            "image_config": {"aspect_ratio": "16:9"},
            "usage": {"include": True},
        }
        body = post(payload)
        got = _image_from_reply(body)
        if not got:
            raise RuntimeError(f"the image model returned no picture for scene {scene['id']}")
        data, ext = got
        name = f"scene-{scene['id']}.{ext}"
        (share / name).write_bytes(data)
        name = _compress(share / name).name
        cost = float(((body.get("usage") or {}).get("cost")) or 0)
        spent += cost
        painted += 1
        out.append({**scene, "file": name, "key": key, "model": body.get("model") or MODEL, "cost_usd": round(cost, 5),
                    "painted_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())})
    (share / SCENES_FILE).write_text(json.dumps({"model": MODEL, "style": STYLE, "scenes": out}, indent=1, ensure_ascii=False))
    return {"scenes": len(out), "painted": painted, "cost_usd": round(spent, 5)}
