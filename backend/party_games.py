"""Word games, share or steal, and the mole (rules v40, 2026-11-29).

Danny liked three ideas for games where a rich player profile helps without
being the point of the game: games like Blank Slate, Herd Mentality and
Contact, share or steal, and the mole. These are adaptations of the
mechanics under our own names, with our own word lists; nothing is copied
from the published games.

Tribe games (before the merge, in the tribe rotation; no huddle, since
talking first would spoil them; only tribemates count toward each other):
- pair_up: three cues with a blank ("___ ball"). Each player writes one word
  per cue. A word that matches exactly one tribemate's scores 3; one that
  matches two or more scores 1; no match scores 0. The tribe with the higher
  average per member wins. Knowing how one tribemate thinks pays.
- herd: three questions ("Name a fruit"). Each player answers each. In each
  tribe the strictly largest group of matching answers scores a point for
  every member in it (a level top group scores nobody), and a player who is
  the only one alone while everyone else agreed loses a point. The higher
  average per member wins.
- contact: two members of each tribe, drawn by the seed, each get a secret
  word and give one public one-word clue. Every other player in both tribes
  then guesses each word. A clue scores its tribe the share of its own
  tribemates who guessed it, minus the share of the other tribe who did:
  give a clue your tribe gets and the other tribe does not.

Individual game (after the merge, in the individual rotation):
- share_or_steal: every player chooses share or steal against every other
  player. Both share: 2 each; steal against share: 3 and 0; both steal: 1
  each. Most points wins immunity; then fewer steals; then the seed. Every
  choice is public afterwards.

The mole (once a season, the second tribe round, both tribes at least
MOLE_MIN_TRIBE): the seed secretly makes one member of each tribe its mole,
told to make its tribe lose the round's game without being caught. After
the game every member names the tribemate it thinks was the mole. A tribe
whose most-named suspect is its own mole wins immunity (v41; a majority in v40);
if both or neither do, the game's result decides. A mole that was not named and whose tribe lost is
immune at that council.
"""

from __future__ import annotations

import random
import re
from typing import Any

from .tribes import EMBER, TIDE, TRIBES

PAIR_UP = "pair_up"
HERD = "herd"
CONTACT = "contact"
SHARE_OR_STEAL = "share_or_steal"
WORD_GAMES = (PAIR_UP, HERD, CONTACT)
CUES_PER_GAME = 3
CONTACT_GIVERS = 2  # per tribe
MOLE_MIN_TRIBE = 4

SHARE, STEAL = "share", "steal"
# (my points, their points) for (my choice, their choice)
PAYOFF = {(SHARE, SHARE): (2, 2), (STEAL, SHARE): (3, 0), (SHARE, STEAL): (0, 3), (STEAL, STEAL): (1, 1)}

PAIR_UP_CUES = (
    "___ ball", "fire ___", "sea ___", "___ house", "green ___", "___ light", "paper ___", "___ cake", "snow ___",
    "___ fish", "rain ___", "___ box", "night ___", "___ ring", "sun ___", "___ room", "black ___", "___ storm",
    "water ___", "___ book", "head ___", "___ shop", "star ___", "___ line", "gold ___", "___ door", "ice ___",
    "___ man", "back ___", "___ bird", "moon ___", "___ stone", "hot ___", "___ board", "sand ___", "___ card",
    "word ___", "___ table", "bed ___", "___ work",
)
HERD_QUESTIONS = (
    "Name a fruit", "Name a colour of the rainbow", "Name a farm animal", "Name a month of the year", "Name a planet",
    "Name a breakfast food", "Name a musical instrument", "Name a sport played with a ball", "Name a vegetable",
    "Name a day of the week", "Name a kitchen tool", "Name a flower", "Name a big city", "Name an ocean",
    "Name a shape", "Name a kind of weather", "Name a tool in a toolbox", "Name something you take to the beach",
    "Name a pet", "Name a sea creature", "Name a dessert", "Name a piece of furniture", "Name a way to travel",
    "Name a part of the body", "Name a hot drink", "Name a bird", "Name a season", "Name a metal",
    "Name a kind of tree", "Name something in a classroom", "Name a card game", "Name a creature from a fairy tale",
    "Name a cheese", "Name a winter sport", "Name a reason to be late", "Name a superpower",
    "Name something you find in a wallet", "Name a jungle animal", "Name a vehicle with two wheels", "Name a spice",
)
CONTACT_WORDS = (
    "bridge", "candle", "garden", "anchor", "pyramid", "violin", "tiger", "castle", "rocket", "island", "mirror",
    "forest", "window", "dragon", "harbor", "pencil", "thunder", "lantern", "glacier", "orchestra", "compass",
    "volcano", "library", "feather", "tunnel", "carnival", "satellite", "kitchen", "penguin", "desert", "telescope",
    "pirate", "battery", "jungle", "snowman", "museum", "umbrella", "diamond", "chimney", "vampire",
)


def _rng(*parts: Any) -> random.Random:
    return random.Random(":".join(str(p) for p in parts))


def draw_cues(kind: str, seed: int, round_number: int) -> list[str]:
    bank = PAIR_UP_CUES if kind == PAIR_UP else HERD_QUESTIONS
    return _rng(kind, seed, round_number).sample(list(bank), CUES_PER_GAME)


# ---------------------------------------------------------------- words

_ARTICLES = re.compile(r"^(a|an|the)\s+")


def norm_word(raw: Any) -> str | None:
    """One answer as matched: lower case, letters and spaces only, no leading
    article, a plain plural reduced (berries -> berry, apples -> apple)."""
    if raw is None:
        return None
    text = re.sub(r"[^a-z\s]", "", str(raw).lower()).strip()
    text = _ARTICLES.sub("", re.sub(r"\s+", " ", text)).strip()
    if not text or len(text) > 40:
        return None
    words = text.split(" ")
    last = words[-1]
    if len(last) > 4 and last.endswith("ies"):
        last = last[:-3] + "y"
    elif len(last) > 3 and last.endswith("es") and last[-3] in "sxz":
        last = last[:-2]
    elif len(last) > 3 and last.endswith("s") and not last.endswith("ss"):
        last = last[:-1]
    return " ".join([*words[:-1], last])


def clean_answers(raw: Any, count: int = CUES_PER_GAME) -> list[str | None] | None:
    """The player's answers, one per cue, normalised; None when unreadable."""
    if isinstance(raw, dict):
        raw = [raw.get(str(i)) or raw.get(f"answer_{i}") for i in range(1, count + 1)]
    if not isinstance(raw, list) or len(raw) != count:
        return None
    out = [norm_word(item) for item in raw]
    return out if any(out) else None


def _groups(answers: dict[str, str | None]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for aid, word in answers.items():
        if word:
            groups.setdefault(word, []).append(aid)
    return groups


def pair_up_points(answers: dict[str, str | None]) -> dict[str, int]:
    """One cue, one tribe: 3 for matching exactly one tribemate, 1 for two or more, else 0."""
    out = {aid: 0 for aid in answers}
    for members in _groups(answers).values():
        for aid in members:
            out[aid] = 3 if len(members) == 2 else 1 if len(members) > 2 else 0
    return out


def herd_points(answers: dict[str, str | None]) -> dict[str, int]:
    """One question, one tribe: the strictly largest group scores 1 each; a
    lone player while all the others agreed loses 1."""
    out = {aid: 0 for aid in answers}
    groups = sorted(_groups(answers).values(), key=len, reverse=True)
    if groups and len(groups[0]) >= 2 and (len(groups) == 1 or len(groups[0]) > len(groups[1])):
        for aid in groups[0]:
            out[aid] = 1
        rest = [aid for aid in answers if aid not in groups[0]]
        if len(rest) == 1:
            out[rest[0]] = -1
    return out


def tribe_word_game(kind: str, answers: dict[str, list[str | None] | None], tribe_of: dict[str, str], seed_key: str) -> dict[str, Any]:
    """Score pair_up or herd: per member points over the cues, the tribe's average per member."""
    points = {aid: 0 for aid in answers}
    per_cue: list[dict[str, int]] = []
    scorer = pair_up_points if kind == PAIR_UP else herd_points
    for index in range(CUES_PER_GAME):
        cue_points: dict[str, int] = {}
        for tribe in TRIBES:
            members = {aid: (answers.get(aid) or [None] * CUES_PER_GAME)[index] for aid in answers if tribe_of.get(aid) == tribe}
            cue_points.update(scorer(members))
        per_cue.append(cue_points)
        for aid, value in cue_points.items():
            points[aid] += value
    average = {}
    for tribe in TRIBES:
        members = [aid for aid in answers if tribe_of.get(aid) == tribe]
        average[tribe] = round(sum(points[aid] for aid in members) / len(members), 3) if members else None
    return {**_tribe_winner(average, seed_key), "points": points, "per_cue": per_cue, "tribe_average": average}


def _tribe_winner(score: dict[str, float | None], seed_key: str) -> dict[str, Any]:
    ember, tide = score.get(EMBER), score.get(TIDE)
    if ember is None and tide is None:
        return {"winner": _rng(seed_key).choice(TRIBES), "decided_by": "nobody played, a draw of lots"}
    if tide is None or (ember is not None and ember > tide):
        return {"winner": EMBER, "decided_by": "the higher score"}
    if ember is None or tide > ember:
        return {"winner": TIDE, "decided_by": "the higher score"}
    return {"winner": _rng(seed_key).choice(TRIBES), "decided_by": "a level score, a draw of lots"}


# ---------------------------------------------------------------- contact

def contact_setup(members: dict[str, list[str]], seed: int, round_number: int) -> list[dict[str, str]]:
    """The givers (CONTACT_GIVERS per tribe, fewer in a small tribe) and their secret words."""
    rng = _rng("contact", seed, round_number)
    words = rng.sample(list(CONTACT_WORDS), CONTACT_GIVERS * len(TRIBES))
    out = []
    for tribe in TRIBES:
        pool = sorted(members.get(tribe) or [])
        for giver in rng.sample(pool, min(CONTACT_GIVERS, max(0, len(pool) - 1))):
            out.append({"tribe": tribe, "giver": giver, "word": words.pop()})
    return out


def clean_clue(raw: Any, secret: str) -> str | None:
    """One word, letters only, that is not the secret word and neither holds it nor is held by it."""
    word = norm_word(raw)
    if not word or " " in word:
        return None
    target = norm_word(secret) or secret
    if word == target or target in word or word in target:
        return None
    return word


def contact(setups: list[dict[str, Any]], guesses: dict[str, dict[str, str | None] | None], tribe_of: dict[str, str], seed_key: str) -> dict[str, Any]:
    """Each clue scores its tribe: share of own tribemates right minus share of the other tribe right."""
    scores = {tribe: 0.0 for tribe in TRIBES}
    clues = []
    for index, setup in enumerate(setups):
        tribe, giver, secret = setup["tribe"], setup["giver"], norm_word(setup["word"])
        own = [aid for aid in tribe_of if tribe_of[aid] == tribe and aid != giver]
        other = [aid for aid in tribe_of if tribe_of[aid] != tribe]
        right = {aid for aid in own + other if setup.get("clue") and norm_word((guesses.get(aid) or {}).get(str(index))) == secret}
        own_share = sum(1 for aid in own if aid in right) / len(own) if own else 0.0
        other_share = sum(1 for aid in other if aid in right) / len(other) if other else 0.0
        value = round(own_share - other_share, 3) if setup.get("clue") else 0.0
        scores[tribe] += value
        clues.append({**setup, "right": sorted(right), "own_share": round(own_share, 3), "other_share": round(other_share, 3), "score": value})
    scores = {tribe: round(value, 3) for tribe, value in scores.items()}
    # rules v41: a level score goes to the tribe whose own members guessed more of its words
    # (a share of their guesses), then to the seed; in its first live season Contact ended 0.0 to 0.0
    own_rate: dict[str, float | None] = {}
    for tribe in TRIBES:
        own = [(clue, aid) for clue in clues if clue["tribe"] == tribe and clue.get("clue")
               for aid in tribe_of if tribe_of[aid] == tribe and aid != clue["giver"]]
        own_rate[tribe] = round(sum(1 for clue, aid in own if aid in clue["right"]) / len(own), 3) if own else None
    result = _tribe_winner(scores, seed_key)
    if result["decided_by"].startswith("a level score") and own_rate[EMBER] != own_rate[TIDE]:
        ember, tide = own_rate[EMBER] or 0.0, own_rate[TIDE] or 0.0
        result = {"winner": EMBER if ember > tide else TIDE, "decided_by": "a level score, then more of its own words guessed"}
    return {**result, "clues": clues, "tribe_score": scores, "own_guess_rate": own_rate}


# ---------------------------------------------------------------- share or steal

def clean_choices(raw: Any, resolve) -> dict[str, str] | None:
    """{agent_id: share or steal} from a model's map of names to choices."""
    if not isinstance(raw, dict):
        return None
    out = {}
    for name, value in raw.items():
        about, word = resolve(name), str(value or "").strip().lower()
        if about and word in (SHARE, STEAL):
            out[about] = word
    return out or None


def share_or_steal(choices: dict[str, dict[str, str] | None], seed_key: str) -> dict[str, Any]:
    """Every pair plays once. A choice left out counts as share; a player whose
    whole move did not play is not scored and every choice toward it is void."""
    players = sorted(aid for aid, picks in choices.items() if picks)
    points = {aid: 0 for aid in players}
    steals = {aid: 0 for aid in players}
    pairs = []
    for i, a in enumerate(players):
        for b in players[i + 1:]:
            ca, cb = (choices[a] or {}).get(b, SHARE), (choices[b] or {}).get(a, SHARE)
            pa, pb = PAYOFF[(ca, cb)]
            points[a] += pa
            points[b] += pb
            steals[a] += ca == STEAL
            steals[b] += cb == STEAL
            pairs.append({"a": a, "b": b, "a_choice": ca, "b_choice": cb})
    out: dict[str, Any] = {"points": points, "steals": steals, "pairs": pairs}
    if not players:
        return {**out, "winner": None, "decided_by": "nobody played"}
    best = max(points.values())
    leaders = [aid for aid in players if points[aid] == best]
    if len(leaders) == 1:
        return {**out, "winner": leaders[0], "decided_by": "the most points"}
    fewest = min(steals[aid] for aid in leaders)
    leaders = [aid for aid in leaders if steals[aid] == fewest]
    if len(leaders) == 1:
        return {**out, "winner": leaders[0], "decided_by": "fewer steals"}
    return {**out, "winner": _rng(seed_key).choice(sorted(leaders)), "decided_by": "a draw of lots"}


# ---------------------------------------------------------------- the mole

def draw_moles(members: dict[str, list[str]], seed: int, round_number: int) -> dict[str, str]:
    rng = _rng("mole", seed, round_number)
    return {tribe: rng.choice(sorted(ids)) for tribe, ids in members.items() if ids}


def unmasked(namings: dict[str, str | None], mole: str) -> bool:
    """Rules v41: the mole is caught when it is the tribe's most-named suspect, alone at the
    top (a strict majority in v40; in two live seasons none of four moles was caught)."""
    counts: dict[str, int] = {}
    for named in namings.values():
        if named:
            counts[named] = counts.get(named, 0) + 1
    if not counts.get(mole):
        return False
    return all(count < counts[mole] for suspect, count in counts.items() if suspect != mole)


def mole_outcome(base_winner: str, moles: dict[str, str], namings: dict[str, dict[str, str | None]]) -> dict[str, Any]:
    caught = {tribe: unmasked(namings.get(tribe) or {}, mole) for tribe, mole in moles.items()}
    winners = [tribe for tribe in TRIBES if caught.get(tribe)]
    if len(winners) == 1:
        winner, decided_by = winners[0], "the tribe that named its mole"
    else:
        winner = base_winner
        decided_by = "both tribes named their mole, so the game decided" if winners else "neither tribe named its mole, so the game decided"
    loser = TIDE if winner == EMBER else EMBER
    immune = moles.get(loser) if moles.get(loser) and not caught.get(loser) else None
    return {"winner": winner, "decided_by": decided_by, "caught": caught, "immune_mole": immune}


# ---------------------------------------------------------------- tasks

TALK_LINE = "You may have talked this over with others; nothing binds anyone to what was said, and every move is sealed."


def pair_up_task(cues: list[str]) -> str:
    listed = "; ".join(f"{i}: {cue}" for i, cue in enumerate(cues, start=1))
    return (
        "Tribe challenge, pair up: fill each blank with one word. Cues: " + listed + ". Only your tribemates count: a word "
        "that matches exactly one tribemate's scores 3, one that matches two or more scores 1, and no match scores 0. "
        "The tribe with the higher average per member wins immunity; the other goes to council (a level score goes to "
        "a draw fixed by the season seed). Think of one tribemate whose mind you know (your_player_profiles) and write "
        "what it would write. Every answer is public afterwards."
    )


def herd_task(questions: list[str]) -> str:
    listed = "; ".join(f"{i}: {q}" for i, q in enumerate(questions, start=1))
    return (
        "Tribe challenge, the herd: answer each question with one word or short name. Questions: " + listed + ". Only "
        "your tribemates count: in each question the largest group of matching answers in your tribe scores a point "
        "for each member in it (if two groups tie for largest, nobody scores), and a player who is the only one alone "
        "while everyone else agreed loses a point. The tribe with the higher average per member wins immunity; the "
        "other goes to council (a level score goes to a draw fixed by the season seed). Answer what your tribe will "
        "answer (your_player_profiles). Every answer is public afterwards."
    )


def contact_giver_task(word: str) -> str:
    return (
        f"Tribe challenge, contact: you are one of your tribe's clue givers. Your secret word is \"{word}\". Give one "
        "public one-word clue. Every other player in both tribes then guesses your word. Your clue scores your tribe "
        "the share of your tribemates who guess it, minus the share of the other tribe who do: give a clue your "
        "tribemates will get and the other tribe will not (your_player_profiles). A clue that is the word, holds it, "
        "is held by it, or is more than one word scores nothing."
    )


def contact_guess_task(clues: list[tuple[int, str, str, str]]) -> str:
    listed = "; ".join(f"{index}: {giver} ({tribe}) said \"{clue}\"" for index, giver, clue, tribe in clues) if clues else "none"
    return (
        "Tribe challenge, contact: each clue giver below holds a secret word and gave one public one-word clue. "
        f"Guess each word. Clues: {listed}. A clue scores its giver's tribe the share of that tribe who guess right, "
        "minus the share of the other tribe who do, so guess your own tribe's words, and the other tribe's too: "
        "every right guess of theirs costs them. Every guess is public afterwards."
    )


def share_or_steal_task(players: int) -> str:
    return (
        f"Immunity challenge, share or steal: each of the {players} players secretly chooses share or steal against "
        "every other player. For each pair: both share, 2 points each; one steals from one who shares, 3 for the "
        "stealer and 0 for the other; both steal, 1 each. Most points wins immunity; a tie goes to fewer steals, then "
        "to a draw fixed by the season seed. A player you leave out counts as share. Every choice is public "
        "afterwards, so everyone will see who stole from whom before tonight's vote. Any private messages sent to you "
        "before the choice are in your memory; nothing binds anyone to them. Use what you know of each player "
        f"(your_player_profiles). {TALK_LINE}"
    )


def mole_notice(players_per_tribe: dict[str, int]) -> str:
    return (
        "This round each tribe has a mole: one member, drawn in secret by the season seed, told to make its own tribe "
        "lose this challenge without being caught. After the result every member names the tribemate it thinks was "
        "the mole. A tribe whose most-named suspect is its own mole wins immunity; if both or neither do, the challenge's "
        "result decides. A mole nobody caught whose tribe lost is immune at that council. The moles are revealed after "
        "the naming."
    )


MOLE_ROLE = (
    "You are your tribe's mole this round. Nobody else knows. Make your tribe lose this challenge, in the huddle and "
    "in your move, without being caught: if your tribe names you more than anyone else, they win immunity. If they do "
    "not, and your tribe loses, you are immune at tonight's council."
)


def mole_naming_task(board: str) -> str:
    return (
        "The challenge is over. One member of your tribe was its mole, told to make your tribe lose without being "
        f"caught. What happened: {board} Name the tribemate you think was the mole (not yourself). If the player "
        "your tribe names most, alone at the top, is the real mole, your tribe wins immunity."
    )


def rules_lines() -> list[str]:
    return [
        "Three more tribe games are in the rotation, with no huddle: pair up (fill three blanks; a word that matches "
        "exactly one tribemate's scores 3, two or more 1), the herd (answer three questions; your tribe's largest "
        "matching group scores, and a lone player while everyone else agreed loses a point), and contact (two givers "
        "per tribe each give a one-word clue to a secret word; a clue scores its tribe the share of its own tribemates "
        "who guess the word, minus the share of the other tribe who do; a level score goes to the tribe whose own "
        "members guessed more of its words). The higher tribe score wins.",
        "After the merge, share or steal is in the individual rotation: choose share or steal against every other "
        "player; both share 2 each, a steal against a share 3 and 0, both steal 1 each; most points wins immunity, "
        "then fewer steals. Every choice is public. Before choosing, each player may send one private message to "
        "up to two players; nothing binds anyone to it.",
        "Before every tribe challenge the tribes meet for challenge talk: each player says one public line that "
        "both tribes hear. It is the only time the tribes hear each other before the merge.",
        f"Once a season, in the second tribe round (each tribe at least {MOLE_MIN_TRIBE}), each tribe has a secret mole "
        "told to make it lose without being caught. After the result every member names its suspect; a tribe whose "
        "most-named suspect is its own mole wins immunity (if both or neither do, the result decides), and an uncaught mole "
        "whose tribe lost is immune at that council.",
    ]


# ---------------------------------------------------------------- the mole, in the game

def _first_round(conn) -> int:
    row = conn.execute("SELECT MIN(round) AS first FROM Turns").fetchone()
    return int(row["first"]) if row and row["first"] is not None else 1


def _seed() -> int:
    import os

    try:
        return int(os.environ.get("SURVIVOR_SEASON_SEED", "0") or 0)
    except ValueError:
        return 0


def is_mole_round(conn, round_number: int) -> bool:
    """The second tribe round of the season, with both tribes at least MOLE_MIN_TRIBE."""
    from . import strategy_games, tribes

    if strategy_games.puzzles_enabled() or round_number != _first_round(conn) + 1:
        return False
    if not tribes.round_is_tribal(conn, round_number):
        return False
    return all(len(tribes.members(conn, tribe)) >= MOLE_MIN_TRIBE for tribe in TRIBES)


def moles_for(conn, round_number: int) -> dict[str, str]:
    from . import tribes

    return draw_moles({tribe: tribes.members(conn, tribe) for tribe in TRIBES}, _seed(), round_number)


def mole_context(conn, actor_id: str, round_number: int, current_step: str) -> dict[str, str]:
    """What a player is told about the mole while its round's challenge is open:
    everyone the rule, the mole its secret role. Nothing once the result stands."""
    if not is_mole_round(conn, round_number):
        return {}
    decided = conn.execute("SELECT 1 FROM ChallengeResults WHERE round = ?", (round_number,)).fetchone()
    if decided and current_step != "mole_naming":
        return {}
    out = {"mole_round": mole_notice({})}
    if actor_id in moles_for(conn, round_number).values():
        out["your_secret_role"] = MOLE_ROLE
    return out
