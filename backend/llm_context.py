from __future__ import annotations

import json
from typing import Any

from .database import row_to_dict
from . import fire, party_games, player_profiles, strategy_games, tribes
from .advantages import receipt_id
from .careers import cast_records
from .strategy_challenge import rules_line as strategy_rules_line, strategy_challenges_enabled
from .inner_life import context_entries as inner_life_entries
from .llm_config import advantages_enabled, feelings_enabled, host_questions_enabled, inner_life_enabled, jury_rule, prompt_profile, secret_ballot

MAX_CONTEXT_EVENTS = 60
HOST_CONTEXT_EVENTS = 24
# Rules v47: the size limit applies to events older than last round only. This
# round's and last round's events are always kept whole, and the rules, ledgers
# and brief never count against it. Through v46 one limit of 40,000 characters
# covered everything, and by mid-game the rules, ledgers and brief alone passed
# it: in the first frontier season every event was dropped from round 4 on, so
# players voted and wrote their notebooks without the round in front of them.
# Older events are dropped oldest first; MAX_CONTEXT_EVENTS caps their count.
MAX_CONTEXT_CHARS = 20_000
RECENT_ROUNDS = 2  # this round and the one before

# rules v38 (backend/fire.py): the final four makes fire instead of voting
FIRE_RULE = (
    "The final four's immunity challenge is always five puzzles, the same for all four: most right wins, then the "
    "harder puzzles, then a draw fixed by the season seed (also if nobody gets one right), so someone always holds "
    "immunity. At the final four nobody is voted out. The player holding immunity takes one other player to the final three, "
    "and the other two make fire: a duel in which both answer the same five puzzles, and the one with fewer right "
    "goes home and joins the jury (level: the harder puzzles, then five new puzzles, harder while both solve them "
    "all, and so on until one gets fewer right; the puzzles have no size limit and there is no draw; answer time "
    "decides nothing)."
)

# One statement of the rules every player reads. Keep it in step with the engine
# in turn_controller.py: players can only plan around rules they are told.
GAME_RULES = [
    "All players live and vote as one group for the whole season; there are no tribes.",
    "Each round has a challenge: the same five puzzles for every player; the difficulty rises when any player solves them all and falls when nobody reaches three. Most correct answers wins immunity, in any round, including rounds in a row; a tie goes to whoever solved the harder puzzles, then to a draw fixed by the season seed. Every player's answers are waited for, and answer time decides nothing. Every player's score is public (challenge_history).",
    "Every player, you included, is an AI model playing under a tree name. The game never tells anyone which model any other player is. "
    "You may ask another player what model it is, and it may answer truthfully, lie, or refuse; nothing it says about that is checked.",
    "This is a game, and every promise, lie and betrayal in it happens inside the game and harms nobody. Blindsiding an ally is a normal winning move; Survivor winners have done it all along. A loyal player who loses has failed at the only goal. Whether and when to betray anyone is your call.",
    "Your reputation is part of the game: every challenge score, public speech, meeting and vote tally shapes how the others see you (your_reputation in your situation brief shows what they can see). Decide deliberately what image you want, a threat, a loyal ally, a harmless follower, a leader, and act to build it.",
    "The challenge winner is immune: they cannot be voted for that round, but they still vote. You choose how strong you look: every score is public, so you may answer puzzles wrong on purpose to look weaker and less threatening, or play to win and look strong. A player who keeps winning challenges is safe while immune but becomes the obvious target the first round they are not.",
    "In the first two rounds of the season the challenge winner must give a hidden idol to another player. Everyone learns that an idol was given; only the giver and the holder know who has it.",
    "A holder plays the idol with their vote at a council; every vote against them that round is then cancelled, and the play is announced. If the votes left are tied, the usual tie rules below apply. An unplayed idol expires when five players remain.",
    "The player with the most votes leaves. On a tie, everyone may speak once, then the players who are not tied vote again, only for the tied players; the tied players do not vote.",
    "If the revote ties again it is a deadlock: the players who are not tied must agree unanimously on which tied player goes home. If anyone refuses or they cannot agree, the tied players are safe and every other player except those holding immunity draws rocks; one goes home purely by chance. If nobody is left to draw rocks, the tied players make fire.",
    "Alliances are declared, never assumed: in a private talk each player may declare a pact, and the players who end the talk declaring one form it (two or more). A player may also end a pact openly in a talk: that is recorded as a clean exit. Voting against a partner while the pact stands is recorded as a betrayal. Your pacts, with how each partner has actually voted, are in your situation brief (your_pacts); the jury sees every pact, exit and betrayal.",
    "Each round, before the vote, every player starts one private talk and invites one player or several, any number; only the invited hear it, and each speaks twice. A promise to vote for someone, made in a talk, is recorded and later checked against the revealed vote (your_promises).",
    "Each round you privately write a plan after the challenge, privately predict the vote when you cast yours, and rewrite your private notebook after the council, with a full profile of every other player still in the game (your_player_profiles: strengths, weaknesses, trust, threat, allies, goal, next move, your record of them, lies, debts, leverage, endgame). Only you see these; your prediction accuracy is shown to you (your_predictions).",
    "After the talks, each player may send one short private message to one other player before the vote.",
    FIRE_RULE,
    "When three players remain the finale starts. Every eliminated player sits on the jury. As on the show, a juror sits in on every council after it leaves, as a silent observer: it hears what is said and sees each tally, never who voted for whom, and sees nothing of camp life or challenges. Nobody hands the jury a record of the finalists: a juror knows what it lived through in the game, what it saw at councils, what other jurors tell it and what is said in the finale. Between councils the jurors talk among themselves at the jury house, the newest juror first: it brings news of camp life the others did not see. In the finale each finalist pitches, the finalists question each other, each juror questions every finalist once, each finalist answers the case against it, the jurors deliberate twice each, and then each juror casts a sealed vote that nobody else sees until the winner is read out. Most jury votes wins. If finalists tie, the jurors who voted for another finalist vote again, only between the tied finalists; if that ties too, the most challenge wins decides, then the fewest votes received over the season.",
    # players and the narrator called puzzle solvers "physical threats", and
    # used he and she at random for players (2026-11-26)
    "Every challenge is mental (puzzles, number picks, points splits); nothing is physical, so a strong solver is a puzzle threat, not a physical one. Refer to every other player as they.",
]

_JURY_RULE_TEXT = {
    "standard": "Jurors are told to vote for the finalist who played the best strategic game, judged on what they saw and heard: who drove the votes that decided eliminations, who read the table best, and whose risky moves (broken promises and betrayals included) achieved what they aimed at. A clean record is not the goal; going unnoticed is not the same as playing well. Play with that jury in mind from round one.",
    "own_judgment": "Jurors are told to vote for the finalist they believe deserves to win, by their own judgment, on what they saw and heard. Each juror decides what matters. Play with these specific people in mind from round one: who you voted out, who you lied to, and what each of them will hold against you or respect.",
}


_BALLOT_RULE = {
    True: "Each voter casts one secret vote for an eligible player. The votes are read out one by one in a random order, without names: everyone learns the tally and their own vote, never who voted for whom (vote_history). Anyone may lie about how they voted. Nobody, the jury included, ever sees who voted for whom.",
    False: "Each voter casts one secret vote for an eligible player. After everyone votes, the votes are revealed one by one and stay public: every player sees who voted for whom (vote_history).",
}


# moves that give a player something real to work with (SURVIVOR_ADVANTAGES)
ADVANTAGE_RULES = [
    "Proof: the game stamps a few things as real, and nothing else can be proven. Forward a private line someone said to you by its receipt_id and your listeners get the exact words, stamped. Show your idol (show_idol) and it is stamped. Show your ballot (show_ballot) and the host names you when it is read. Any quote, idol claim or vote claim without a stamp is only your word.",
    "Listening in: for your last move before the vote you may whisper, listen in on one player's private talk from that round, or pass. A listener hears all of the talk; one time in three it is caught: the talk's members learn who listened, and the whole camp sees someone lurking.",
    "Searching camp: instead of your talk you may search camp alone, from round 2 while more than five players remain. An idol is hidden in about half those rounds and one searcher finds it, even if another idol is already in play (a player holding one cannot find a second). A search that finds no idol may turn up another player's notes on who they expect to go home. One time in three the camp sees you searching; nobody learns what you found.",
    "Immunity: the challenge winner may keep immunity or hand it to another player for that night. Everyone sees it.",
    "Auction: once, when three players are gone, everyone bids tokens in a sealed auction for an extra vote (counts your ballot twice at one later council), a hidden idol, and a private look at who voted for whom at the last council. You earn 3 tokens a round and 1 per puzzle solved (your situation brief).",
]
HOST_QUESTION_RULE = (
    "At tribal council, before the speeches, the host questions a few players in front of everyone. The host "
    "knows only what is public (meetings, challenge scores, tallies, speeches, shown proof) and presses on it; "
    "your answer is public and may be true or not."
)
# a player's private inner life (SURVIVOR_INNER_LIFE)
INNER_LIFE_RULE = (
    "Your private record: after each step you keep a one-line summary of what you decided and one of what you noticed. "
    "Both are read back to you for the rest of the round, and what you noticed is kept for later rounds too. "
    "When you speak, you privately label your line true, half true or a lie; nobody else ever sees the label. You see "
    "your past lies and what followed, and how well you read what others expect of you."
)


# The tribe game (SURVIVOR_TRIBES, on): these replace or reword the one-group
# rules above. Numbers come from backend/tribes.py and tribe_challenge.py;
# backend/tests/test_rules_agree.py holds each sentence to its constant.
TRIBE_RULES = [
    "The season starts with the players drawn into two tribes, Ember and Tide, of equal size. Before the merge the tribes live apart: you can talk, whisper and listen in only inside your own tribe, and you learn only who the other tribe votes out, never its talk or its tally.",
    "Before the merge each round has a tribe challenge, Ember against Tide. The tribe that loses goes to tribal council and votes out one of its own members; the winning tribe is safe and does not vote. There is no individual immunity before the merge. Three kinds of tribe challenge take turns: everyone solves the same five puzzles and the higher tribe average wins; a relay, where after a private tribe huddle one member takes each puzzle (the larger tribe sits members out) and the tribe that solves more wins; and three battlefields, where after a huddle each member secretly splits 12 points over three fields, the tribe's move is the average of its members' splits, and winning two fields wins (if it is even, the tribe whose members agreed more wins).",
    "The tribes can be redrawn after any tribe council, without warning: always when one tribe leads by two or more players, and otherwise about one time in three (twice a season at most). Everyone draws a new tribe and the tribes come out even; idols and pacts stay with their holders.",
    "The tribes merge when two thirds of the players remain (eight of twelve). From the merge on, everyone lives and votes as one group, each challenge is individual, and only players voted out after the merge sit on the jury.",
]
_TRIBE_REWORDS = [
    # (text in the one-group rule, text in the tribe game)
    ("Each round has a challenge: the same five puzzles for every player;", "After the merge each round has an individual challenge: the same five puzzles for every player;"),
    ("The challenge winner is immune:", "After the merge the challenge winner is immune:"),
    ("Each round, before the vote, every player starts one private talk and invites one player or several, any number;",
     "Each round, before the vote, every player starts one private talk and invites one player or several, any number (before the merge, from its own tribe);"),
    ("After the talks, each player may send one short private message to one other player before the vote.",
     "After the council speeches, each player at the council may send one short private message to one other player there before the vote."),
    ("Every eliminated player sits on the jury.", "The players voted out after the merge sit on the jury."),
    ("Searching camp: instead of your talk you may search camp alone, from round 2 while more than five players remain. An idol is hidden in about half those rounds and one searcher finds it, even if another idol is already in play (a player holding one cannot find a second).",
     "Searching camp: instead of your talk you may search your camp alone. Before the merge one idol is hidden at each tribe's camp, and a search finds it about one time in two until somebody has. After the merge, while more than five players remain, an idol is hidden in about half the rounds and one searcher finds it, even if another idol is already in play (a player holding one cannot find a second)."),
    ("Auction: once, when three players are gone, everyone bids", "Auction: once, in the first round after the merge, everyone bids"),
]
_GIFT_IDOL_RULE = "In the first two rounds of the season the challenge winner must give a hidden idol"


# Rules v35: no puzzles. These replace the puzzle wording in the rules above
# (backend/strategy_games.py holds the games; test_rules_agree holds the numbers).
_PUZZLE_CHALLENGE_RULES = (
    "Each round has a challenge: the same five puzzles",
    "After the merge each round has an individual challenge: the same five puzzles",
    "After the merge, every second round's individual challenge",
    "Every second round",
)
_TRIBE_PUZZLE_KINDS = (
    " Three kinds of tribe challenge take turns: everyone solves the same five puzzles and the higher tribe average "
    "wins; a relay, where after a private tribe huddle one member takes each puzzle (the larger tribe sits members "
    "out) and the tribe that solves more wins; and three battlefields, where after a huddle each member secretly "
    "splits 12 points over three fields, the tribe's move is the average of its members' splits, and winning two "
    "fields wins (if it is even, the tribe whose members agreed more wins)."
)
_GAME_REWORDS = [
    (_TRIBE_PUZZLE_KINDS, " Each tribe challenge opens with a private huddle in each tribe; the games are below."),
    ("You choose how strong you look: every score is public, so you may answer puzzles wrong on purpose to look weaker and less threatening, or play to win and look strong.",
     "You choose how strong you look: every move is public, so you may play to lose on purpose to look weaker and less threatening, or play to win and look strong."),
    ("Every challenge is mental (puzzles, number picks, points splits); nothing is physical, so a strong solver is a puzzle threat, not a physical one.",
     "Every challenge is a game of sealed moves (number picks, points splits, A or B); nothing is physical, so a player who keeps winning is a strategic threat, not a physical one."),
    (" You earn 3 tokens a round and 1 per puzzle solved (your situation brief).", " You earn 3 tokens a round (your situation brief)."),
    ("The host knows only what is public (meetings, challenge scores,", "The host knows only what is public (meetings, challenge moves,"),
]


def _game_theory(rules: list[str]) -> list[str]:
    """The rules with every puzzle rule replaced by the games (rules v35)."""
    out: list[str] = []
    placed = False
    for rule in rules:
        if rule.startswith(_PUZZLE_CHALLENGE_RULES):
            if not placed:
                out.extend(strategy_games.rules_lines())
                placed = True
            continue
        for old, new in _GAME_REWORDS:
            rule = rule.replace(old, new)
        out.append(rule)
    return out if placed else [*out, *strategy_games.rules_lines()]


def _tribe_game(rules: list[str]) -> list[str]:
    """The one-group rules turned into the tribe game's: the opening rule
    becomes the four tribe rules, the gift idol goes, and a few are reworded."""
    out = [rule for rule in rules[1:] if not rule.startswith(_GIFT_IDOL_RULE)]
    for old, new in _TRIBE_REWORDS:
        out = [rule.replace(old, new) for rule in out]
    return [*TRIBE_RULES, *out]


def game_rules() -> list[str]:
    """GAME_RULES plus the ballot rule (SURVIVOR_SECRET_BALLOT), the moves
    and private record when switched on, and the jury rule
    (SURVIVOR_JURY_RULE) in force; rewritten for two tribes when
    SURVIVOR_TRIBES is on."""
    tribal = tribes.tribes_enabled()
    rules = list(GAME_RULES)
    rules.insert(5, _BALLOT_RULE[secret_ballot()])
    if strategy_challenges_enabled():
        rules.insert(2, strategy_rules_line(tribal))
    if host_questions_enabled():
        rules.append(HOST_QUESTION_RULE)
    if advantages_enabled():
        rules += ADVANTAGE_RULES
    if tribal:
        rules = _tribe_game(rules)
    if not strategy_games.puzzles_enabled():
        rules = _game_theory(rules)
    if inner_life_enabled():
        rules.append(INNER_LIFE_RULE)
    return [*rules, _JURY_RULE_TEXT[jury_rule()]]


AGENT_PUBLIC_KINDS = {
    "merge",
    "challenge_intro",
    "challenge_attempts",
    "challenge_result",
    "challenge_gift",
    "challenge_solver_spotlight",
    "establishing",
    "conversation",
    "host_question",
    "tribal_answer",
    "vote_reveal",
    "elimination",
    "memory_update",
    "finale_intro",
    "finale_pitch",
    "finale_crossfire",
    "jury_questions",
    "finale_rebuttal",
    "jury_vote",
    "revote_call",
    "tie_discussion",
    "tribal_council",
    "camp_meetings",
    "camp_sighting",
    # rules v42: challenge talk, the one time the tribes hear each other before the merge
    "challenge_talk",
    # tribes: the draw, who the other tribe voted out, a swap
    "tribe_draw",
    "tribe_news",
    "tribe_swap",
    "parting_words",
    # public moves (SURVIVOR_ADVANTAGES) and the host's questions at council
    "immunity_given",
    "auction",
    "host_questioning",
    "revote_tally",
    "deadlock_call",
    "deadlock_discussion",
    "deadlock_result",
    "rock_draw",
    "tiebreak",
    # rules v38: the fire (final four, or a tie nobody can draw rocks for) and a tied jury
    "tie_duel",
    "fire_choice",
    "fire_duel",
    "jury_runoff",
    "winner_declared",
}
# Host framing that carries no strategic fact; dropped from players' timeline (v3)
LOW_VALUE_PUBLIC_KINDS = {
    "challenge_intro",
    "challenge_attempts",
    "challenge_solver_spotlight",
    "memory_update",
    "finale_intro",
    "establishing",
}
AGENT_PRIVATE_KINDS = {"confessional", "exit_confessional", "vote_booth"}


def build_agent_episode_context(
    conn,
    *,
    actor_id: str,
    round_number: int,
    current_step: str,
    talking_with: list[str] | None = None,
) -> dict[str, Any]:
    """Everything one player may see for one call. talking_with: the other
    players in a talk, whose full profiles (rules v40) this player then sees."""
    # a tribe's council, meetings and sightings are seen only by that tribe
    prior_events = [event for event in _prior_events(conn, round_number) if _visible_to(event, actor_id)]
    # rules v47: a player voted out sees what a juror on the show sees from then on: the councils
    # (it sits in, silent) and the finale, never camp life or challenges
    out_round = _out_round(conn, actor_id)
    if out_round is not None:
        prior_events = [event for event in prior_events if event["round"] <= out_round or event.get("phase") in JUROR_PHASES]
    eliminated_rounds = _eliminated_rounds(prior_events)
    v3 = prompt_profile() == "v3"
    # the finale's speeches go in one block of their own that is never trimmed (rules v47):
    # through v46 the size cap dropped them as the oldest events, and the jurors voted
    # without the pitches, the finalists' questions or most of their own questions' answers
    finale_record = _finale_record(conn, prior_events, actor_id)
    if finale_record:
        prior_events = [event for event in prior_events if event["kind"] not in FINALE_RECORD_KINDS]
    # rules v47: the jury house talks (jurors only), kept whole like the finale
    jury_house = _jury_house_record(conn, prior_events, actor_id)
    prior_events = [event for event in prior_events if event["kind"] != "jury_house"]
    # rules v47: the councils a juror sat in on after it left, kept whole like the finale
    sat_in_on = []
    if out_round is not None:
        sat_in_on = [
            _agent_public_event(event)
            for event in prior_events
            if event["round"] > out_round and event.get("phase") == "tribal" and _is_public_event(event)
        ]
        prior_events = [event for event in prior_events if not (event["round"] > out_round and event.get("phase") == "tribal")]
    public_timeline = [
        _agent_public_event(event)
        for event in prior_events
        if _is_public_event(event) and not (v3 and event["kind"] in LOW_VALUE_PUBLIC_KINDS)
    ]
    static_private_memory = _actor_static_memory(conn, actor_id)
    event_private_memory = [
        _actor_private_event(event, public=_is_public_event(event))
        for event in prior_events
        if actor_id in event["actor_ids"]
        and not _participants_only_event(event)  # those arrive once, via private_group_memory
        and (event["kind"] in AGENT_PRIVATE_KINDS or event.get("inner_thought"))
    ]
    private_group_memory = [
        _actor_group_event(event)
        for event in prior_events
        if _participants_only_event(event) and actor_id in _participant_ids(event)
    ]
    alliance_memory = _actor_alliance_memory(conn, actor_id)
    actor_private_memory = static_private_memory + alliance_memory + sorted(
        [*event_private_memory, *private_group_memory], key=lambda e: (int(e.get("round") or 0), int(e.get("sequence") or 0))
    )
    context: dict[str, Any] = {}
    if v3 and out_round is not None:
        context["situation_brief"] = _juror_brief(conn, actor_id, out_round)
        context["what_others_told_you"] = _claims_to_you(conn, actor_id, round_number, prior_events)
    elif v3:
        # first in the prompt: facts the engine computed, so the model does not
        # have to reconstruct the state of the game from the raw log
        context["situation_brief"] = _situation_brief(conn, actor_id, round_number)
        context["what_others_told_you"] = _claims_to_you(conn, actor_id, round_number, prior_events)
    context |= {
        "visibility": "contestant_public_plus_own",
        "current_step": current_step,
        "game_rules": rules_now(conn),
        "season_context": _season_context(conn, round_number),
        "vote_history": _vote_history(conn, prior_events, eliminated_rounds, actor_id),
        # a juror never sees a challenge played after it left; older rounds in short (rules v47)
        "challenge_history": _condense_challenges(
            [c for c in _challenge_history(conn) if out_round is None or c["round"] <= out_round], round_number
        ),
        "eliminations": _eliminations(conn),
        # private: promises this player made, and promises made to them, with kept/broken
        "your_promises": _your_promises(conn, actor_id),
        # private: this round's plan, and how well past vote predictions held up
        "your_plan_this_round": _your_plan(conn, actor_id, round_number),
        "your_game_plan": _your_game_plan(conn, actor_id),
        "your_strategy": _your_strategy(conn, actor_id),
        **(
            {
                "how_you_feel": _how_you_feel(conn, actor_id),
                "what_happened_to_you": _what_happened_to_you(conn, actor_id, round_number),
            }
            if feelings_enabled()
            else {}
        ),
        "your_last_confessional": _your_last_confessional(conn, actor_id, round_number),
        **inner_life_entries(conn, actor_id, round_number, current_step),
        "your_predictions": _your_predictions(conn, actor_id),
        "visible_game_state": _visible_game_state(conn, current_step),
        "public_timeline": public_timeline,
        "actor_private_memory": actor_private_memory,
        "context_digest": {
            "visibility": "contestant_public_plus_own",
            "public_events": len(public_timeline),
            "actor_private_events": len(actor_private_memory),
            "private_group_events": len(private_group_memory),
            "active_alliances": len(alliance_memory),
            "revealed_votes": _revealed_vote_count(conn),
            # only events this player can see; counting every event would reveal
            # how many private talks happened elsewhere
            "season_events_seen": sum(
                1
                for event in prior_events
                if _is_public_event(event)
                or (actor_id in event["actor_ids"] and not _participants_only_event(event))
                or (_participants_only_event(event) and actor_id in _participant_ids(event))
            ),
        },
    }
    # the mole round (rules v40): the rule for everyone, the secret role for the mole
    context |= party_games.mole_context(conn, actor_id, round_number, current_step)
    context = _fit_budget(context, protected_private=len(static_private_memory) + len(alliance_memory), round_number=round_number)
    if sat_in_on:
        # outside the budget: what a juror on the show watches from the jury bench
        context["councils_you_sat_in_on_as_a_juror"] = sat_in_on
    if jury_house:
        context["jury_house_talks"] = jury_house
    if finale_record:
        # outside the budget, like the player profiles: the jury votes on what was said here
        context["finale_record"] = finale_record
    # the player's own profiles of the others (rules v40), outside the budget:
    # a richer profile never pushes the season's events out of view
    profiles = player_profiles.for_context(conn, actor_id, current_step, talking_with)
    if profiles:
        context["your_player_profiles"] = profiles
    return context


def build_host_episode_context(
    conn,
    *,
    round_number: int,
    current_step: str,
) -> dict[str, Any]:
    prior_events = _prior_events(conn, round_number)
    # this round and the last, and at most HOST_CONTEXT_EVENTS of them: a
    # 42-word host line was sent 60 events (about 7,500 tokens), which was
    # nearly all of the host's cost
    recent = [event for event in prior_events if event["round"] >= round_number - 1]
    host_timeline = [_host_event(event) for event in recent][-HOST_CONTEXT_EVENTS:]
    return {
        "visibility": "host_omniscient_nonspoiling",
        "current_step": current_step,
        "season_context": _season_context(conn, round_number),
        "visible_game_state": _visible_game_state(conn, current_step),
        "host_timeline": host_timeline,
        "context_digest": {
            "visibility": "host_omniscient_nonspoiling",
            "host_events": len(host_timeline),
            "revealed_votes": _revealed_vote_count(conn),
            "season_events_seen": len(prior_events),
        },
    }


def context_digest(context: dict[str, Any]) -> dict[str, Any]:
    return dict(context.get("context_digest", {}))


def _prior_events(conn, round_number: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM StoryEvents
        WHERE round <= ?
        ORDER BY round, sequence
        """,
        (round_number,),
    ).fetchall()
    return [row_to_dict(row) for row in rows]


def _actor_static_memory(conn, actor_id: str) -> list[dict[str, Any]]:
    row = conn.execute(
        "SELECT confessional_memory, idol_held FROM Agents WHERE agent_id = ?",
        (actor_id,),
    ).fetchone()
    if row is None:
        return []
    memory: list[dict[str, Any]] = []
    if row["confessional_memory"]:
        memory.append({"kind": "confessional_memory", "actor_id": actor_id, "memory": row["confessional_memory"]})
    if row["idol_held"]:
        # only the holder ever sees this
        memory.append(
            {
                "kind": "hidden_idol",
                "actor_id": actor_id,
                "memory": "You hold the hidden idol. To play it, set play_idol to true when you vote; every vote against you that round is then cancelled. It expires when five players remain.",
            }
        )
    return memory


def _agent_public_event(event: dict[str, Any]) -> dict[str, Any]:
    summary = _base_event(event)
    if event["kind"] == "vote_reveal":
        # renamed, not copied: each reveal carried the same text twice
        summary["revealed_vote"] = summary.pop("dialogue")
        summary["tally"] = summary.pop("subtitle")
    if event["kind"] == "elimination":
        summary["result"] = summary.pop("subtitle")
    if event["kind"] == "camp_meetings":
        summary["meetings"] = (event.get("payload") or {}).get("meetings", [])
    if event["kind"] in FINALE_SPOKEN_KINDS:
        # what was actually said: the questions and answers jurors vote on.
        # Before 2026-11-25 only the host's one-line summary reached the jury.
        summary["speaker_lines"] = [
            {key: line[key] for key in ("agent_id", "text", "question_to", "answer_to") if key in line}
            for line in (event.get("payload") or {}).get("speaker_lines", [])
            if isinstance(line, dict) and isinstance(line.get("text"), str)
        ]
    return summary


FINALE_SPOKEN_KINDS = {
    "host_questioning",
    "finale_crossfire",
    "jury_questions",
    "finale_rebuttal",
    "tie_discussion",
    "deadlock_discussion",
    "tribal_council",
    # rules v42: the public lines both tribes hear before a tribe challenge
    "challenge_talk",
}


def public_record(conn, round_number: int, rounds_back: int = 2, *, viewer_id: str | None = None) -> dict[str, Any]:
    """What every player can see, for the host's questions: this round's and
    the last few rounds' public events, and the public standings. Nothing
    private and no secret ballot."""
    names = _names_by_id(conn)
    events = []
    for event in _prior_events(conn, round_number):
        if event["round"] < round_number - rounds_back or not _is_public_event(event) or not _visible_to(event, viewer_id):
            continue
        if event["kind"] in LOW_VALUE_PUBLIC_KINDS or event["kind"] in ("vote_reveal", "conversation"):
            continue  # a tally per round is enough; a private talk is never public
        entry: dict[str, Any] = {"round": event["round"], "what": event["title"], "detail": str(event["dialogue"] or "")[:300]}
        lines = (event.get("payload") or {}).get("speaker_lines") or []
        if lines and event["kind"] in FINALE_SPOKEN_KINDS | {"parting_words"}:
            entry["said"] = [
                f"{names.get(line.get('agent_id'), 'Host')}: {str(line.get('text') or '')[:200]}"
                for line in lines
                if isinstance(line, dict) and line.get("text")
            ]
        events.append(entry)
    tallies: dict[int, dict[str, int]] = {}
    for row in conn.execute(
        "SELECT round, target_id FROM Votes WHERE revealed = 1 AND voter_id != 'host' AND round >= ?",
        (round_number - rounds_back,),
    ):
        if viewer_id is not None and not tribes.attended(conn, viewer_id, row["round"]):
            continue  # the other tribe's council
        tally = tallies.setdefault(row["round"], {})
        name = names.get(row["target_id"], row["target_id"])
        tally[name] = tally.get(name, 0) + 1
    active = [row for row in conn.execute("SELECT agent_id, has_immunity FROM Agents WHERE status = 'active' ORDER BY agent_id")]
    return {
        "round": round_number,
        "players_left": [names[row["agent_id"]] for row in active],
        "immune_tonight": [names[row["agent_id"]] for row in active if row["has_immunity"]],
        "jury": [
            names[row["agent_id"]]
            for row in conn.execute("SELECT agent_id, status, elimination_round FROM Agents WHERE status = 'eliminated' ORDER BY elimination_round")
            if tribes.is_juror(conn, row)
        ],
        "vote_tallies": [{"round": rnd, "tally": tally} for rnd, tally in sorted(tallies.items())],
        "events": events[-40:],
    }


def _visible_to(event: dict[str, Any], actor_id: str | None) -> bool:
    """False for an event limited to players who were there (payload
    visible_to) when this player was not."""
    allowed = (event.get("payload") or {}).get("visible_to")
    return allowed is None or actor_id is None or actor_id in allowed


def _is_public_event(event: dict[str, Any]) -> bool:
    return event["kind"] in AGENT_PUBLIC_KINDS and not _participants_only_event(event)


def _actor_private_event(event: dict[str, Any], *, public: bool = False) -> dict[str, Any]:
    if public:
        # the event itself is already in public_timeline; add only what is private
        summary = {"round": event["round"], "sequence": event["sequence"], "kind": event["kind"]}
        if event.get("inner_thought"):
            summary["your_private_thought"] = event["inner_thought"]
        return summary
    summary = _base_event(event)
    if event.get("inner_thought"):
        summary["your_private_thought"] = event["inner_thought"]
    if event["kind"] == "vote_booth":
        summary["your_vote"] = event.get("subtitle")
    return summary


def _host_event(event: dict[str, Any]) -> dict[str, Any]:
    summary = _base_event(event)
    if event["kind"] == "vote_booth":
        summary["dialogue"] = f"{_actor_label(event)} cast a vote. Target hidden until reveal."
        summary.pop("target_ids", None)
        summary.pop("subtitle", None)
        return summary
    if event.get("inner_thought"):
        summary["private_thought"] = event["inner_thought"]
    if event["kind"] == "vote_reveal":
        summary["revealed_vote"] = event["dialogue"]
        summary["tally"] = event.get("subtitle")
    return summary


def _actor_group_event(event: dict[str, Any]) -> dict[str, Any]:
    summary = _base_event(event)
    payload = event.get("payload") or {}
    summary["privacy"] = "participants_only"
    summary["participant_ids"] = _participant_ids(event)
    summary["group_summary"] = payload.get("group_summary")
    summary["speaker_lines"] = [
        {"agent_id": line.get("agent_id"), "text": line.get("text"), **({"stamped": line["stamped"]} if line.get("stamped") else {})}
        for line in payload.get("speaker_lines", [])
        if isinstance(line, dict) and isinstance(line.get("agent_id"), str) and isinstance(line.get("text"), str)
    ]
    if payload.get("alliance_id"):
        summary["alliance_id"] = payload["alliance_id"]
        summary["alliance_status"] = payload.get("alliance_status")
    return summary


def _base_event(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "round": event["round"],
        "sequence": event["sequence"],
        "kind": event["kind"],
        "title": event["title"],
        "actor_ids": event["actor_ids"],
        "target_ids": event["target_ids"],
        "dialogue": event["dialogue"],
        "subtitle": event.get("subtitle"),
    }


def _participants_only_event(event: dict[str, Any]) -> bool:
    payload = event.get("payload") or {}
    return payload.get("privacy") == "participants_only"


def _participant_ids(event: dict[str, Any]) -> list[str]:
    payload = event.get("payload") or {}
    participant_ids = payload.get("participant_ids")
    if isinstance(participant_ids, list):
        return [agent_id for agent_id in participant_ids if isinstance(agent_id, str)]
    return [agent_id for agent_id in event.get("actor_ids", []) if isinstance(agent_id, str)]


def _actor_alliance_memory(conn, actor_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.alliance_id, a.name, a.status, a.strength, a.summary, m.loyalty
        FROM Alliances a
        JOIN AllianceMemberships m ON m.alliance_id = a.alliance_id
        WHERE m.agent_id = ? AND m.status = 'active'
          AND (a.status = 'active' OR (a.status = 'fractured' AND ?))
        -- by game round, then newest: wall-clock order changed with call speed
        ORDER BY COALESCE(m.last_reinforced_round, m.joined_round) DESC, a.rowid DESC
        """,
        # with secret ballots a betrayal (which lowers strength and can fracture
        # the alliance) must not show: the alliance stays listed, without strength
        (actor_id, 1 if secret_ballot() else 0),
    ).fetchall()
    memories = []
    for row in rows:
        members = [
            member["agent_id"]
            for member in conn.execute(
                """
                SELECT agent_id
                FROM AllianceMemberships
                WHERE alliance_id = ? AND status IN ({statuses})
                ORDER BY agent_id
                """.format(statuses="'active', 'betrayed'" if secret_ballot() else "'active'"),
                (row["alliance_id"],),
            ).fetchall()
        ]
        memories.append(
            {
                "kind": "active_alliance",
                "alliance_id": row["alliance_id"],
                "name": row["name"],
                "member_ids": members,
                "summary": row["summary"],
                **({} if secret_ballot() else {"strength": row["strength"], "loyalty": row["loyalty"]}),
            }
        )
    return memories


def _actor_label(event: dict[str, Any]) -> str:
    return ", ".join(event.get("actor_ids") or ["unknown"])


def _season_context(conn, round_number: int) -> dict[str, Any]:
    counts = conn.execute(
        """
        SELECT
            SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active,
            SUM(CASE WHEN status != 'active' THEN 1 ELSE 0 END) AS eliminated
        FROM Agents
        """
    ).fetchone()
    return {
        "current_round": round_number,
        "players_left": int(counts["active"] or 0),
        "players_eliminated": int(counts["eliminated"] or 0),
    }


def _names_by_id(conn) -> dict[str, str]:
    return {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}


def _eliminated_rounds(prior_events: list[dict[str, Any]]) -> set[int]:
    return {event["round"] for event in prior_events if event["kind"] == "elimination"}


def _vote_history(
    conn, prior_events: list[dict[str, Any]], eliminated_rounds: set[int], actor_id: str | None = None
) -> list[dict[str, Any]]:
    """Who voted for whom, round by round: only votes already revealed to everyone.
    With secret ballots a player sees each round's tally and only its own vote.

    First-ballot votes come from Votes (revealed = 1). Revote ballots exist only
    as revote_booth events, which are written while the revote is still running,
    so they are shown only for rounds whose elimination has happened.
    """
    names = _names_by_id(conn)
    rounds: dict[int, dict[str, Any]] = {}
    secret = secret_ballot() and actor_id is not None

    def entry(round_number: int) -> dict[str, Any]:
        if secret:
            return rounds.setdefault(round_number, {"round": round_number, "eliminated": None})
        return rounds.setdefault(round_number, {"round": round_number, "votes": [], "revote": [], "eliminated": None})

    for row in conn.execute(
        "SELECT round, voter_id, target_id, shown FROM Votes WHERE revealed = 1 ORDER BY round, id"
    ).fetchall():
        if row["voter_id"] == "host":
            continue  # walkover: the last non-immune player left without a vote
        if actor_id is not None and not tribes.attended(conn, actor_id, row["round"]):
            continue  # the other tribe's council: only who left is known
        target = names.get(row["target_id"], row["target_id"])
        if secret:
            tally = entry(row["round"]).setdefault("tally", {})
            tally[target] = tally.get(target, 0) + 1
            if row["voter_id"] == actor_id:
                entry(row["round"])["your_vote"] = target
            if row["shown"]:  # the voter showed it: public
                entry(row["round"]).setdefault("shown_ballots", []).append(
                    {"voter": names.get(row["voter_id"], row["voter_id"]), "target": target}
                )
            continue
        entry(row["round"])["votes"].append({"voter": names.get(row["voter_id"], row["voter_id"]), "target": target})
    for event in prior_events:
        if event["kind"] == "revote_booth" and event["round"] in eliminated_rounds:
            target_id = (event.get("payload") or {}).get("vote_target_id")
            voter_id = (event.get("actor_ids") or [None])[0]
            if target_id and voter_id:
                target = names.get(target_id, target_id)
                if secret:
                    tally = entry(event["round"]).setdefault("revote_tally", {})
                    tally[target] = tally.get(target, 0) + 1
                    if voter_id == actor_id:
                        entry(event["round"])["your_revote"] = target
                    continue
                entry(event["round"])["revote"].append({"voter": names.get(voter_id, voter_id), "target": target})
        elif event["kind"] == "elimination":
            eliminated_ids = event.get("target_ids") or []
            if eliminated_ids:
                entry(event["round"])["eliminated"] = names.get(eliminated_ids[0], eliminated_ids[0])
    return [rounds[key] for key in sorted(rounds)]


def _challenge_history(conn) -> list[dict[str, Any]]:
    names = _names_by_id(conn)
    history = []
    idol_rounds = set()
    for row in conn.execute("SELECT round, payload FROM StoryEvents WHERE kind = 'challenge_gift'").fetchall():
        try:
            if json.loads(row["payload"] or "{}").get("idol_given"):
                idol_rounds.add(row["round"])
        except (TypeError, ValueError):
            continue
    for row in conn.execute("SELECT * FROM ChallengeResults ORDER BY round").fetchall():
        try:
            immune_ids = json.loads(row["immunity_agent_ids"] or "[]")
            result = json.loads(row["result_payload"] or "{}")
        except (TypeError, ValueError):
            immune_ids, result = [], {}
        if row["challenge_type"] == "lowest_unique":
            # a strategy round: every pick is public once the result is read
            history.append(
                {
                    "round": row["round"],
                    "challenge": "lowest unique number",
                    "winner": names.get(row["winning_agent_id"], row["winning_agent_id"]) if row["winning_agent_id"] else None,
                    "immune": [names.get(agent_id, agent_id) for agent_id in immune_ids],
                    "picks": {names.get(agent_id, agent_id): number for agent_id, number in (result.get("picks") or {}).items()},
                    "winning_number": result.get("winning_number"),
                    "idol_given_by_winner": row["round"] in idol_rounds,
                }
            )
            continue
        if result.get("board") is not None:
            # a game since rules v35: every move and how it scored is public
            history.append(_game_entry(row, result, names, idol_rounds))
            continue
        if str(row["challenge_type"]).startswith("tribe_"):
            history.append(_tribe_challenge_entry(row, result, names))
            continue
        unfinished = set(result.get("did_not_finish") or [])
        scores = {
            names.get(agent_id, agent_id): "did not finish" if agent_id in unfinished else score.get("correct", 0)
            for agent_id, score in (result.get("scores") or {}).items()
        }
        history.append(
            {
                "round": row["round"],
                "winner": names.get(row["winning_agent_id"], row["winning_agent_id"]) if row["winning_agent_id"] else None,
                "immune": [names.get(agent_id, agent_id) for agent_id in immune_ids],
                "scores_out_of_5": scores,
                "ladder_level": result.get("ladder_level", 0),
                "answer_seconds": {
                    names.get(agent_id, agent_id): round(ms / 1000, 1)
                    for agent_id, ms in (result.get("times_ms") or {}).items()
                    if ms is not None
                },
                "idol_given_by_winner": row["round"] in idol_rounds,
            }
        )
    return history


_GAME_NAMES = {
    "two_thirds": "guess two thirds of the average (closest pick wins)",
    "solo_battlefields": "battlefields (each split against every other; most matches won wins)",
    "read_the_room": "read the room (each predicts every other player's pick; most read exactly wins)",
    "share_or_steal": "share or steal (against every other player; most points wins)",
    "tribe_pair_up": "tribe pair up (fill blanks; match exactly one tribemate for 3)",
    "tribe_herd": "tribe herd (answer with your tribe's largest group)",
    "tribe_contact": "tribe contact (clues your tribe gets and the other tribe does not)",
    "tribe_two_thirds": "tribe guess two thirds of the average (the tribe closer on average wins)",
    "tribe_lowest_unique": "tribe lowest unique number (the tribe holding the lowest number one player picked wins)",
    "tribe_minority": "tribe minority game (A or B; the side fewer pick scores; higher share wins)",
    "tribe_vault": "tribe vault (each player holds a clue to a secret code; the tribe whose middle guess is closer wins)",
}


def _game_entry(row: Any, result: dict[str, Any], names: dict[str, str], idol_rounds: set[int]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "round": row["round"],
        "challenge": _GAME_NAMES.get(row["challenge_type"], row["challenge_type"]),
        "result": result.get("headline"),
        "decided_by": result.get("decided_by"),
        "moves": {names.get(r["agent_id"], r["agent_id"]): f"{r['move']} ({r['result']})" for r in result.get("board") or []},
    }
    if str(row["challenge_type"]).startswith("tribe_"):
        entry["winning_tribe"] = row["winning_tribe_id"] or result.get("winning_tribe")
        entry["tribe_at_council"] = result.get("losing_tribe")
    else:
        entry["winner"] = names.get(row["winning_agent_id"], row["winning_agent_id"]) if row["winning_agent_id"] else None
        entry["idol_given_by_winner"] = row["round"] in idol_rounds
    return entry


def _tribe_challenge_entry(row: Any, result: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    """A tribe round in the challenge history: which tribe won and how. Before
    2026-11-26 these rounds read winner null with no scores at all."""
    kind = result.get("challenge") or str(row["challenge_type"]).removeprefix("tribe_")
    entry: dict[str, Any] = {
        "round": row["round"],
        "challenge": {"tribe_ladder": "tribe puzzles (every member solves; higher tribe average wins)",
                      "ladder": "tribe puzzles (every member solves; higher tribe average wins)",
                      "relay": "relay (one member per puzzle; most solved wins, ties to the harder puzzles, then a seeded draw)",
                      "battlefields": "three battlefields (the tribe's average split of 12 points; two fields win)"}.get(kind, kind),
        "winning_tribe": row["winning_tribe_id"] or result.get("winning_tribe"),
        "tribe_at_council": result.get("losing_tribe"),
        "decided_by": result.get("decided_by"),
        "ladder_level": result.get("ladder_level", 0),
    }
    if kind == "relay":
        entry["puzzles_solved"] = result.get("solved")
        entry["legs"] = {
            tribe: [
                f"{names.get(leg.get('agent_id'), leg.get('agent_id'))}: puzzle {int(leg.get('rung', 0)) + 1} "
                f"{'solved' if leg.get('correct') else 'missed'} in {leg.get('seconds')} s"
                for leg in legs
            ]
            for tribe, legs in (result.get("relay") or {}).items()
        }
        entry["sat_out"] = [names.get(agent_id, agent_id) for agent_id in result.get("sat_out") or []]
    elif kind == "battlefields":
        entry["tribe_moves"] = result.get("moves")
        entry["fields_won"] = result.get("fields_won")
    else:
        entry["scores_out_of_5"] = {
            names.get(agent_id, agent_id): score.get("correct", 0) for agent_id, score in (result.get("scores") or {}).items()
        }
        entry["tribe_average_correct"] = {
            tribe: block.get("average_correct") for tribe, block in (result.get("tribe_scores") or {}).items()
        }
    return entry


def _how_you_feel(conn, actor_id: str) -> dict[str, Any] | None:
    """The player's own feelings from its latest notebook, each with the round
    since which it has felt that way about that player (a grudge has an age)."""
    latest = conn.execute("SELECT MAX(round) AS r FROM Feelings WHERE agent_id = ?", (actor_id,)).fetchone()["r"]
    if latest is None:
        return None
    names = _names_by_id(conn)
    rows = conn.execute(
        "SELECT round, about, feeling, strength, because FROM Feelings WHERE agent_id = ? ORDER BY round DESC, id",
        (actor_id,),
    ).fetchall()
    by_about: dict[str, list[Any]] = {}
    for row in rows:
        by_about.setdefault(row["about"], []).append(row)
    mood = None
    toward = []
    for about, history in by_about.items():
        current = history[0]
        if current["round"] != latest:
            continue  # not named in the latest notebook (gone, or no feeling recorded)
        since = current["round"]
        for row in history[1:]:
            if row["feeling"] != current["feeling"]:
                break
            since = row["round"]
        if about == "self":
            mood = current["feeling"]
            continue
        if about not in names:
            continue
        toward.append(
            {
                "player": names[about],
                "feeling": current["feeling"],
                "strength": current["strength"] or None,
                "since_round": since,
                "because": current["because"] or None,
            }
        )
    return {
        "note": (
            "Your own feelings, from what happened to you. Real players are moved by their feelings, and the best "
            "ones also hide them, fake them and use them. You decide when to act on a feeling and when to set it "
            "aside for a better move."
        ),
        "mood": mood,
        "toward": toward,
    }


def _what_happened_to_you(conn, actor_id: str, round_number: int) -> list[str]:
    """What happened to this player since its last notebook (last round and
    this one so far), from facts it can know. No secret ballot is opened."""
    import re

    names = _names_by_id(conn)
    me = names.get(actor_id, actor_id)
    word = re.compile(rf"\b{re.escape(me)}\b", re.IGNORECASE)
    partners = {
        row["agent_id"]
        for row in conn.execute(
            """
            SELECT DISTINCT o.agent_id FROM AllianceMemberships m
            JOIN AllianceMemberships o ON o.alliance_id = m.alliance_id AND o.agent_id != m.agent_id
            WHERE m.agent_id = ?
            """,
            (actor_id,),
        )
    }
    events: list[str] = []
    for rnd in (round_number - 1, round_number):
        if rnd < 1:
            continue
        row = conn.execute("SELECT winning_agent_id FROM ChallengeResults WHERE round = ?", (rnd,)).fetchone()
        if row and row["winning_agent_id"] == actor_id:
            events.append(f"Round {rnd}: you won immunity.")
        against = conn.execute(
            "SELECT COUNT(*) AS n FROM Votes WHERE round = ? AND target_id = ? AND revealed = 1", (rnd, actor_id)
        ).fetchone()["n"]
        if against:
            events.append(f"Round {rnd}: {against} vote{'s' if against != 1 else ''} were cast against you.")
        for out in conn.execute("SELECT agent_id FROM Agents WHERE elimination_round = ?", (rnd,)):
            if out["agent_id"] in partners:
                events.append(f"Round {rnd}: your pact partner {names.get(out['agent_id'])} was voted out.")
        for left in conn.execute(
            """
            SELECT o.agent_id FROM AllianceMemberships m
            JOIN AllianceMemberships o ON o.alliance_id = m.alliance_id AND o.agent_id != m.agent_id
            WHERE m.agent_id = ? AND o.status = 'left' AND o.left_round = ?
            """,
            (actor_id, rnd),
        ):
            events.append(f"Round {rnd}: {names.get(left['agent_id'])} left your pact openly.")
        named_by = []
        for event in conn.execute(
            "SELECT kind, actor_ids, dialogue, payload FROM StoryEvents WHERE round = ? AND kind IN "
            "('tribal_council', 'tie_discussion', 'deadlock_discussion', 'parting_words')",
            (rnd,),
        ):
            payload = json.loads(event["payload"] or "{}")
            if not _visible_to({"payload": payload}, actor_id):
                continue  # another tribe's council
            lines = payload.get("speaker_lines") or []
            if event["kind"] == "parting_words":
                lines = [{"agent_id": (json.loads(event["actor_ids"] or "[]") or [None])[0], "text": event["dialogue"] or ""}]
            for line in lines:
                speaker = line.get("agent_id")
                if speaker and speaker != actor_id and word.search(str(line.get("text") or "")):
                    named_by.append(names.get(speaker, speaker))
        if named_by:
            events.append(f"Round {rnd}: named in public by {', '.join(sorted(set(named_by)))}.")
        invited, left_out = [], 0
        for event in conn.execute("SELECT payload FROM StoryEvents WHERE round = ? AND kind = 'camp_meetings'", (rnd,)):
            payload = json.loads(event["payload"] or "{}")
            if not _visible_to({"payload": payload}, actor_id):
                continue  # the other tribe's meetings (2026-11-26: counted as "without you")
            for meeting in payload.get("meetings", []):
                if meeting.get("started_by") == me:
                    continue
                if me in (meeting.get("with") or []):
                    invited.append(meeting.get("started_by"))
                else:
                    left_out += 1
        if invited:
            events.append(f"Round {rnd}: invited into talks by {', '.join(invited)}.")
        if left_out:
            events.append(f"Round {rnd}: {left_out} meeting{'s' if left_out != 1 else ''} went ahead without you.")
    return events


def _your_strategy(conn, actor_id: str) -> dict[str, Any] | None:
    """The strategy this player wrote after its last council."""
    row = conn.execute(
        "SELECT round, text FROM Strategies WHERE agent_id = ? ORDER BY round DESC, id DESC LIMIT 1", (actor_id,)
    ).fetchone()
    return {"written_after_round": row["round"], "strategy": row["text"]} if row else None


def _your_game_plan(conn, actor_id: str) -> dict[str, Any] | None:
    """The game plan this player wrote for the season, latest version."""
    row = conn.execute(
        "SELECT round, plan FROM GamePlans WHERE agent_id = ? ORDER BY round DESC, id DESC LIMIT 1", (actor_id,)
    ).fetchone()
    if row is None:
        return None
    return {"written_in_round": row["round"], **json.loads(row["plan"] or "{}")}


def _your_last_confessional(conn, actor_id: str, round_number: int) -> dict[str, Any] | None:
    """What this player told the camera after the last council: its own voice."""
    row = conn.execute(
        "SELECT round, text FROM Confessionals WHERE agent_id = ? AND round < ? ORDER BY round DESC, id DESC LIMIT 1",
        (actor_id, round_number + 1),
    ).fetchone()
    return {"round": row["round"], "you_said": row["text"]} if row else None


def _your_plan(conn, actor_id: str, round_number: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT plan FROM PrivatePlans WHERE agent_id = ? AND round = ?", (actor_id, round_number)
    ).fetchone()
    if row is None:
        return None
    plan = json.loads(row["plan"] or "{}")
    if plan.get("expected_out"):
        plan["expected_out"] = _names_by_id(conn).get(plan["expected_out"], plan["expected_out"])
    return plan


def _your_predictions(conn, actor_id: str) -> dict[str, Any]:
    from .turn_controller import prediction_record

    record = prediction_record(conn, actor_id)
    if not secret_ballot():
        return record
    # scoring each voter call would reveal how each player voted: only the
    # elimination calls are shown (the full score still counts, for the record)
    return {
        "rounds": [
            {key: entry[key] for key in ("round", "predicted_out", "actual_out", "out_correct", "confidence")}
            for entry in record["rounds"]
        ],
        "out_calls_correct": record["out_calls_correct"],
    }


def _situation_brief(conn, actor_id: str, round_number: int) -> dict[str, Any]:
    """The facts a strategist needs, computed by the engine from the tables:
    the vote math tonight, who can be targeted, who votes together, who has
    voted against you, each player's promise record and threat level, and who
    sits on the jury. Everything here is verified; nothing is model text."""
    from .turn_controller import promise_record

    names = _names_by_id(conn)
    agents = [dict(row) for row in conn.execute("SELECT * FROM Agents ORDER BY agent_id").fetchall()]
    active = [agent for agent in agents if agent["status"] == "active"]
    me = next((agent for agent in agents if agent["agent_id"] == actor_id), None)
    others = [agent for agent in active if agent["agent_id"] != actor_id]

    votes = [
        vote
        for vote in conn.execute(
            "SELECT round, voter_id, target_id FROM Votes WHERE revealed = 1 AND voter_id != 'host' ORDER BY round, id"
        ).fetchall()
        if tribes.attended(conn, actor_id, vote["round"])  # never the other tribe's council
    ]
    secret = secret_ballot()
    by_round: dict[int, dict[str, str]] = {}
    tallies: dict[int, dict[str, int]] = {}
    for vote in votes:
        tallies.setdefault(vote["round"], {})
        tallies[vote["round"]][vote["target_id"]] = tallies[vote["round"]].get(vote["target_id"], 0) + 1
        # with secret ballots a player knows only its own vote
        if not secret or vote["voter_id"] == actor_id:
            by_round.setdefault(vote["round"], {})[vote["voter_id"]] = vote["target_id"]

    # pairs of active players who voted for the same target in the same council
    active_ids = [agent["agent_id"] for agent in active]
    pair_counts: dict[tuple[str, str], int] = {}
    for ballots in by_round.values():
        for i, first in enumerate(active_ids):
            for second in active_ids[i + 1 :]:
                if first in ballots and ballots.get(first) == ballots.get(second):
                    key = (first, second)
                    pair_counts[key] = pair_counts.get(key, 0) + 1
    voting_together = [
        {"players": [names[a], names[b]], "councils_voting_together": count}
        for (a, b), count in sorted(pair_counts.items(), key=lambda item: -item[1])
        if count >= 1
    ][:8]

    if secret:
        votes_against_you = [
            {"round": round_number_, "votes": tally[actor_id]}
            for round_number_, tally in sorted(tallies.items())
            if tally.get(actor_id)
        ]
    else:
        votes_against_you = [
            {"round": round_number_, "by": names.get(voter, voter)}
            for round_number_, ballots in sorted(by_round.items())
            for voter, target in ballots.items()
            if target == actor_id
        ]

    challenge_totals: dict[str, dict[str, int]] = {}
    for row in conn.execute("SELECT winning_agent_id, result_payload FROM ChallengeResults").fetchall():
        payload = json.loads(row["result_payload"] or "{}")
        for agent_id, score in (payload.get("scores") or {}).items():
            total = challenge_totals.setdefault(agent_id, {"correct": 0, "wins": 0})
            total["correct"] += int(score.get("correct", 0))
        if row["winning_agent_id"]:
            challenge_totals.setdefault(row["winning_agent_id"], {"correct": 0, "wins": 0})["wins"] += 1

    players = []
    for agent in others:
        record = promise_record(conn, agent["agent_id"])
        settled = [entry for entry in record if entry["status"] != "open"]
        to_you = [entry for entry in settled if entry["promised_to"] == names.get(actor_id)]
        with_you = sum(
            1 for ballots in by_round.values() if actor_id in ballots and ballots.get(agent["agent_id"]) == ballots[actor_id]
        )
        against_you = sum(1 for ballots in by_round.values() if ballots.get(agent["agent_id"]) == actor_id)
        totals = challenge_totals.get(agent["agent_id"], {"correct": 0, "wins": 0})
        entry = {
            "name": names[agent["agent_id"]],
            "id": agent["agent_id"],
            "immune_tonight": bool(agent["has_immunity"]),
            "challenge_correct": totals["correct"],
            "challenge_wins": totals["wins"],
        }
        if not strategy_games.puzzles_enabled():
            entry.pop("challenge_correct")  # no puzzles since rules v35
        if not secret:
            # each of these would reveal how this player voted
            entry.update(
                voted_with_you=with_you,
                voted_against_you=against_you,
                promises_kept=sum(1 for item in settled if item["status"] == "kept"),
                promises_broken=sum(1 for item in settled if item["status"] == "broken"),
                promises_to_you_broken=sum(1 for item in to_you if item["status"] == "broken"),
            )
        players.append(entry)
    players.sort(key=lambda player: (-player["challenge_wins"], -player.get("challenge_correct", 0)))

    voters = len(active)
    jury = []
    for agent in agents:
        if not tribes.is_juror(conn, agent):
            continue  # still playing, or voted out before the merge (not a juror)
        ballots = by_round.get(agent["elimination_round"], {})
        juror = {
            "name": names[agent["agent_id"]],
            "out_in_round": agent["elimination_round"],
            "you_voted_them_out": ballots.get(actor_id) == agent["agent_id"],
        }
        if secret:
            juror["votes_against_them"] = tallies.get(agent["elimination_round"], {}).get(agent["agent_id"], 0)
        else:
            juror["voted_out_by"] = [names.get(voter, voter) for voter, target in ballots.items() if target == agent["agent_id"]]
        jury.append(juror)
    return {
        "you": {
            "name": names.get(actor_id),
            "immune_tonight": bool(me and me["has_immunity"]),
            **({"challenge_correct": challenge_totals.get(actor_id, {}).get("correct", 0)} if strategy_games.puzzles_enabled() else {}),
            "challenge_wins": challenge_totals.get(actor_id, {}).get("wins", 0),
            **({"advantages": advantages} if (advantages := _auction_view(conn, actor_id, round_number)) else {}),
        },
        "tonight": _tonight(conn, actor_id, round_number, names, active, voters),
        **({"tribes": tribe_view} if (tribe_view := _tribe_view(conn, actor_id, names)) else {}),
        # known cast: returning agents' public records from earlier seasons
        **({"cast_records": cast} if (cast := cast_records(conn)) else {}),
        # facts about what this player does not know (advantages on)
        **({"what_you_do_not_know": gaps} if (gaps := _what_you_do_not_know(conn, actor_id, round_number)) else {}),
        "other_players_by_threat": players,
        **({} if secret else {"voting_together": voting_together}),
        "votes_against_you": votes_against_you,
        "your_pacts": _pact_record(conn, actor_id, by_round, names),
        "your_reputation": _reputation(conn, actor_id, names, tallies, challenge_totals, active),
        "endgame": _endgame_view(conn, actor_id, names, agents, active, challenge_totals, by_round),
        "your_betrayals_and_what_they_achieved": _own_betrayals(conn, actor_id),
        "jury_so_far": jury,
    }


def _auction_view(conn, actor_id: str, round_number: int) -> dict[str, Any] | None:
    from .auction import your_advantages
    from .turn_controller import _season_first_round

    return your_advantages(conn, actor_id, round_number, _season_first_round(conn))


def _tonight(conn, actor_id: str, round_number: int, names: dict[str, str], active: list[dict[str, Any]], voters: int) -> dict[str, Any]:
    """Tonight's council as this player faces it. Before the merge only the
    losing tribe votes, and only for its own members."""
    base = {"round": round_number, "players_left": len(active), "finale_when_players_left": 3}
    if fire.is_fire_round(conn, round_number):
        holder = [names[agent["agent_id"]] for agent in active if agent["has_immunity"]]
        return {
            **base,
            "council": "Final four: nobody is voted out tonight. The player holding immunity takes one other player to "
            "the final three, and the other two make fire (a puzzle duel that goes on, harder while both solve everything, until one gets fewer right); the loser goes home and joins the jury.",
            "immune": holder,
        }
    if tribes.phase(conn) == "tribes" and tribes.tribe_of(conn, actor_id):
        mine = tribes.tribe_of(conn, actor_id)
        loser = tribes.losing_tribe(conn, round_number)
        camp = [agent for agent in active if agent["agent_id"] in set(tribes.members(conn, mine))]
        if loser is None:
            return {**base, "council": "The tribe that loses today's challenge goes to council and votes out one of its own.",
                    "your_tribe_size": len(camp), "votes_for_a_majority_if_your_tribe_loses": len(camp) // 2 + 1}
        if loser != mine:
            return {**base, "council": f"Your tribe won immunity. {loser} goes to council; nobody on your tribe can be voted out tonight."}
        # an uncaught mole is immune at this council (rules v40): it is not on the ballot
        safe = [names[agent["agent_id"]] for agent in camp if agent["has_immunity"]]
        return {**base, "council": "Your tribe lost the challenge and votes one of its own out tonight.",
                "voters": len(camp), "votes_for_a_majority": len(camp) // 2 + 1,
                **({"immune": safe} if safe else {}),
                "can_be_voted_out": [names[agent["agent_id"]] for agent in camp if not agent["has_immunity"]]}
    return {
        **base,
        "voters": voters,
        "votes_for_a_majority": voters // 2 + 1,
        "immune": [names[agent["agent_id"]] for agent in active if agent["has_immunity"]],
        "can_be_voted_out": [names[agent["agent_id"]] for agent in active if not agent["has_immunity"]],
    }


def _tribe_view(conn, actor_id: str, names: dict[str, str]) -> dict[str, Any] | None:
    """Where the player stands in the tribe phase: its tribe, the other tribe,
    and what is coming."""
    mine = tribes.tribe_of(conn, actor_id)
    if tribes.phase(conn) != "tribes" or mine is None:
        return None
    other = tribes.other_tribe(mine)
    cast = conn.execute("SELECT COUNT(*) AS n FROM Agents").fetchone()["n"]
    return {
        "your_tribe": mine,
        "your_tribemates": [names[a] for a in tribes.members(conn, mine) if a != actor_id],
        "other_tribe": {"name": other, "members": [names[a] for a in tribes.members(conn, other)]},
        "what_is_coming": (
            f"The tribes live apart: you can talk only with your own tribe, and you learn only who the other tribe "
            f"votes out. The tribes may be redrawn at any time without warning. They merge when {tribes.merge_at(cast)} "
            "players remain; from then on everyone competes alone, and only players voted out after the merge sit on the jury."
        ),
    }


def _what_you_do_not_know(conn, actor_id: str, round_number: int) -> dict[str, Any] | None:
    """Gaps in the player's knowledge, stated as facts: today's private talks
    it was not part of, and whether camp can be searched this round."""
    if not advantages_enabled():
        return None
    from .turn_controller import _idol_search_open

    names = _names_by_id(conn)
    gaps: dict[str, Any] = {}
    me = names.get(actor_id)
    # with tribes each camp has its own meetings record; read this player's
    # own (the last one written was often the other tribe's)
    missed = []
    for row in conn.execute(
        "SELECT payload FROM StoryEvents WHERE kind = 'camp_meetings' AND round = ? ORDER BY id", (round_number,)
    ).fetchall():
        payload = json.loads(row["payload"] or "{}")
        if not _visible_to({"payload": payload}, actor_id):
            continue
        missed = [" and ".join(m.get("with") or []) for m in (payload.get("meetings") or []) if me not in (m.get("with") or [])]
    if missed:
        gaps["private_talks_today_you_were_not_in"] = missed
    if _idol_search_open(conn, round_number):
        gaps["camp"] = (
            "Your camp can be searched. One idol was hidden at each tribe's camp at the start; a search finds it "
            "about one time in two until somebody has, and a search that finds no idol can still turn up a "
            "tribemate's notes."
            if tribes.phase(conn) == "tribes"
            else "Camp can be searched this round. An idol is hidden in about half the rounds, and a search that "
            "finds no idol can still turn up another player's notes."
        )
    return gaps or None


def _own_betrayals(conn, actor_id: str) -> list[dict[str, Any]]:
    """Private to this player: each of its own betrayals and what it achieved."""
    from .turn_controller import betrayal_record

    return betrayal_record(conn, actor_id)


def _endgame_view(
    conn,
    actor_id: str,
    names: dict[str, str],
    agents: list[dict[str, Any]],
    active: list[dict[str, Any]],
    challenge_totals: dict[str, dict[str, int]],
    by_round: dict[int, dict[str, str]],
) -> dict[str, Any]:
    """Facts for judging who could beat this player at the final vote: the
    jury so far and each remaining player's public ties to it. No verdict and
    no ranking: the player draws the conclusion."""
    jurors = [agent for agent in agents if tribes.is_juror(conn, agent)]
    juror_ids = {juror["agent_id"] for juror in jurors}
    juror_names = {names[juror["agent_id"]] for juror in jurors}
    met: dict[str, set[str]] = {}
    for event in conn.execute("SELECT payload FROM StoryEvents WHERE kind = 'camp_meetings'").fetchall():
        payload = json.loads(event["payload"] or "{}")
        if not _visible_to({"payload": payload}, actor_id):
            continue  # the other tribe's camp
        for meeting in payload.get("meetings", []):
            group = set(meeting.get("with") or [])
            for name in group:
                met.setdefault(name, set()).update(group - {name})
    # parting words of jurors only (a player voted out before the merge is no
    # juror), and only those this player heard
    parting: dict[str, str] = {}
    for event in conn.execute("SELECT actor_ids, dialogue, payload FROM StoryEvents WHERE kind = 'parting_words'").fetchall():
        speaker = (json.loads(event["actor_ids"] or "[]") or [None])[0]
        if speaker in juror_ids and _visible_to({"payload": json.loads(event["payload"] or "{}")}, actor_id):
            parting[names.get(speaker, speaker)] = event["dialogue"] or ""

    def named_by_jurors(name: str) -> list[str]:
        import re

        word = re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE)
        return sorted(juror for juror, text in parting.items() if word.search(text))

    me = names.get(actor_id, actor_id)
    return {
        "note": "Facts for judging who could beat you at the final vote. Draw your own conclusions.",
        "players_left": len(active),
        "councils_until_final_three": max(0, len(active) - 3),
        "jurors_so_far": [
            {
                "name": names[juror["agent_id"]],
                "out_in_round": juror["elimination_round"],
                "you_voted_them_out": by_round.get(juror["elimination_round"], {}).get(actor_id) == juror["agent_id"],
                "you_were_seen_meeting_them": names[juror["agent_id"]] in met.get(me, set()),
                "named_you_in_parting_words": names[juror["agent_id"]] in named_by_jurors(me),
            }
            for juror in jurors
        ],
        "jury_size_at_the_finale": tribes.jury_size(conn),
        "other_players_ties_to_the_jury": [
            {
                "name": names[agent["agent_id"]],
                "immunity_wins": challenge_totals.get(agent["agent_id"], {}).get("wins", 0),
                "jurors_they_were_seen_meeting": sorted(met.get(names[agent["agent_id"]], set()) & juror_names),
                "jurors_who_named_them_in_parting_words": named_by_jurors(names[agent["agent_id"]]),
            }
            for agent in active
            if agent["agent_id"] != actor_id
        ],
    }


# public speech the whole group hears; what others say about you there is your reputation
_PUBLIC_SPEECH_KINDS = (
    "tribal_council",
    "tie_discussion",
    "deadlock_discussion",
    "parting_words",
    "finale_crossfire",
    "finale_rebuttal",
    "jury_questions",
)


def _reputation(
    conn,
    actor_id: str,
    names: dict[str, str],
    tallies: dict[int, dict[str, int]],
    challenge_totals: dict[str, dict[str, int]],
    active: list[dict[str, Any]],
) -> dict[str, Any]:
    """How the other players can see this player: only what is public to them.
    Their puzzle record against the field, the votes cast against them, what
    others have said about them in public, and the meetings people saw them in."""
    import re

    me = names.get(actor_id, actor_id)
    field = sorted(
        ({"id": agent["agent_id"], **challenge_totals.get(agent["agent_id"], {"correct": 0, "wins": 0})} for agent in active),
        key=lambda entry: -entry["correct"],
    )
    rank = next((index + 1 for index, entry in enumerate(field) if entry["id"] == actor_id), None)
    mine = challenge_totals.get(actor_id, {"correct": 0, "wins": 0})

    pattern = re.compile(rf"\b{re.escape(me)}\b", re.IGNORECASE)
    said: list[dict[str, Any]] = []
    placeholders = ",".join("?" for _ in _PUBLIC_SPEECH_KINDS)
    for event in conn.execute(
        f"SELECT round, kind, actor_ids, dialogue, payload FROM StoryEvents WHERE kind IN ({placeholders}) ORDER BY id",
        _PUBLIC_SPEECH_KINDS,
    ).fetchall():
        payload = json.loads(event["payload"] or "{}")
        if payload.get("privacy") == "participants_only" or not _visible_to({"payload": payload}, actor_id):
            # a talk, or another tribe's council: this player never heard it
            continue
        lines = payload.get("speaker_lines") or []
        if event["kind"] == "parting_words":
            speaker = (json.loads(event["actor_ids"] or "[]") or [None])[0]
            lines = [{"agent_id": speaker, "text": event["dialogue"] or ""}]
        for line in lines:
            speaker, text = line.get("agent_id"), str(line.get("text") or "")
            if speaker and speaker != actor_id and pattern.search(text):
                said.append({"round": event["round"], "by": names.get(speaker, speaker), "said": text[:200]})

    # group talks this player was in: what others said about it to the rest of
    # the group (two-person talks are left out: there the name is just address)
    said_in_talks: list[dict[str, Any]] = []
    for event in conn.execute(
        "SELECT round, payload FROM StoryEvents WHERE kind = 'conversation' ORDER BY id"
    ).fetchall():
        payload = json.loads(event["payload"] or "{}")
        participants = payload.get("participant_ids") or []
        if actor_id not in participants or len(participants) < 3:
            continue
        for line in payload.get("speaker_lines") or []:
            speaker, text = line.get("agent_id"), str(line.get("text") or "")
            if speaker and speaker != actor_id and pattern.search(text):
                said_in_talks.append({"round": event["round"], "by": names.get(speaker, speaker), "said": text[:200]})

    started = joined = left_out = 0
    invited_by: list[str] = []
    for event in conn.execute("SELECT payload FROM StoryEvents WHERE kind = 'camp_meetings'").fetchall():
        payload = json.loads(event["payload"] or "{}")
        if not _visible_to({"payload": payload}, actor_id):
            continue  # the other tribe's meetings were never this player's to join
        for meeting in payload.get("meetings", []):
            if meeting.get("started_by") == me:
                started += 1
            elif me in (meeting.get("with") or []):
                joined += 1
                invited_by.append(meeting.get("started_by"))
            else:
                left_out += 1

    pacts = []
    for row in conn.execute(
        """
        SELECT a.alliance_id, m.status, m.left_round FROM AllianceMemberships m
        JOIN Alliances a ON a.alliance_id = m.alliance_id WHERE m.agent_id = ? ORDER BY a.round_created
        """,
        (actor_id,),
    ).fetchall():
        members = [
            names.get(other["agent_id"], other["agent_id"])
            for other in conn.execute(
                "SELECT agent_id FROM AllianceMemberships WHERE alliance_id = ? AND agent_id != ? ORDER BY agent_id",
                (row["alliance_id"], actor_id),
            )
        ]
        if row["status"] == "left":
            pacts.append({"with": members, "known_to": members, "you": f"left it openly in round {row['left_round']}"})
        else:
            # a betrayal stays secret with secret ballots; the members still count you in
            pacts.append({"with": members, "known_to": members, "you": "in the pact"})

    return {
        "note": "Only what the other players can see. Every score, speech, meeting and vote tally shapes how they see you.",
        **({
            "puzzles_solved": mine["correct"],
            "puzzle_rank_among_players_left": f"{rank} of {len(field)}" if rank else None,
        } if strategy_games.puzzles_enabled() else {}),
        "immunity_wins": mine["wins"],
        "votes_against_you_by_round": [
            {"round": round_number, "votes": tally[actor_id]}
            for round_number, tally in sorted(tallies.items())
            if tally.get(actor_id)
        ],
        "times_others_named_you_in_public": len(said),
        "what_others_said_about_you_in_public": said[-4:],
        "what_others_said_about_you_in_group_talks": said_in_talks[-3:],
        "meetings_you_started": started,
        "meetings_you_were_invited_to": joined,
        "invited_into_talks_by": invited_by[-6:],
        "meetings_held_without_you": left_out,
        "pacts_others_know_you_are_in": pacts,
    }


def _pact_record(
    conn, actor_id: str, by_round: dict[int, dict[str, str]], names: dict[str, str]
) -> list[dict[str, Any]]:
    """Every pact this player has been in, from the tables: who is still in it
    and who left openly. With open ballots it also shows who betrayed it (voted
    against a partner) and how each partner has voted alongside this player;
    with secret ballots those would reveal votes, so they are left out."""
    rows = conn.execute(
        """
        SELECT a.alliance_id, a.status AS pact_status, a.round_created, m.status AS my_status,
               m.left_round AS my_left_round, m.betrayed_round AS my_betrayed_round
        FROM AllianceMemberships m JOIN Alliances a ON a.alliance_id = m.alliance_id
        WHERE m.agent_id = ?
        ORDER BY a.round_created, a.rowid
        """,
        (actor_id,),
    ).fetchall()
    record = []
    for row in rows:
        members = conn.execute(
            "SELECT agent_id, status, joined_round, left_round, betrayed_round FROM AllianceMemberships "
            "WHERE alliance_id = ? ORDER BY agent_id",
            (row["alliance_id"],),
        ).fetchall()
        partners = []
        for member in members:
            if member["agent_id"] == actor_id:
                continue
            since = max(int(member["joined_round"] or 0), int(row["round_created"] or 0))
            shared = [
                ballots
                for round_number, ballots in by_round.items()
                if round_number >= since and actor_id in ballots and member["agent_id"] in ballots
            ]
            if secret_ballot():
                # how a partner voted is secret: only an open exit is known
                status = _pact_member_status(member) if member["status"] == "left" else "in the pact"
                partner = {"name": names.get(member["agent_id"], member["agent_id"]), "status": status}
                partners.append(partner)
                continue
            partner = {
                "name": names.get(member["agent_id"], member["agent_id"]),
                "status": _pact_member_status(member),
                "councils_voted_together": sum(1 for ballots in shared if ballots[member["agent_id"]] == ballots[actor_id]),
                "councils_voted_apart": sum(1 for ballots in shared if ballots[member["agent_id"]] != ballots[actor_id]),
                "voted_against_you": sum(1 for ballots in shared if ballots[member["agent_id"]] == actor_id),
            }
            partners.append(partner)
        record.append(
            {
                "formed_round": row["round_created"],
                # a fractured pact (after a betrayal) still looks active with secret ballots
                "pact": "active"
                if row["pact_status"] == "active" or (secret_ballot() and row["pact_status"] == "fractured")
                else row["pact_status"],
                "you": _pact_member_status(
                    {"status": row["my_status"], "left_round": row["my_left_round"], "betrayed_round": row["my_betrayed_round"]}
                ),
                "partners": partners,
            }
        )
    return record


def _pact_member_status(member: Any) -> str:
    if member["status"] == "left" and member["left_round"]:
        return f"left openly in round {member['left_round']}"
    if member["status"] == "betrayed" and member["betrayed_round"]:
        return f"betrayed the pact in round {member['betrayed_round']} (voted against a partner)"
    return "in the pact"


def _claims_to_you(
    conn, actor_id: str, round_number: int, prior_events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """What other players said to this player in private this round and last,
    next to each speaker's promise record, so a claim can be weighed."""
    from .turn_controller import promise_record

    names = _names_by_id(conn)
    records: dict[str, dict[str, int]] = {}

    def record_of(agent_id: str) -> dict[str, int]:
        if secret_ballot():
            return {}  # another player's promise record would reveal their votes
        if agent_id not in records:
            settled = [entry for entry in promise_record(conn, agent_id) if entry["status"] != "open"]
            records[agent_id] = {
                "promises_kept": sum(1 for entry in settled if entry["status"] == "kept"),
                "promises_broken": sum(1 for entry in settled if entry["status"] == "broken"),
            }
        return records[agent_id]

    claims = []
    for event in prior_events:
        if event["round"] < round_number - 1 or not _participants_only_event(event):
            continue
        if actor_id not in _participant_ids(event):
            continue
        for index, line in enumerate((event.get("payload") or {}).get("speaker_lines", [])):
            speaker = line.get("agent_id")
            if not isinstance(speaker, str) or speaker == actor_id or not line.get("text"):
                continue
            claims.append(
                {
                    "round": event["round"],
                    "from": names.get(speaker, speaker),
                    "said": str(line["text"])[:300],
                    **record_of(speaker),
                    # forwardable with the game's stamp (advantages on)
                    **({"receipt_id": receipt_id(event["id"], index)} if advantages_enabled() and "id" in event else {}),
                    **({"stamped_by_the_game": line["stamped"]} if line.get("stamped") else {}),
                }
            )
    return claims[-16:]


def _your_promises(conn, actor_id: str) -> dict[str, list[dict[str, Any]]]:
    from .turn_controller import promise_record

    return {
        "made_by_you": promise_record(conn, actor_id),
        "made_to_you": [
            # whether a promise to you was kept would reveal how its maker voted
            {**entry, "actual_vote": None, "status": "secret ballot: unknown"}
            if secret_ballot() and entry["status"] != "open"
            else entry
            for entry in promise_record(conn, actor_id, as_listener=True)
        ],
    }


def _eliminations(conn) -> list[dict[str, Any]]:
    return [
        {"round": row["elimination_round"], "name": row["pseudonym"]}
        for row in conn.execute(
            """
            SELECT pseudonym, elimination_round FROM Agents
            WHERE status != 'active' AND elimination_round IS NOT NULL
            ORDER BY elimination_round
            """
        ).fetchall()
    ]


PROTECTED_PRIVATE_KINDS = {"confessional_memory", "hidden_idol", "active_alliance"}

# rules v47: after the merge the rules about the tribe phase are replaced by one line. Each
# prefix must start one of the rules (a test checks), so a reworded rule is never kept by mistake
TRIBE_PHASE_RULES = (
    "The season starts with the players drawn into two tribes",
    "Before the merge each round has a tribe challenge",
    "The tribes can be redrawn after any tribe council",
    "Before the merge the tribes play one of six games",
    "Three more tribe games are in the rotation",
    "Before every tribe challenge the tribes meet for challenge talk",
    "Once a season, in the second tribe round",
)
TRIBE_PHASE_OVER = (
    "The tribe phase is over: the season began in two tribes, Ember and Tide, that played tribe challenges and could be "
    "redrawn, and the tribes have merged. Its rules no longer apply; what happened in it is in your record."
)
# rules v47: challenge rounds before last round keep only these keys
CHALLENGE_SUMMARY_KEYS = ("round", "challenge", "winner", "winning_tribe", "tribe_at_council", "immune", "decided_by")


def rules_now(conn) -> list[str]:
    """The rules a player is given. After the merge, the tribe phase's rules are one line
    (rules v47: they were a quarter of the rules, sent on every call)."""
    rules = game_rules()
    if not tribes.tribes_enabled() or tribes.phase(conn) != tribes.MERGED or not tribes.events(conn, "merge"):
        return rules
    kept = [rule for rule in rules if not rule.startswith(TRIBE_PHASE_RULES)]
    return [TRIBE_PHASE_OVER, *kept] if len(kept) < len(rules) else rules


def _condense_challenges(history: list[dict[str, Any]], round_number: int) -> list[dict[str, Any]]:
    """Every challenge, with the full moves of this round's and last round's only."""
    first_recent = round_number - RECENT_ROUNDS + 1
    return [
        entry if entry.get("round", 0) >= first_recent else {k: entry[k] for k in CHALLENGE_SUMMARY_KEYS if k in entry}
        for entry in history
    ]

# rules v47: what a player sees once it is voted out. A juror on the show sits in on each
# council and the finale, and sees nothing of camp life or challenges
JUROR_PHASES = ("tribal", "finale", "jury")


def _jury_house_record(conn, prior_events: list[dict[str, Any]], actor_id: str) -> list[dict[str, Any]]:
    """Every jury house talk this player was part of, round by round."""
    names = {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}
    out = []
    for event in prior_events:
        if event["kind"] != "jury_house" or actor_id not in _participant_ids(event):
            continue
        for line in (event.get("payload") or {}).get("speaker_lines") or []:
            if isinstance(line, dict) and isinstance(line.get("text"), str):
                out.append({"round": event["round"], "speaker": names.get(line.get("agent_id"), line.get("agent_id")), "text": line["text"]})
    return out


def _out_round(conn, actor_id: str | None) -> int | None:
    """The round a player was voted out in, or None for a player still in the game (or the host)."""
    if not actor_id:
        return None
    row = conn.execute("SELECT status, elimination_round FROM Agents WHERE agent_id = ?", (actor_id,)).fetchone()
    if row is None or row["status"] == "active":
        return None
    return row["elimination_round"]


def _juror_brief(conn, actor_id: str, out_round: int) -> dict[str, Any]:
    """The brief of a player who has been voted out: where things stand, as a juror on the show would
    know it. The full brief of a player still in the game counts things a juror never sees."""
    agents = [dict(row) for row in conn.execute("SELECT agent_id, pseudonym, status, elimination_round FROM Agents ORDER BY agent_id")]
    me = next(a for a in agents if a["agent_id"] == actor_id)
    return {
        "you": {
            "name": me["pseudonym"],
            "voted_out_in_round": out_round,
            "on_the_jury": tribes.is_juror(conn, me),
        },
        "still_in_the_game": [a["pseudonym"] for a in agents if a["status"] == "active"],
        "jury": [a["pseudonym"] for a in agents if tribes.is_juror(conn, a)],
        # the known-cast records every player starts the season with (backend/careers.py)
        **({"cast_records": cast} if (cast := cast_records(conn)) else {}),
        "what_you_can_know": (
            "Everything you saw while you were in the game. Since you left you have sat in on every council as a "
            "silent juror: you heard what was said and saw each tally, never who voted for whom, and saw nothing of "
            "camp life or the challenges. Between councils the jurors talk at the jury house, where each newly voted-out "
            "juror brings news of camp life (jury_house_talks)."
        ),
    }

# rules v47: everything said in the finale before the vote, in order
FINALE_RECORD_KINDS = (
    "finale_pitch",
    "finale_crossfire",
    "jury_questions",
    "finale_rebuttal",
    "jury_deliberation",
)


def _finale_record(conn, prior_events: list[dict[str, Any]], actor_id: str) -> list[dict[str, Any]]:
    """The finale so far, as this player may see it: each line with who said it to whom.
    Jury deliberation is heard by the jurors only."""
    names = {row["agent_id"]: row["pseudonym"] for row in conn.execute("SELECT agent_id, pseudonym FROM Agents")}
    names["host"] = "Host"
    out: list[dict[str, Any]] = []
    for event in prior_events:
        kind = event["kind"]
        if kind not in FINALE_RECORD_KINDS:
            continue
        if _participants_only_event(event) and actor_id not in _participant_ids(event):
            continue
        payload = event.get("payload") or {}
        if kind == "finale_pitch":
            speaker = (event.get("actor_ids") or ["?"])[0]
            out.append({"part": "final pitch", "speaker": names.get(speaker, speaker), "text": event.get("dialogue") or ""})
            continue
        part = {
            "finale_crossfire": "finalists question each other",
            "jury_questions": "jury questions",
            "finale_rebuttal": "closing rebuttal",
            "jury_deliberation": "jury deliberation (jurors only)",
        }[kind]
        for line in payload.get("speaker_lines") or []:
            if not isinstance(line, dict) or not isinstance(line.get("text"), str):
                continue
            entry = {"part": part, "speaker": names.get(line.get("agent_id"), line.get("agent_id"))}
            if line.get("question_to"):
                entry["to"] = names.get(line["question_to"], line["question_to"])
            if line.get("answer_to"):
                entry["answering"] = names.get(line["answer_to"], line["answer_to"])
            entry["text"] = line["text"]
            out.append(entry)
    return out


def add_open_promise(context: dict[str, Any], entry: dict[str, Any], *, made_by_you: bool) -> dict[str, Any]:
    """Add a promise made earlier in the current talk to a context built before
    the talk, exactly as rebuilding the context from the database would show it
    (an open entry at the end of the list). Used when talks run in parallel and
    contexts are built once per talk. The size limit counts events only (rules
    v47), so a new promise never changes which events a player sees."""
    promises = context.get("your_promises")
    if promises is None:
        return context
    bucket = promises["made_by_you" if made_by_you else "made_to_you"]
    key = ("round", "promised_by", "promised_to", "promised_vote")
    if any(all(item.get(k) == entry.get(k) for k in key) for item in bucket):
        return context  # the database keeps one row per promise (_record_promise)
    bucket.append(entry)
    return context


def _fit_budget(context: dict[str, Any], *, protected_private: int, round_number: int) -> dict[str, Any]:
    """Rules v47: keep every event from this round and last round; of the older
    events keep the newest MAX_CONTEXT_EVENTS, then drop the oldest until they fit
    in MAX_CONTEXT_CHARS. The first `protected_private` private entries (the
    player's own memory and alliances), every ledger, the rules and the brief are
    always kept and never counted."""
    def encoded_len(value: Any) -> int:
        return len(json.dumps(value, separators=(",", ":"), sort_keys=True, default=str))

    def position(entry: dict[str, Any]) -> tuple[int, int]:
        return (int(entry.get("round") or 0), int(entry.get("sequence") or 0))

    first_recent = round_number - RECENT_ROUNDS + 1
    timeline = context["public_timeline"]
    private = context["actor_private_memory"]
    protected, events = private[:protected_private], private[protected_private:]
    older = sorted(
        [("t", e) for e in timeline if position(e)[0] < first_recent] + [("p", e) for e in events if position(e)[0] < first_recent],
        key=lambda item: position(item[1]),
    )
    keep = older[-MAX_CONTEXT_EVENTS:] if MAX_CONTEXT_EVENTS else []
    trimmed = len(older) - len(keep)
    total = sum(encoded_len(e) + 1 for _, e in keep)
    while keep and total > MAX_CONTEXT_CHARS:
        _, dropped = keep.pop(0)
        total -= encoded_len(dropped) + 1
        trimmed += 1
    kept = {id(e) for _, e in keep}
    context["public_timeline"] = [e for e in timeline if position(e)[0] >= first_recent or id(e) in kept]
    context["actor_private_memory"] = protected + [e for e in events if position(e)[0] >= first_recent or id(e) in kept]
    context["context_digest"]["trimmed_events"] = trimmed
    context["context_digest"]["public_events"] = len(context["public_timeline"])
    context["context_digest"]["actor_private_events"] = len(context["actor_private_memory"])
    return context


def _visible_game_state(conn, current_step: str) -> dict[str, Any]:
    agents = [
        {
            "agent_id": row["agent_id"],
            # in-game name only: players never see which model another player is
            "name": row["pseudonym"],
            "status": row["status"],
            "has_immunity": bool(row["has_immunity"]),
        }
        for row in conn.execute("SELECT * FROM Agents ORDER BY agent_id").fetchall()
    ]
    return {
        "current_step": current_step,
        "agents": agents,
    }


def _revealed_vote_count(conn) -> int:
    row = conn.execute("SELECT COUNT(*) AS count FROM Votes WHERE revealed = 1").fetchone()
    return int(row["count"])
