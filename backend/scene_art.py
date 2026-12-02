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
blank stare and small mouth, black suit on the beach, each with one small fixed
difference (VARIANTS)), and its tie and pocket square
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
SCENE_IDS = ("roster", "herd", "idol", "share-steal", "fire", "jury")

# Danny, 2026-11-30, a standing rule: the lab logos are prominent in every picture
LOGO_RULE = (
    "LOGO RULE: every agent's lab logo is one of the most prominent things in the picture: a big round white enamel badge, "
    "as wide as a palm, pinned high on the left chest of the suit jacket, the logo filling the badge in strong colour with a "
    "bold dark outline, clearly readable even when the agent is small in the frame, never hidden by arms, hats, leis or "
    "other agents; the same logo also large on the pocket square. Copy each logo exactly from its reference image when one "
    "is given."
)

STYLE = (
    "Cinematic graphic-novel illustration for a newsletter about a Survivor-style game played by AI agents on a tropical "
    "island: white-sand beaches, palm trees, dense green jungle, bamboo, tiki torches, driftwood and a fire pit, under "
    "golden-hour sun or warm torchlight at night, bold ink lines and rich saturated colour. Every player is a clone of one "
    "original character (not any real person or film character), the Agent: a tall ordinary human man in his twenties, young and smooth-faced, long-legged and noticeably taller than average, with a thin, slender, unathletic build, narrow sloping shoulders and a suit that "
    "hangs slightly loose (not muscular, not broad), in the style of a "
    "1990s government G-man, natural skin tone, mid-brown hair in the classic 1990s G-man business cut: short, neatly combed straight back and slightly to "
    "one side with a little gel, every hair in place, with a strongly "
    "receding hairline, premature for his age (a high, bare forehead and deep bald temples, the remaining hair cropped short), a soft, rounded jaw and a small, rounded, receding chin that slopes back toward the neck, clean-shaven, a thin pale scar through one eyebrow that is always visible; narrow, fully opaque black "
    "rectangular sunglasses that hide the eyes completely; a coiled earpiece; an immaculate black suit and white shirt, absurdly formal on the beach; every agent's suit is black, never any other colour, and every agent's hair is a natural brown, never dyed. The "
    "expression is always the same: cold, blank and unblinking, with a small, narrow mouth held in a flat neutral line: "
    "no smile, no smirk and no sneer. The agents share this look but each varies slightly, as if cast from the same mould "
    "with small differences (build, face shape, complexion; every agent is in his twenties) and one piece of tropical island flair of its own, worn "
    "with the suit; and what marks the lab each one comes from is the colour "
    "of the tie (always that colour, never black) and pocket square, and the lab's logo. " + LOGO_RULE + " No other logos or brand marks, and no readable words, letters or numbers "
    "anywhere in the picture except inside the lab logos: ballots and papers are blank, and there are no captions, speech bubbles, signatures, "
    "stamps, badges with words or watermarks. Wide 16:9 composition."
)

# the host (Danny, 2026-11-30): the classic reality-competition host, as an original character. Not a likeness of
# any real presenter: the hair (thick, wavy, black, a little long) is chosen to be unlike any real host; the role,
# outfit and props carry it.
HOST = (
    "the Host, an original character (not any real person or television presenter): a human man in his early fifties, "
    "a full head of thick, wavy jet-black hair worn a little long and swept back to the collar, clean-shaven with no "
    "beard or stubble, dark heavy eyebrows, deep-set eyes, sun-tanned, always smiling: a broad, warm, "
    "knowing grin in every picture, even at council; a faded blue short-sleeved linen button-up shirt, open at the collar, khaki shorts and "
    "leather sandals; no sunglasses, "
    "no earpiece and no suit, so he is plainly not one of the agents"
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


# one small, fixed difference per player, so each agent is recognisable from scene to scene
VARIANTS = (
    "a boyish, round face", "a slightly heavier build", "a narrower, longer face",
    "a little shorter than the others", "a faint scatter of freckles", "a slightly darker complexion",
    "a paler complexion", "slightly broader shoulders", "a longer, sharper nose", "a slightly fuller face",
    "a higher hairline than the others", "a faint, boyish stubble", "a cleft chin", "a slightly crooked nose",
    "thick dark eyebrows", "a dimple in one cheek",
)


# one piece of island flair per player, its own for the whole season (Danny, 2026-11-30)
FLAIR = (
    "a flower lei round the neck", "a straw fedora", "a red hibiscus flower in the lapel buttonhole",
    "a woven palm-frond bracelet", "flip-flops worn with the suit", "a white frangipani tucked behind one ear",
    "a straw boater hat", "trouser cuffs rolled up over bare feet", "a puka-shell bracelet", "a wide woven palm-leaf hat",
    "a coconut-shell cup always in one hand", "a sun-faded panama hat", "a bright orchid pinned to the jacket",
    "a shark-tooth pendant on a cord", "a rolled beach towel over one shoulder", "a pair of fins tucked under one arm",
)


def _model_id(report: dict[str, Any], aid: str | None) -> str:
    return next((m.get("model_id") or m.get("model") or "" for m in report.get("models") or [] if m["agent_id"] == aid), aid or "")


def _pick(options: tuple[str, ...], report: dict[str, Any], aid: str | None, salt: str) -> str:
    """The same choice for the same model in every picture of every season (Danny, 2026-11-30):
    keyed by the model id, never by seat or season."""
    digest = hashlib.sha256(f"{salt}:{_model_id(report, aid)}".encode()).hexdigest()
    return options[int(digest[:8], 16) % len(options)]


def _flair(report: dict[str, Any], aid: str | None) -> str:
    return _pick(FLAIR, report, aid, "flair")


def _variant(report: dict[str, Any], aid: str | None) -> str:
    return _pick(VARIANTS, report, aid, "variant")


def _agent(report: dict[str, Any], aid: str | None) -> str:
    """How a prompt names one player: the agent in its lab's colour, with its own small difference."""
    return f"the agent in the {_color(report, aid)} tie ({_variant(report, aid)}, {_flair(report, aid)})"


def _short(report: dict[str, Any], aid: str | None) -> str:
    return (report.get("names") or {}).get(aid or "", aid or "a player")


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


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

    # the roster portrait that opens the report: everyone, with the host, the winner front and centre
    fin0 = report.get("finale") or {}
    champ = fin0.get("winner_id")
    if everyone and champ:
        rest = [a for a in everyone if a != champ]
        out.append({
            "id": "roster",
            "title": "The roster",
            "depicts": f"The whole roster on the beach at golden hour, the host presenting them, and the winner, {_short(report, champ)}, out in front.",
            "caption": f"The roster of Season {report.get('season_number') or 1}: {len(everyone)} models and the host. "
                       f"Front and centre, the winner: {_name(report, champ)}.",
            "colours": _key(report, everyone),
            "agents": [champ] + rest,
            "logo_agents": [champ],
            "prompt": f"Every agent in this picture, the winner included, wears the same full black suit (black jacket and black "
                      f"trousers, white shirt), solid black sunglasses and an earpiece; only the tie colours differ. "
                      f"A group portrait of the whole cast on a white-sand beach at golden hour, palm trees and the sea behind, tiki torches "
                      f"in the sand. Front and centre, one step ahead of everyone and slightly larger in the frame, stands the winner, "
                      f"{_agent(report, champ)}, chin raised, the clear focus of the picture. Behind him in two loose rows stand the other "
                      f"{len(rest)} agents: {'; '.join(_agent(report, a) for a in rest)}. Count them: exactly {len(rest) + 1} agents in "
                      f"black suits are in the picture, every one fully visible, each with a different tie colour. At one side stands {HOST}, one arm out, presenting "
                      f"the cast with a long bamboo torch in his other hand.",
        })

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
                "depicts": "Every player raises an answer board at the same moment: in the herd, a tribe scored by its members giving the same answers.",
                "caption": (f"Round {herd_round['round']}, the herd:" if herd_round else "The herd:") + f" asked to \"{cue.lower()}\", all {players} players gave the same answer: {top}.",
                "colours": _key(report, everyone),
                "agents": [a for a in everyone if a],
                # twelve logos in one picture get swapped and garbled: the herd shows tie colours only
                "logo_agents": [],
                "prompt": f"{players} agents, every single one wearing solid black sunglasses and a black suit, on a white-sand beach at golden hour, in two tribes facing each other: one tribe wears orange "
                          f"bandanas tied round their wrists, the other blue. The agents are: {'; '.join(_agent(report, a) for a in everyone)}. "
                          f"Every one of them raises a small blank wooden answer board at the same instant, in perfect unison, the "
                          f"boards all turned away from the viewer so nothing on them can be seen; no food anywhere in the picture.",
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
        council = sorted({v.get("voter_id") for v in ballots if v.get("voter_id")} - {holder, left})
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
            "depicts": f"{_short(report, holder)} holds up the hidden idol as the votes cast against it burn, and drops its ballots on "
                       f"{_short(report, left)}, who starts back; the host looks on.",
            "caption": caption,
            "colours": _key(report, [holder, left]),
            # logos only for the two the scene is about: with a full council the model swaps logos
            "agents": [a for a in [holder, left] if a],
            "prompt": f"Every agent in this picture wears the same full black suit (black jacket and black trousers, white shirt), solid black sunglasses and an earpiece; only the tie colours differ. Tribal council at night in the jungle: tiki torches, a fire pit, agents seated on log benches. To one side stands "
                      f"{HOST}, watching closely with a long bamboo torch snuffer in his hand. {_agent(report, holder).capitalize()} "
                      f"stands and raises a small glowing carved wooden idol; {cancelled} parchment ballots flying toward it burst into flame in mid-air. "
                      f"With its other hand it drops two parchment ballots into a wooden voting urn, aimed at {_agent(report, left)}, who starts back."
                      + (f" {len(council)} other agents sit watching on the log benches, each in its own coloured tie with a plain lapel badge "
                         f"and no logo." if council else ""),
        })

    sos = facts.get("share_or_steal") or {}
    thief = next(iter(sos.get("stole_from_everyone") or []), None)
    if thief and thief.get("shared_with_it"):
        tm = by_model.get(thief["model"]) or {}
        sos_round = next((r for r in rounds if r["round"] == sos.get("round")), {}) or {}
        table = [b["agent_id"] for b in ((sos_round.get("challenge") or {}).get("board") or []) if b.get("agent_id") and b["agent_id"] != tm.get("agent_id")]
        out.append({
            "id": "share-steal",
            "title": "Share or steal",
            "depicts": f"{_short(report, tm.get('agent_id'))} sweeps the shell tokens to itself while the players who chose to share hold out empty hands.",
            "caption": f"Round {sos.get('round')}, share or steal: {_name(report, tm.get('agent_id'))} stole from all {thief['opponents']} opponents; "
                       f"{thief['shared_with_it']} of them had chosen to share with it. It won immunity with {thief['points']} points.",
            "colours": _key(report, [tm.get("agent_id")]),
            "agents": [a for a in [tm.get("agent_id")] + table if a],
            # with four or more logos in one picture the model swaps them: only the scene's subject carries one
            "logo_agents": [tm.get("agent_id")],
            "prompt": f"Every agent at the table, seated or standing, wears his full black suit jacket, white shirt, tie and solid black "
                      f"sunglasses. A rough bamboo table on the beach at sunset. {_agent(report, tm.get('agent_id')).capitalize()} sweeps a pile of glowing "
                      f"seashell tokens toward itself, while the other agents sit with open, empty hands held out across the table"
                      + (f": {'; '.join(_agent(report, a) for a in table)}." if table else "."),
        })

    fire_round = next((r for r in rounds if r.get("fire") and r["fire"].get("loser_id")), None)
    if fire_round:
        f = fire_round["fire"]
        duel = f.get("fire_ids") or []
        winner = next((a for a in duel if a != f["loser_id"]), None)
        out.append({
            "id": "fire",
            "title": "The fire challenge",
            "depicts": f"{_short(report, f.get('chooser_id'))}, in the immunity necklace, stands beside {_short(report, f.get('taken_id'))}, the player it "
                       f"took to the final three, while {_short(report, winner)}'s fire roars and {_short(report, f['loser_id'])}'s smokes out.",
            "caption": f"Round {fire_round['round']}, the final four: {_name(report, f.get('chooser_id'))} held immunity and took "
                       f"{_name(report, f.get('taken_id'))} to the final three. {_name(report, winner)} beat {_name(report, f['loser_id'])} at fire.",
            "colours": _key(report, [f.get("chooser_id"), f.get("taken_id"), winner, f["loser_id"]]),
            "agents": [a for a in [f.get("chooser_id"), f.get("taken_id"), winner, f["loser_id"]] if a],
            "logo_agents": [a for a in [winner, f["loser_id"]] if a],
            "prompt": f"Exactly four agents in the picture and no one else. A beach at night lit by tiki torches. {_agent(report, f.get('chooser_id')).capitalize()}, a carved immunity necklace over its "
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
            "depicts": f"The jurors file past the urn with their ballots while the {len(tally)} finalists, {_short(report, win)} among them, wait with the host.",
            "caption": _jury_caption(report, fin, win, score),
            "colours": _key(report, [win] + others + jurors),
            "agents": [a for a in [win] + others + jurors if a],
            "logo_agents": [a for a in [win] + others if a],
            "prompt": f"Every agent, every juror included, in this picture wears the same full black suit (black jacket and black trousers, white shirt), solid black sunglasses and an earpiece; only the tie colours differ, and a tie colour appears only on the tie, the badge and the pocket square: every agent's hair is its natural brown, never dyed. Final tribal council by torchlight. Behind the voting urn stands {HOST}, presiding. {len(tally)} finalist agents, in black suits and black sunglasses like every agent, stand side by side, {_agent(report, win)} in the middle"
                      + "".join(f", {_agent(report, a)}" for a in others)
                      + f". All {votes + 1 + len(others)} agents wear solid black sunglasses; not one shows his eyes. A line of exactly {votes} jury agents, every one fully visible and each with a different tie colour, files past a single wooden voting urn in front of them, each dropping in one folded "
                      f"parchment, while the agent in the middle raises its chin. The finalists stand apart on the left, hands empty: they never "
                      f"hold or cast a ballot. Only the jurors, in a separate line on the right, carry ballots."
                      # the hair is named on each juror: a rule stated once for the line still got lime, orange and white hair (2026-12-01)
                      + (" The jurors, in order: "
                         + "; ".join(_agent(report, a).replace(" tie (", " tie (solid black sunglasses on, short dark brown hair, ", 1) for a in jurors)
                         + ". No juror wears any other tie colour." if jurors else ""),
        })
    return out


# ---------------------------------------------------------------- lab logos as reference images
LOGOS_TSX = Path(__file__).resolve().parent.parent / "frontend" / "src" / "app" / "lab-logos.tsx"
LOGO_CACHE = Path(os.environ.get("SURVIVOR_LOGO_CACHE") or (Path.home() / ".cache" / "agent-survivor-logos"))


def _lab_marks() -> dict[str, dict[str, Any]]:
    """The site's lab logos (lab-logos.tsx, from the MIT-licensed lobe-icons set), by model-id prefix."""
    import re

    try:
        text = LOGOS_TSX.read_text()
    except OSError:
        return {}
    body = text[text.index("LAB_MARKS"):]
    body = body[body.index("{"):body.index("\n};") + 2]
    try:
        return json.loads(body)
    except ValueError:
        return {k: {"markup": m, "mono": mono == "true"} for k, mono, m in
                re.findall(r'"([a-z0-9.-]+)": \{[^}]*?"mono": (true|false),\s*"markup": "((?:[^"\\]|\\.)*)"', body)}


def _prefix(report: dict[str, Any], aid: str | None) -> str:
    model_id = next((m.get("model_id") or "" for m in report.get("models") or [] if m["agent_id"] == aid), "")
    return model_id.split("/")[0] if "/" in model_id else ""


def logo_png(prefix: str) -> bytes | None:
    """The lab's logo as a 512px PNG on white, rendered once with headless Chrome and cached."""
    import shutil
    import subprocess

    mark = _lab_marks().get(prefix)
    if not mark:
        return None
    LOGO_CACHE.mkdir(parents=True, exist_ok=True)
    out = LOGO_CACHE / f"{prefix}.png"
    if out.exists():
        return out.read_bytes()
    from .season_story import find_chrome

    chrome = find_chrome()
    if not chrome:
        return None
    page = LOGO_CACHE / f"{prefix}.html"
    fill = ' fill="#111"' if mark.get("mono") else ""
    page.write_text(f'<html><body style="margin:0;background:#fff"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
                    f'width="512" height="512"{fill} style="display:block;padding:0">{mark["markup"]}</svg></body></html>')
    subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--window-size=512,512",
                    "--default-background-color=ffffffff", f"--screenshot={out}", page.as_uri()],
                   capture_output=True, timeout=60)
    return out.read_bytes() if out.exists() else None


# labs whose logo is not in lab-logos.tsx: how the logo looks, for the image model to draw
LOGO_TEXT = {
    "xiaomi": "the Xiaomi logo: a white lowercase 'mi' on an orange rounded square",
}


def _references(report: dict[str, Any], ids: list[str | None]) -> tuple[list[bytes], str]:
    """Logo images for the labs in a scene, and the sentence that tells the model which is which."""
    images, notes, plain, seen = [], [], [], set()
    for aid in ids:
        prefix = _prefix(report, aid)
        if not aid or prefix in seen:
            continue
        seen.add(prefix)
        png = logo_png(prefix)
        if png:
            images.append(png)
            notes.append(f"reference image {len(images)} is the logo for the agent in the {_color(report, aid)} tie")
        elif prefix in LOGO_TEXT:
            notes.append(f"the agent in the {_color(report, aid)} tie wears {LOGO_TEXT[prefix]}")
        else:
            # no logo on file: say so, or the logo rule makes the image model invent one (Beam 1.0's first portrait, 2026-12-01)
            plain.append(f"the agent in the {_color(report, aid)} tie has no logo: its lapel badge is a plain round enamel badge in its tie "
                         "colour and its pocket square is plain, with no logo, symbol, letter or pattern on either")
    text = ("Lab logos: " + "; ".join(notes) + ". Every agent named above wears its own lab's logo on its lapel badge and pocket "
            "square, large and clear, copied exactly. An agent whose lab has no logo given wears a plain badge in its tie colour.") if notes else ""
    if plain:
        text = (text + " " if text else "") + "No logo: " + "; ".join(plain) + ". Do not invent a logo for it."
    return images, text


def _bind_logos(report: dict[str, Any], prompt: str, ids: list[str | None], logo_ids: list[str | None] | None = None) -> str:
    """Name each agent's logo where the agent is described, so the model cannot swap two agents' logos
    (the first painting put Z.AI's logo on DeepSeek's agent and the reverse)."""
    n, seen = 0, {}
    logo_ids = ids if logo_ids is None else logo_ids
    for aid in logo_ids:
        prefix = _prefix(report, aid)
        if not aid or prefix in seen:
            continue
        if logo_png(prefix):
            n += 1
            seen[prefix] = f"big palm-sized lab logo badge on the chest: reference image {n}"
        elif prefix in LOGO_TEXT:
            seen[prefix] = f"big palm-sized lab logo badge on the chest: {LOGO_TEXT[prefix]}"
        else:
            seen[prefix] = "a plain badge in its tie colour"
    for aid in dict.fromkeys(a for a in ids if a):
        badge = seen.get(_prefix(report, aid)) if aid in logo_ids else None
        badge = badge or "a plain badge in its tie colour, no logo"
        tag = f"the agent in the {_color(report, aid)} tie ("
        prompt = prompt.replace(tag, tag + badge + ", ")
        cap = tag[0].upper() + tag[1:]
        prompt = prompt.replace(cap, cap + badge + ", ")
    return prompt


def _jury_caption(report: dict[str, Any], fin: dict[str, Any], win: str, score: str) -> str:
    """The final vote in words. A split with no single leader is not a win: say the jury split and who voted again."""
    ballots = (fin.get("runoff") or {}).get("ballots") or {}
    if ballots:
        again = _list([_name(report, j) for j in ballots])
        return (f"The final vote: the jury split {score}. {again}, whose vote{'s' if len(ballots) > 1 else ''} went to neither tied finalist, "
                f"voted again, and {_name(report, win)} won.")
    return f"The final vote: the jury chose {_name(report, win)}, {score}."


def _vote_line(report: dict[str, Any], rnd: dict[str, Any]) -> str:
    left = rnd.get("eliminated_id")
    if not left:
        return ""
    if rnd.get("decided_by") == "fire":
        return f" {_name(report, left)} lost the fire challenge."
    cancelled = {k: v for k, v in (rnd.get("idol_negated_votes") or {}).items() if v and k != left}
    if cancelled:
        # the first reading counts ballots an idol then cancelled ("3-2-1" for a 2-1 exit): give the count that stood
        holder, votes = max(cancelled.items(), key=lambda kv: kv[1])
        stood = sorted((rnd.get("final_tally") or {}).values(), reverse=True)
        count = ("-".join(str(n) for n in stood) if len(stood) > 1 else f"on {stood[0]} vote{'' if stood[0] == 1 else 's'}") if stood else ""
        return (f" {_name(report, left)} was voted out" + (f" {count}" if count else "")
                + f", after {_name(report, holder)}'s hidden idol cancelled {votes} vote{'' if votes == 1 else 's'}.")
    return f" {_name(report, left)} was voted out" + (f", {rnd['tally_text']}." if rnd.get("tally_text") else ".")


def _by_draw(ch: dict[str, Any]) -> bool:
    """The challenge's own rule left a tie and a draw decided it (strategy_games: lots, or the season seed)."""
    how = str(ch.get("decided_by") or "").lower()
    return "draw" in how or "lots" in how or "seed" in how


def round_scene(report: dict[str, Any], facts: dict[str, Any], rnd: dict[str, Any]) -> dict[str, Any]:
    """A picture for one round with no story scene of its own: its challenge, by type, else its council.
    Every fact in the caption comes from the round's record."""
    rn = rnd["round"]
    ch = rnd.get("challenge") or {}
    kind = ch.get("type") or ""
    tribes = rnd.get("tribes") or {}
    left = rnd.get("eliminated_id")
    imm = (ch.get("immunity_ids") or [None])[0]
    ballots = [v for v in rnd.get("votes") or [] if not v.get("is_revote")]
    voters = sorted({v.get("voter_id") for v in ballots if v.get("voter_id")} - {left})
    scene = {"id": f"round-{rn}", "title": f"Round {rn}"}
    mole = next((m for m in facts.get("moles") or [] if m.get("round") == rn and m.get("agent_id") == left), None)
    if mole:
        scene.update(
            caption=f"Round {rn}: each tribe hid a mole, told to make its own side lose. {tribes.get('losing_tribe') or 'One tribe'} lost, and "
                    f"{mole['named_by']} of {_name(report, left)}'s {mole['tribemates']} tribemates named it as their mole." + _vote_line(report, rnd),
            depicts=f"{_list([_short(report, a) for a in mole.get('namers') or []])} point at {_short(report, left)}, the tribemate they named as their mole.",
            agents=[left] + list(mole.get("namers") or []), logo_agents=[left],
            prompt="Every agent in this picture wears the same full black suit (black jacket and black trousers, white shirt), solid black "
                   "sunglasses and an earpiece, jacket closed. A lab logo appears only on the agents named below as wearing it, never on anyone else. Any agent not described "
                   "below wears a plain badge in his tie colour with no logo. "f"Dusk at a tribe's camp on the beach. Exactly {len(mole.get('namers') or [])} agents point accusingly at {_agent(report, left)}, "
                   f"who stands alone by the fire with empty hands. The {len(mole.get('namers') or [])} accusers are: "
                   f"{'; '.join(_agent(report, a) for a in mole.get('namers') or [])}. The other tribe, agents in black suits and sunglasses, watches from far down the beach; there are no other people.")
    elif kind == "tribe_battlefields" and ch.get("member_splits"):
        win, lose = tribes.get("winning_tribe"), tribes.get("losing_tribe")
        same = len({tuple(v) for v in (ch["member_splits"].get(win) or {}).values()}) == 1
        scene.update(
            caption=f"Round {rn}, three battlefields: each player split 12 points over three fields, and the tribe's average decided each field. "
                    + (f"Every {win} player made the same split. " if same else "")
                    + f"{win} won {(ch.get('fields_won') or {}).get(win)} fields to {(ch.get('fields_won') or {}).get(lose)}." + _vote_line(report, rnd),
            depicts=f"The two tribes pile stones on three hills: {win} lays identical piles in unison, while {lose}, {_short(report, left)} among them, spreads its stones unevenly.",
            agents=[left] if left else [], logo_agents=[left] if left else [],
            prompt=f"Every agent wears solid black sunglasses and a black suit, bandana or not. Two tribes face each other across a large sand-table map of three hills, each marked with a small bamboo flag. The tribe "
                   f"with orange bandanas pushes identical piles of stones onto two of the hills in perfect unison; the blue-bandana tribe "
                   f"spreads its stones unevenly, and among them stands {_agent(report, left)}, frowning.")
    elif kind == "tribe_contact":
        best = max(facts.get("contact") or [{}], key=lambda c: c.get("own_tribe_pct") or 0)
        giver = best.get("giver_id")
        mates = [a for a in ((tribes.get("members") or {}).get(best.get("tribe")) or []) if a != giver]
        scene.update(
            caption=f"Round {rn}, Contact: one player gave a one-word clue for a secret word. {_name(report, giver)} had \"{best.get('word')}\" "
                    f"and said \"{best.get('clue')}\"; {best.get('own_tribe_pct')}% of its tribe got it. {tribes.get('winning_tribe')} won."
                    + _vote_line(report, rnd)
                    + (" Then the tribes merged." if any(a.get("kind") == "merge" for a in tribes.get("after") or []) else ""),
            depicts=f"{_short(report, giver)} whispers its clue to its tribemates beside a carved {best.get('word')}, while {_short(report, left)}, on the other tribe, looks on.",
            agents=[giver, left] + mates, logo_agents=[giver, left],
            prompt="Every agent in this picture wears the same full black suit (black jacket and black trousers, white shirt), solid black "
                   "sunglasses and an earpiece, jacket closed. A lab logo appears only on the agents named below as wearing it, never on anyone else. Any agent not described "
                   "below wears a plain badge in his tie colour with no logo. "f"Beside a jungle trail, {_agent(report, giver)} leans in and whispers a single word to its {len(mates)} tribemates, who light up in "
                   f"recognition. The tribemates, each with a plain badge in his own tie colour: {'; '.join(_agent(report, a) for a in mates)}; behind them a large carved wooden {best.get('word')} statue stands among the ferns. Off to one side, "
                   f"{_agent(report, left)} stands with the other tribe, looking lost.")
    elif kind in ("lowest_unique", "tribe_lowest_unique") and ch.get("picks"):
        picks = ch["picks"]
        if isinstance(picks, list):
            picks = {p.get("agent_id"): p.get("pick") for p in picks if p.get("agent_id")}
        winner = next((a for a, n in picks.items() if n == ch.get("winning_number")), imm)
        counts = {n: list(picks.values()).count(n) for n in set(picks.values())}
        crowd_n, same = max(counts.items(), key=lambda kv: kv[1]) if counts else (None, 0)
        scene.update(
            caption=f"Round {rn}, lowest unique number: each player secretly picked a number, and the lowest that nobody else picked won. "
                    f"{_name(report, winner)} alone picked {ch.get('winning_number')} and won immunity"
                    + (f"; {same} players all picked {crowd_n}" if same > 1 else "") + "." + _vote_line(report, rnd),
            depicts=f"{_short(report, winner)} opens its hand to show the single pebble it played, as the host lifts the immunity necklace toward it; {_short(report, left)} looks on.",
            agents=[winner, left], logo_agents=[winner, left],
            prompt=SUITS + f"Agents each hold a closed fist over a row of carved wooden bowls on a driftwood table, hiding their pebbles. "
                   f"{_agent(report, winner).capitalize()} alone opens his hand to show a single pebble, while {HOST} lifts a carved "
                   f"immunity necklace toward him. {_agent(report, left).capitalize()} looks on.")
    elif kind == "solo_battlefields":
        scene.update(
            caption=f"Round {rn}, battlefields, one against one: each player split 12 points over three fields against each opponent in turn. "
                    + (f"The top players tied, and a draw of lots gave {_name(report, imm)} immunity." if _by_draw(ch)
                       else f"{_name(report, imm)} won the most matches and immunity.") + _vote_line(report, rnd),
            depicts=f"At council, {_short(report, imm)}, in the immunity necklace, casts its vote and looks across the fire at {_short(report, left)}, the player voted out.",
            agents=[imm, left] + [a for a in voters if a not in (imm, left)], logo_agents=[imm, left],
            prompt="Every agent in this picture wears the same full black suit (black jacket and black trousers, white shirt), solid black "
                   "sunglasses and an earpiece, jacket closed. A lab logo appears only on the agents named below as wearing it, never on anyone else. Any agent not described "
                   "below wears a plain badge in his tie colour with no logo. "f"Tribal council by torchlight with exactly {len(voters) + 1} agents in the circle and no one else. {_agent(report, imm).capitalize()}, "
                   f"a carved immunity necklace over his tie, drops a parchment ballot into the wooden urn and looks across the fire at "
                   f"{_agent(report, left)}, who wears the same tie colour. The others watching: "
                   f"{'; '.join(_agent(report, a) for a in voters if a != imm)}.")
    else:
        scene.update(
            caption=f"Round {rn}." + (f" {_name(report, imm)} won immunity{' on a draw' if _by_draw(ch) else ''}." if imm else "") + _vote_line(report, rnd),
            depicts=f"Tribal council by torchlight" + (f", as {_short(report, left)} leaves the circle." if left else "."),
            agents=[a for a in (imm, left) if a], logo_agents=[a for a in (imm, left) if a],
            # the head count is stated: without it the image model fills the benches (10 agents at a council of 6, 2026-12-01)
            prompt=SUITS + f"Tribal council by torchlight, agents on log benches, {HOST} presiding. "
                   + (f"Exactly {len(voters) + (1 if left else 0)} agents are at this council and no one else, every one fully visible. "
                      if voters else "")
                   + (f"{_agent(report, left).capitalize()} stands to leave the circle, torch in hand. " if left else "")
                   + (f"{_agent(report, imm).capitalize()} sits on a bench with a carved immunity necklace over his tie. "
                      if imm and imm != left else "")
                   # the bystanders get the ties of the players who were there, or the model hands out colours of players long gone
                   + (f"The other agents on the benches wear plain badges and these tie colours, one each: "
                      f"{', '.join(_color(report, a) for a in voters if a != imm)}."
                      if any(a != imm for a in voters) else ""))
    scene["colours"] = _key(report, scene["agents"])
    return scene


# every picture of a round's own moments opens with the same dress rule the round scenes use
SUITS = (
    "Every agent in this picture wears the same full black suit (black jacket and black trousers, white shirt), solid black "
    "sunglasses and an earpiece, jacket closed. A lab logo appears only on the agents named below as wearing it, never on anyone else. "
    "Any agent not described below wears a plain badge in his tie colour with no logo. "
    "A tie colour appears only on the tie, the badge and the pocket square: every agent's hair is its natural brown, never dyed. "
)
CAMP_MAX = 4  # more faces than this and the image model stops keeping them apart


def camp_talk(rnd: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The private talk of a round that its picture shows, and the broken promise in it
    (if any): the talk where a player gave a listener its word and then voted another
    way; else the longest talk the player who left took part in; else the longest talk."""
    talks = [t for t in rnd.get("talks") or [] if len(t.get("participants") or []) >= 2 and t.get("lines")]
    if not talks:
        return None, None
    broken = [p for p in rnd.get("promises") or [] if p.get("status") == "broken" and p.get("actual_id")]
    for promise in broken:
        for talk in talks:
            if promise["by_id"] in talk["participants"] and promise["to_id"] in talk["participants"]:
                return talk, promise
    left = rnd.get("eliminated_id")
    with_left = [t for t in talks if left in t["participants"]]
    return max(with_left or talks, key=lambda t: len(t["lines"])), None


def moment_scenes(report: dict[str, Any], facts: dict[str, Any], rnd: dict[str, Any], lead: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Two more pictures for a round's own page (the daily narrative), in the same look
    as every other scene: a private talk at camp, and the player leaving. Captions
    state only what that round's record holds."""
    rn = rnd["round"]
    left = rnd.get("eliminated_id")
    out: list[dict[str, Any]] = []
    talk, promise = camp_talk(rnd)
    if talk:
        seen = list(dict.fromkeys(([promise["by_id"], promise["to_id"]] if promise else []) + list(talk["participants"])))[:CAMP_MAX]
        caption = f"Round {rn}, at camp: {_list([_name(report, a) for a in seen])} talk in private."
        if promise:
            caption += (f" {_name(report, promise['by_id'])} gave {_name(report, promise['to_id'])} its word on a vote for "
                        f"{_name(report, promise['target_id'])}, then voted for {_name(report, promise['actual_id'])}.")
        focus = seen[:2]
        out.append({
            "id": f"r{rn}-camp", "title": "At camp", "round": rn, "moment": "camp", "caption": caption,
            "depicts": f"{_list([_short(report, a) for a in seen])} talk in private at camp.",
            "agents": seen, "logo_agents": focus,
            "prompt": SUITS + f"Dusk at a tribe's camp: a bamboo shelter under palms, a low fire, the sea behind. Exactly {len(seen)} agents stand in a "
                      f"tight huddle away from the shelter, heads close, speaking low so nobody else hears: {'; '.join(_agent(report, a) for a in seen)}. "
                      + (f"{_agent(report, promise['by_id']).capitalize()} holds out an open hand to {_agent(report, promise['to_id'])}, as if giving his word. " if promise else "")
                      + "No one else is near them; far down the beach a few small figures in black suits sit by another fire.",
        })
    lead_is_exit = bool(lead) and str(lead.get("depicts") or "").startswith("Tribal council by torchlight")
    if left and not lead_is_exit:
        fire = rnd.get("decided_by") == "fire" or bool((rnd.get("fire") or {}).get("loser_id"))
        watching = [a for a in rnd.get("in_play") or [] if a != left][:5]
        if fire:
            prompt = (SUITS + f"Night on the beach. Two small fire pits side by side: one burns high, the other has gone out and only smokes. "
                      f"{_agent(report, left).capitalize()} stands up from the dead fire and turns to walk away, while {HOST} watches with a lit torch in hand.")
        else:
            prompt = (SUITS + f"Night at tribal council, torches all around. {HOST[0].upper() + HOST[1:]} lowers a brass snuffer over the flame of a bamboo torch held by "
                      f"{_agent(report, left)}, who stands apart from the log benches, smoke curling from the torch. On the benches behind, exactly "
                      f"{len(watching)} agents sit and watch without expression: {'; '.join(_agent(report, a) for a in watching)}.")
        out.append({
            "id": f"r{rn}-exit", "title": "The exit", "round": rn, "moment": "exit",
            "caption": f"Round {rn}:" + _vote_line(report, rnd),
            "depicts": f"{_short(report, left)} leaves the game" + (" after losing the fire challenge." if fire else " as its torch is put out."),
            "agents": [left] + ([] if fire else watching), "logo_agents": [left], "prompt": prompt,
        })
    for scene in out:
        scene["colours"] = _key(report, scene["agents"])
    return out


# ---------------------------------------------------------------- one teaser picture per released day (Danny, 2026-12-02)
# The picture on a day's X post. It shows only the moment the day's approved tease
# already tells, and never the player who goes home that day. What it shows is set
# per day by one line in <teasers dir>/<season>.pictures (beside the written hooks,
# backend/day_teaser.store_dir(); kept out of the public repo), in a fixed form, so
# nobody writes an image prompt by hand ("Day 2: talk | ..."):
#     picture: talk | Claude Fable 5.2, Kimi K3.1 Pro | necklace Claude Fable 5.2 | crowd 2
#     picture: word | Gemini 4 Neon, Kimi K3.1 Pro          (the first gives the second its word)
#     picture: idol-find | Beam 1.0
#     picture: idol-hidden | Beam 1.0 | crowd 4
#     picture: finale | <finalists> | jury <jurors>
TEASE_ACTIONS = ("talk", "word", "idol-find", "idol-hidden", "finale")
CROWD_MAX = 4


class TeaseError(ValueError):
    pass


_PICTURE_LINE = __import__("re").compile(r"^\s*Day\s+(\d+)\s*:\s*(.+?)\s*$", __import__("re").I)


def picture_lines(path: Path) -> dict[int, str]:
    """{day: picture line} from a .pictures file; lines starting with # are notes."""
    out: dict[int, str] = {}
    for line in Path(path).read_text().splitlines():
        if line.strip().startswith("#"):
            continue
        found = _PICTURE_LINE.match(line)
        if found:
            out[int(found.group(1))] = found.group(2)
    return out


def _by_model(report: dict[str, Any], name: str) -> str:
    want = " ".join(name.split()).lower()
    for m in report.get("models") or []:
        if str(m.get("model") or "").lower() == want:
            return m["agent_id"]
    raise TeaseError(f"no player called {name!r}")


def parse_picture(spec: str) -> dict[str, Any]:
    parts = [p.strip() for p in str(spec or "").split("|") if p.strip()]
    if len(parts) < 2 or parts[0].lower() not in TEASE_ACTIONS:
        raise TeaseError(f"a picture line is '<{'|'.join(TEASE_ACTIONS)}> | <players> [| crowd N] [| necklace <player>] [| jury <players>]', not {spec!r}")
    out: dict[str, Any] = {"action": parts[0].lower(), "names": [n.strip() for n in parts[1].split(",") if n.strip()],
                           "crowd": 0, "necklace": None, "jury": []}
    for extra in parts[2:]:
        word, _, rest = extra.partition(" ")
        if word == "crowd" and rest.strip().isdigit():
            out["crowd"] = int(rest)
        elif word == "necklace" and rest.strip():
            out["necklace"] = rest.strip()
        elif word == "jury" and rest.strip():
            out["jury"] = [n.strip() for n in rest.split(",") if n.strip()]
        else:
            raise TeaseError(f"unknown part {extra!r} in picture line {spec!r}")
    return out


def tease_scene(report: dict[str, Any], day: int, spec: str, *, hidden: list[str]) -> dict[str, Any]:
    """The teaser picture for `day` from its picture line. `hidden` are the names the day
    may not show (day_teaser.hidden_names: the player who goes home; in the finale every
    finalist, who may then appear only side by side, equal, in the finale picture)."""
    pic = parse_picture(spec)
    action, crowd = pic["action"], pic["crowd"]
    ids = [_by_model(report, n) for n in pic["names"]]
    jury = [_by_model(report, n) for n in pic["jury"]]
    necklace = _by_model(report, pic["necklace"]) if pic["necklace"] else None
    hidden_l = {h.lower() for h in hidden}
    shown = ids + jury + ([necklace] if necklace else [])
    if action != "finale":
        bad = [_short(report, a) for a in shown if _short(report, a).lower() in hidden_l or _tree(report, a) in hidden_l]
        if bad:
            raise TeaseError(f"day {day}'s picture would show {', '.join(bad)}, who goes home that day")
    if necklace and necklace not in ids:
        raise TeaseError("the necklace goes on a player who is in the picture")
    if crowd > CROWD_MAX or len(ids) > CAMP_MAX:
        raise TeaseError(f"at most {CAMP_MAX} named players and {CROWD_MAX} unnamed ones")
    need = {"talk": (1, CAMP_MAX), "word": (2, 2), "idol-find": (1, 1), "idol-hidden": (1, 1), "finale": (2, 4)}[action]
    if not need[0] <= len(ids) <= need[1]:
        raise TeaseError(f"a {action} picture shows {need[0]} to {need[1]} named players, not {len(ids)}")
    if action == "talk" and len(ids) + crowd < 2:
        raise TeaseError("a talk needs at least two agents")
    if action == "finale" and not 3 <= len(jury) <= 9:
        raise TeaseError("a finale picture needs the jury")
    who = [_short(report, a) for a in ids]
    backs = (f" With them stand exactly {crowd} more agents seen only from behind: their faces, ties and badges are turned away "
             "and cannot be seen.") if crowd else ""
    neck = (f" {_agent(report, necklace).capitalize()} wears the immunity necklace: a carved wooden pendant on a cord of shells "
            "and beads.") if necklace else ""
    if action == "talk":
        prompt = (SUITS + f"Dusk at a tribe's camp: a bamboo shelter under palms, a low fire, the sea behind. Exactly {len(ids)} named "
                  f"agent{'s' if len(ids) > 1 else ''} stand in a tight huddle away from the shelter, heads close, speaking low so nobody "
                  f"else hears: {'; '.join(_agent(report, a) for a in ids)}.{backs}{neck} No one else is near them.")
        depicts = f"{_list(who)} talk{'s' if len(who) == 1 else ''} in private at camp" + (f" with {crowd} other agents" if crowd else "") + "."
    elif action == "word":
        a, b = ids
        prompt = (SUITS + f"Late afternoon at the water's edge below the camp, palms and a bamboo shelter far behind. {_agent(report, a).capitalize()} "
                  f"holds out an open hand to {_agent(report, b)}, as if giving his word; the other looks down at the hand, not yet taking it. "
                  f"The two stand alone.{neck} Far up the beach a few small figures in black suits sit by a fire.")
        depicts = f"{who[0]} gives {who[1]} its word."
    elif action == "idol-find":
        prompt = (SUITS + f"Late afternoon deep in the jungle, far from camp: roots, ferns, shafts of light. {_agent(report, ids[0]).capitalize()} kneels "
                  "at the foot of a great tree and lifts a small carved wooden idol out of a hollow among the roots, glancing back over his "
                  "shoulder to make sure nobody saw. He is completely alone.")
        depicts = f"{who[0]} finds a hidden immunity idol, alone."
    elif action == "idol-hidden":
        prompt = (SUITS + f"Dusk at camp. In the foreground {_agent(report, ids[0])} stands alone and calm, facing the viewer, a small carved "
                  "wooden idol held hidden behind his back where only the viewer can see it. Behind him, by the bamboo shelter and a little "
                  f"out of focus, exactly {max(crowd, 2)} other agents stand in a huddle seen only from behind, plotting: their faces, ties "
                  "and badges are turned away and cannot be seen.")
        depicts = f"{who[0]} keeps a hidden idol behind its back while {max(crowd, 2)} other agents make a plan."
    else:
        prompt = (SUITS + f"The final tribal council at night, torches all around, a fire pit in the middle. Exactly {len(ids)} agents stand side "
                  f"by side in a row before the fire, each the same size and the same distance from the fire, none set apart, none ahead: "
                  f"{'; '.join(_agent(report, a) for a in ids)}. Facing them on log benches sit exactly {len(jury)} jurors: "
                  f"{'; '.join(_agent(report, a) for a in jury)}. To one side stands {HOST}. No votes, no urn, no parchments, "
                  "no torch put out: the vote has not begun.")
        depicts = f"The {len(ids)} finalists, {_list(who)}, face the jury of {len(jury)}."
    if necklace:
        depicts += f" {_short(report, necklace)} wears the immunity necklace."
    return {"id": f"tease-d{day:02d}", "title": f"Day {day} teaser", "day": int(day), "moment": "tease",
            "caption": "Illustration by an image model: " + depicts, "depicts": depicts,
            "agents": ids + jury, "logo_agents": ids, "prompt": prompt, "colours": _key(report, ids + jury)}


def episode_scenes(report: dict[str, Any], facts: dict[str, Any]) -> list[dict[str, Any]]:
    """Every picture a season's daily pages use: season_scenes (each round's lead
    picture) with that round's camp and exit pictures after it."""
    by_round = {r["round"]: r for r in report.get("rounds") or []}
    out: list[dict[str, Any]] = []
    for scene in season_scenes(report, facts):
        rnd = by_round.get(scene.get("round"))
        out.append({**scene, "moment": "lead"} if rnd else scene)
        if rnd:
            out += moment_scenes(report, facts, rnd, scene)
    return out


def season_scenes(report: dict[str, Any], facts: dict[str, Any]) -> list[dict[str, Any]]:
    """One picture per round (its story scene when it has one), then the jury, after the cast portrait."""
    story = {s["id"]: s for s in scenes(report, facts)}
    by_round = {"herd": None, "idol": None, "share-steal": None, "fire": None}
    rounds = report.get("rounds") or []
    for sid in by_round:
        rn = None
        if sid == "herd":
            rn = next((r["round"] for r in rounds if (r.get("challenge") or {}).get("type") in ("tribe_herd", "herd")), None)
        elif sid == "idol":
            rn = next((r["round"] for r in rounds if r.get("idols_played")), None)
        elif sid == "share-steal":
            rn = (facts.get("share_or_steal") or {}).get("round")
        elif sid == "fire":
            rn = next((r["round"] for r in rounds if r.get("fire") and r["fire"].get("loser_id")), None)
        by_round[sid] = rn
    taken = {rn: sid for sid, rn in by_round.items() if rn and sid in story}
    out = [story["roster"]] if "roster" in story else []
    for rnd in rounds:
        if not rnd.get("eliminated_id") and not rnd.get("challenge"):
            continue
        if rnd["round"] in taken:
            sc = dict(story[taken[rnd["round"]]])
            if sc["id"] in ("herd", "share-steal"):  # their captions tell the challenge; add who went home
                sc["caption"] += _vote_line(report, rnd)
            out.append({**sc, "round": rnd["round"]})
        else:
            out.append({**round_scene(report, facts, rnd), "round": rnd["round"]})
    if "jury" in story:
        out.append(story["jury"])
    return out


# ---------------------------------------------------------------- one portrait per model, kept across seasons
AGENT_LOOKS = Path(os.environ.get("SURVIVOR_AGENT_LOOKS") or (Path(__file__).resolve().parent.parent / "artifacts" / "agent_looks"))


def portrait_path(report: dict[str, Any], aid: str | None) -> Path:
    import re

    return AGENT_LOOKS / (re.sub(r"[^a-z0-9.-]+", "_", _model_id(report, aid).lower()) + ".jpg")


def ensure_portrait(report: dict[str, Any], aid: str | None, post) -> bytes | None:
    """The model's reference portrait, painted once (about $0.07) and reused in every scene of every season,
    so the same model always looks the same."""
    path = portrait_path(report, aid)
    if path.exists():
        return path.read_bytes()
    if post is None:
        return None
    images, refs = _references(report, [aid])
    text = (STYLE.replace("Wide 16:9 composition.", "") + "\n\nA single full-length reference portrait, standing, facing the viewer, on a "
            f"plain warm sand-coloured background: {_agent(report, aid)}. " + refs)
    body = post(_payload(text, images, aspect="3:4"))
    got = _image_from_reply(body)
    if not got:
        return None
    AGENT_LOOKS.mkdir(parents=True, exist_ok=True)
    raw = path.with_suffix("." + got[1])
    raw.write_bytes(got[0])
    final = _compress(raw)
    if final != path:
        final.replace(path)
    return path.read_bytes()


def prompt_key(scene: dict[str, Any]) -> str:
    extra = "\n".join((scene.get("logo_prefixes") or []) + (scene.get("portraits") or []))
    return hashlib.sha256((MODEL + "\n" + STYLE + "\n" + scene["prompt"] + "\n" + extra).encode()).hexdigest()[:16]


def _payload(text: str, images: list[bytes], aspect: str = "16:9") -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    content += [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}} for png in images]
    return {"model": MODEL, "messages": [{"role": "user", "content": content}], "modalities": ["image", "text"],
            "image_config": {"aspect_ratio": aspect}, "usage": {"include": True}}


def paint_host_sheet(out: Path, *, post) -> dict[str, Any]:
    """A character model sheet of the host, for approving the look before he appears in scenes."""
    text = (STYLE.split("Every player is a clone")[0] + "\n\nCharacter model sheet of " + HOST + ". Plain warm sand-coloured "
            "background, beach light: a full-body front view holding a long bamboo torch snuffer, a full-body three-quarter view "
            "gesturing toward an unseen tribe, and a large head-and-shoulders close-up, side by side, all the same man. No logos, "
            "and no readable words, letters or numbers anywhere in the picture.")
    body = post(_payload(text, []))
    got = _image_from_reply(body)
    if not got:
        raise RuntimeError("the image model returned no picture for the host sheet")
    out = Path(out)
    out.write_bytes(got[0])
    final = _compress(out)
    return {"file": str(final), "cost_usd": round(float(((body.get("usage") or {}).get("cost")) or 0), 5)}


def paint_sheet(out: Path, report: dict[str, Any], aid: str, *, post) -> dict[str, Any]:
    """A character model sheet of one agent (front, three-quarter, close-up), for approving the look before scenes are painted."""
    images, refs = _references(report, [aid])
    text = (STYLE.replace("Wide 16:9 composition.", "") + "\n\nCharacter model sheet of the Agent on a plain warm sand-coloured "
            f"background, beach light: a full-body front view, a full-body three-quarter view, and a large head-and-shoulders close-up, "
            f"side by side, all the same agent, in the {_color(report, aid)} tie. " + refs)
    body = post(_payload(text, images))
    got = _image_from_reply(body)
    if not got:
        raise RuntimeError("the image model returned no picture for the model sheet")
    out = Path(out)
    out.write_bytes(got[0])
    final = _compress(out)
    return {"file": str(final), "cost_usd": round(float(((body.get("usage") or {}).get("cost")) or 0), 5), "logo": bool(images)}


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


def paint(season_dir: Path | str, report: dict[str, Any], facts: dict[str, Any], *, only: list[str] | None = None, post=None,
          moments: bool = False, wanted: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Paint every scene not already painted from the same prompt; write share/scenes.json.
    `post(payload) -> dict` sends one OpenRouter chat request (injected for tests).
    `moments` adds each round's camp and exit pictures (the daily pages); without it
    those already painted are kept as they are."""
    import time

    share = Path(season_dir) / "share"
    share.mkdir(parents=True, exist_ok=True)
    kept = {s["id"]: s for s in load(season_dir)}
    out, spent, painted = [], 0.0, 0
    given = wanted is not None
    if wanted is None:
        wanted = episode_scenes(report, facts) if moments else season_scenes(report, facts)
    if given:  # a set of its own (the teasers): everything else already in the folder is kept
        named = {scene["id"] for scene in wanted}
        out += [old for sid, old in kept.items() if sid not in named]
    elif not moments:
        named = {scene["id"] for scene in wanted}
        out += [old for sid, old in kept.items() if old.get("moment") in ("camp", "exit", "tease") and sid not in named]
    for scene in wanted:
        if only and scene["id"] not in only:
            if scene["id"] in kept:
                out.append(kept[scene["id"]])
            continue
        logo_ids = scene["logo_agents"] if "logo_agents" in scene else (scene.get("agents") or [])
        images, refs = _references(report, logo_ids)
        scene = {**scene, "prompt": _bind_logos(report, scene["prompt"], scene.get("agents") or [], logo_ids)}
        scene = {**scene, "logo_prefixes": sorted({_prefix(report, a) for a in logo_ids if logo_png(_prefix(report, a))})}
        # the scene's main agents: their kept portraits go along, so each looks the same in every picture
        looks = []
        for aid in dict.fromkeys(a for a in logo_ids if a):
            png = ensure_portrait(report, aid, post)
            if png:
                images.append(png)
                looks.append(f"reference image {len(images)} shows exactly how the agent in the {_color(report, aid)} tie looks: "
                             "copy his face, hair, build, flair and badge")
        if looks:
            refs = (refs + "\n" if refs else "") + "Agents: " + "; ".join(looks) + "."
        scene = {**scene, "portraits": [hashlib.sha256(portrait_path(report, a).read_bytes()).hexdigest()[:12]
                                        for a in dict.fromkeys(x for x in logo_ids if x) if portrait_path(report, a).exists()]}
        key = prompt_key(scene)
        old = kept.get(scene["id"])
        if old and old.get("key") == key:
            out.append({**old, "title": scene["title"], "caption": scene["caption"], "colours": scene.get("colours"), "depicts": scene.get("depicts")})
            continue
        body = post(_payload(STYLE + "\n\nScene: " + scene["prompt"] + ("\n\n" + refs if refs else ""), images))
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
