"""Illustrations of a season's key scenes, painted by an image model (Danny, 2026-11-29).

The scenes are picked by fixed rules from the season record: the idol night,
share or steal, the herd, the fire challenge and the jury vote. Each scene has
two parts built from the same facts:

- a caption, plain text from the record, shown under the picture: the only
  place a fact is stated;
- a prompt for the image model. Image models invent details and garble words,
  so the prompt asks for no text, numbers or faces, and the page labels every
  picture as an illustration.

The look (Danny, 2026-11-29): the players are "agents" in a green-lit
digital-noir world, an original homage to the suited agents of 1999 cyberpunk
cinema. Every agent is a clone of one original character, the Agent: shaved
head, gaunt grey face, a scar through one eyebrow, narrow black glasses and a
cold, contemptuous stare (Danny wanted the glasses and the expression), told
apart only by a small leaf pin of the tree it played as
(Larch, Birch, Laurel ...). No named film character, no real actor's likeness,
no film logos or frames: the models have no faces, and the game never shows
them a model name.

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
    "Cinematic illustration for a newsletter about a strategy game played by AI agents. Digital-noir look: "
    "everything tinted sickly green, hard overhead light, deep shadows, faint vertical streams of falling green "
    "code glyphs in the background, slight film grain, graphic-novel shading. Every player is an anonymous agent "
    "(not any real person or film character), an original design called simply the Agent: a shaved, completely hairless "
    "head; a gaunt, angular face with ash-grey skin, high sharp cheekbones and a thin pale scar running down through one "
    "eyebrow; narrow black rectangular sunglasses; a coiled earpiece; black suit, white shirt, black tie, silver tie clip. "
    "The expression is always the same: cold, contemptuous and unblinking, chin slightly raised, mouth pressed into a thin "
    "line with the faintest disdainful sneer. All agents are identical clones of the Agent except for a small enamel lapel "
    "pin shaped like the leaf of a tree. No logos, and no readable words, letters or numbers anywhere in the "
    "picture. Wide 16:9 composition."
)


def _agent(report: dict[str, Any], aid: str | None) -> str:
    """How a prompt names one player: an identical agent told apart by a leaf pin."""
    return f"the agent with the {_tree(report, aid)}-leaf pin"


def _tree(report: dict[str, Any], aid: str | None) -> str:
    return ((report.get("aliases") or {}).get(aid or "") or "tree").lower()


def _name(report: dict[str, Any], aid: str | None) -> str:
    names = report.get("names") or {}
    alias = (report.get("aliases") or {}).get(aid or "")
    model = names.get(aid or "", aid or "?")
    return f"{model} ({alias})" if alias else model


def scenes(report: dict[str, Any], facts: dict[str, Any]) -> list[dict[str, Any]]:
    """The season's key scenes, each {id, title, caption, prompt}, in game order.
    `facts` is season_insights.this_season for the same season."""
    out: list[dict[str, Any]] = []
    rounds = report.get("rounds") or []
    by_model = {m["model"]: m for m in report.get("models") or []}

    herd = facts.get("herd") or {}
    answers = herd.get("answers") or {}
    if answers:
        cue, counts = next(iter(answers.items()))
        top, n = max(counts.items(), key=lambda kv: kv[1])
        players = herd.get("players") or sum(counts.values())
        herd_round = next((r["round"] for r in rounds if (r.get("challenge") or {}).get("type") in ("tribe_herd", "herd")), None)
        if n == players:
            out.append({
                "id": "herd",
                "title": "The herd",
                "caption": (f"Round {herd_round}, the herd:" if herd_round else "The herd:") + f" asked to \"{cue.lower()}\", all {players} players gave the same answer: {top}.",
                "prompt": f"{players} identical agents stand shoulder to shoulder in two rows down a long green-lit corridor, every one "
                          f"holding up an identical wedge of yellow {top} cheese at the same instant, in perfect unison.",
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
            "prompt": f"A stark green interrogation room set up as a council, agents seated around a steel table. {_agent(report, holder).capitalize()} "
                      f"stands and raises a small glowing carved idol; {cancelled} paper ballots flying toward it dissolve into streams of green code. "
                      f"With its other hand it drops two ballots into a steel ballot box, aimed at {_agent(report, left)} across the table, who starts back.",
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
            "prompt": f"A long steel table in a green-lit room. {_agent(report, tm.get('agent_id')).capitalize()} sweeps a pile of glowing green tokens "
                      f"toward itself, while {thief['shared_with_it']} other agents sit with open, empty hands held out across the table.",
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
            "prompt": f"A dark rooftop at night under falling green code. {_agent(report, f.get('chooser_id')).capitalize()}, a gleaming immunity "
                      f"necklace over its tie, stands to one side beside {_agent(report, f.get('taken_id'))}. In front of them {_agent(report, winner)} "
                      f"and {_agent(report, f['loser_id'])} kneel over two small fires; the first fire roars high, the second gutters out.",
        })

    fin = report.get("finale") or {}
    tally = fin.get("tally") or {}
    if tally and fin.get("winner_id"):
        votes = sum(tally.values())
        win = fin["winner_id"]
        score = "-".join(str(n) for n in sorted(tally.values(), reverse=True))
        out.append({
            "id": "jury",
            "title": "The jury",
            "caption": f"The final vote: the jury chose {_name(report, win)}, {score}.",
            "prompt": f"A green-lit hall. Exactly {len(tally)} steel ballot boxes stand in a row on a long table, and behind each stands one finalist: "
                      f"{_agent(report, win)} behind the middle box"
                      + "".join(f", {_agent(report, a)} behind another" for a in tally if a != win)
                      + f". Exactly {votes} jurors, identical faceless agents just like the finalists, stand in a line facing them, and every one "
                      f"of them reaches toward the open middle box and drops a glowing green token into it, so it overflows with light. Only the "
                      f"middle box is open; the two side boxes are padlocked shut and dark, and no hand or token is near them.",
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
            out.append({**old, "title": scene["title"], "caption": scene["caption"]})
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
