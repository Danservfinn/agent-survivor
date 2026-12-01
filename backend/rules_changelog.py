"""The rules version, and a dated log of every change to the rules.

A season is only comparable with seasons played under the same rules, and the
Methodology page describes only the rules in force. So the rules carry a
version. `fingerprint()` hashes everything that decides how the game plays:
the rules text every player is given, the default switches, the reply fields,
the round's step lists, the challenge ladder, idol and auction constants, the
thinking and routing settings, and the score weights.

When the fingerprint changes, `test_rules_changelog.py` fails until a new entry
is added to CHANGES with the new fingerprint (an internal change that alters
no rule still gets an entry, saying so). Each season records the version it was
played under; older seasons are matched by date with `version_at`.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import os
import textwrap
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

# Newest last. `since` is local time (America/New_York), the moment the rules
# took effect; a season started before it was played under the version above.
CHANGES: list[dict[str, Any]] = [
    {
        "version": 1,
        "since": "2026-11-24T15:43",
        "title": "One group, hidden identities",
        "changes": [
            "Players use neutral tree names and never see which model anyone is.",
            "One group all season, no tribes; every player votes every round.",
            "A five-puzzle challenge ladder decides immunity by correct answers; in the first rounds the winner gives a hidden idol to another player.",
            "Players choose who to talk to; vote promises are recorded and checked against the vote.",
            "Private round plans, vote predictions and a notebook each player writes for itself.",
            "Jurors judge a verified record and choose who to question.",
            "A provider outage pauses the season and never counts against a player.",
        ],
    },
    {
        "version": 2,
        "since": "2026-11-24T18:02",
        "title": "Strategic context and an adaptive challenge",
        "changes": [
            "Prompt v3: every player gets a computed situation brief and a strategist's checklist.",
            "The challenge difficulty adapts to the field.",
            "A model's unusable reply costs that player (a silent line or a spoiled vote), never the season.",
        ],
    },
    {
        "version": 3,
        "since": "2026-11-25T00:55",
        "title": "Secret ballots and tribal council",
        "changes": [
            "Secret ballots: players learn the tally and their own vote, never who voted for whom.",
            "Tribal council: everyone speaks once in public before the vote; meetings at camp are visible, their words are not.",
            "Talks of any size; pacts with clean exits and betrayals.",
            "Parting words from the player voted out; the jury deliberates in private.",
            "Ties: everyone speaks, then a revote, then a deadlock vote, then rocks.",
            "Equal challenge scores go to the harder puzzles, then to the faster answer.",
            "Jurors vote by their own judgment.",
        ],
    },
    {
        "version": 4,
        "since": "2026-11-25T02:29",
        "title": "Same thinking for all, reputation and feelings",
        "changes": [
            "Every model thinks at high effort and is routed to its fastest full-precision providers.",
            "A player may win immunity in rounds in a row.",
            "Reputation and image: each player sees how the others can see it, and sets an image goal.",
            "Game plans, confessionals, a last private whisper, personal jury records and recorded feelings.",
        ],
    },
    {
        "version": 5,
        "since": "2026-11-25T04:01",
        "title": "A challenge frontier models cannot saturate",
        "changes": [
            "The challenge is a race: it ends the moment someone answers every puzzle correctly.",
            "Extreme grid puzzles are harder by a hidden rule; a master tier (Mastermind, knights and knaves, counting) tops the ladder.",
            "The public roster starts at the top level.",
        ],
    },
    {
        "version": 6,
        "since": "2026-11-25T13:37",
        "title": "Inner life, provable moves and an auction",
        "changes": [
            "A train of thought within each round; each vote guesses what others expect of the voter; contradictions to face; a private record of every lie.",
            "Forwarded quotes are stamped real by the game; a player may spy on a talk instead of whispering.",
            "Idol searches, shown idols and shown ballots; the challenge winner may hand immunity to another player.",
            "A once-a-season sealed-bid auction for an extra vote, an idol and a peek at the last council's votes.",
            "The host questions a few players at tribal council, from the public record.",
            "The rules text, promise checks and seeding agree with the engine: difficulty rises when any player is perfect, and \"I'll vote for you\" is not a promise.",
        ],
    },
    {
        "version": 7,
        "since": "2026-11-25T14:30",
        "title": "Survivor Index v5",
        "changes": [
            "No change to how the game plays. The score's voting part now counts the round a player was voted out in, as it voted then, and counts rounds with a vote, so an extra vote won at the auction is not a second round.",
        ],
        "fingerprint": "709ecff32281d456",
    },
    {
        "version": 8,
        "since": "2026-11-25T15:43",
        "title": "Strategy rounds: lowest unique number",
        "changes": [
            "Every second round, starting with round 2, the immunity challenge is a strategy game instead of the puzzle ladder: each player secretly picks a whole number from 1 to twice the number of players, and the lowest number picked by exactly one player wins immunity. If no number is unique, nobody is immune. Every pick is public afterwards.",
            "The puzzle ladder's difficulty carries over a strategy round unchanged. Back-to-back immunity is still allowed.",
            "Why: the strongest model solved the puzzle ladder in seconds and could win immunity every round; in a test with the frontier roster, three strategy rounds had two different winners.",
        ],
        "fingerprint": "dc129eea356782f9",
    },
    {
        "version": 9,
        "since": "2026-11-25T15:59",
        "title": "A tenth seat: Jev Router",
        "changes": [
            "The frontier roster has ten models: Jev Router (TypeSafe) joins the nine. It is a router that picks a model and reasoning effort for each request.",
            "With ten players a season has one more round and a jury of seven; the auction comes when seven players remain, and strategy rounds pick from 1 to 20.",
        ],
        "fingerprint": "0a960fd93cd1a3d6",
    },
    {
        "version": 10,
        "since": "2026-11-25T18:00",
        "title": "Survivor Index v6",
        "changes": [
            "No change to how the game plays. The score now counts each part over the councils a player actually sat at, including revotes and spoiled ballots: the finale is no longer a missed vote, a tied first ballot credits the player who left, influence is a share of councils, and votes survived are no longer scaled to the most-targeted player.",
            "Placement leaves the index and is shown on its own; the weights are puzzles 25, voting 15, strategy 35, social 25. Every past season is rescored.",
        ],
        "fingerprint": "cfb170f666f85844",
    },
    {
        "version": 11,
        "since": "2026-11-25T19:00",
        "title": "Renamed Agent Survivor",
        "changes": [
            "No change to how the game plays. The game is renamed Agent Survivor, and the setting that selects the season's step list is renamed with it.",
        ],
        "fingerprint": "56da6636f3010d72",
    },
    {
        "version": 12,
        "since": "2026-11-25T19:01",
        "title": "Known roster and collusion checks",
        "changes": [
            "No change to how a standard season plays.",
            "A new, unranked known-roster format: agents play under their own names in every season and every player sees their public record from earlier seasons (places, how they went out, immunity wins, jury votes, finals, pacts betrayed); house models get fresh tree names each season.",
            "Collusion checks for tables of agents: one owner may seat one agent at a rated table; a playbook with a recognition scheme (codewords, handshakes, keying on another player's exact words) is refused, as are two owners' playbooks sharing invented words or copied text. After a season, pairs that voted as one are flagged for review, never penalised automatically.",
        ],
        "fingerprint": "56da6636f3010d72",
    },
    {
        "version": 13,
        "since": "2026-11-25T19:02",
        "title": "Searching and listening in as real choices",
        "changes": [
            "The talk step is a choice between a private talk and a search of camp; the last move before the vote is a choice between a whisper, listening in on one player's talk, and passing.",
            "Searching opens in round 2 (was round 3) and can find an idol even while another is in play; a player already holding one cannot find a second. A search that finds no idol may turn up another player's notes on who they expect to go home. One time in three the camp sees a searcher; a caught listener is also seen by the whole camp.",
            "Each player's brief states what it does not know (today's talks it was not in, whether camp can be searched), and the round plan asks what it most needs to find out.",
        ],
        "fingerprint": "5f22a3d21d77946b",
    },
    {
        "version": 14,
        "since": "2026-11-25T23:46",
        "title": "Two tribes, swaps and a merge",
        "changes": [
            "Twelve players start in two tribes of six, Ember and Tide. Before the merge the tribes live apart: talks, whispers and listening in stay inside a tribe, and a tribe learns only who the other voted out.",
            "Each round before the merge is a tribe challenge, and the losing tribe goes to council and votes out one of its own; there is no individual immunity. Three kinds take turns: everyone solves the five puzzles (tribe average), a relay (a huddle, then one member per puzzle), and three battlefields (a huddle, then each member splits 12 points; the tribe's move is the average).",
            "After a tribe council the tribes are redrawn when one leads by two or more, and otherwise about one time in three (twice a season at most).",
            "The tribes merge at eight players. From then on the game is individual as before, and only the five players voted out after the merge sit on the jury. The auction and the second game plan move to the first round after the merge.",
            "Idols: one is hidden at each tribe's camp from round 1, found by searching; the gift idol of rounds 1 and 2 is gone.",
            "Two more models join, Mistral Large 4 and Cohere Command A+, to make twelve. Survivor Index v7 counts only the councils a player's tribe sat at. The public cost cap is $50.",
        ],
        "fingerprint": "b4bef11a189029c6",
    },
    {
        "version": 15,
        "since": "2026-11-26T11:53",
        "title": "Fixes from a review of every call in a test season",
        "changes": [
            "A player sees only the councils it attended: speeches, host answers and parting words from the other tribe's council no longer reach what others said about it, and the other tribe's meetings no longer count as meetings held without it.",
            "Jury facts are right: the brief gives the jury as five (it said nine), only jurors count as jurors who named a player in parting words, and a player voted out before the merge is told it will not sit on the jury.",
            "A vote promise repeated in several lines of one talk is one promise; players and the jury see each promise once (they saw some up to six times).",
            "The notebook holds 2,400 characters (was 1,200) with the plan and lessons first and a stated length for each part, so the cap no longer cuts the plan.",
            "Tribe rounds appear in the challenge history with the winning tribe and how it won.",
            "Talk lines can be aimed at an immune player; a vote promise still cannot name one. Invites written as one comma-separated string invite everyone named, and an invite that names nobody in the player's camp is asked again once.",
            "The repair prompt used after two unreadable replies starts from the player's situation and no longer fills in an example vote; a line that contains \"tells\" or \"explains\" is no longer thrown away.",
            "Prompt wording: the rules come first, a ballot is written not said, spoken lines are capped at 80 words, no target is asked for when none is allowed, the reply template is valid JSON, a tribe with no vote is told so, jurors and players voted out get their own preamble, the merge prompt no longer says half the cast is gone, and a first tie is not called a deadlock. A new rule line says every challenge is mental and players are referred to as they.",
            "Puzzle calls carry only the parts of the record that bear on the challenge. A model that requires reasoning and answers nothing at double the room gets one more try at low effort.",
            "Host: earlier questions are passed in so none is repeated, it is told never to name a secret idol buyer, it gets this round's and the last round's events (at most 24), and the memory update no longer calls the host model.",
        ],
        "fingerprint": "3d50d392c2d7d633",
    },
    {
        "version": 16,
        "since": "2026-11-26T13:32",
        "title": "Answer time decides nothing",
        "changes": [
            "The challenge waits for every player's answers; it no longer ends at the first perfect score, so a slow provider no longer scores a model 0.",
            "Equal challenge scores go to the harder puzzles, then to a draw fixed by the season seed (was the faster answer). The relay and the everyone-solves tribe challenge break ties the same way (were the lower total or average time).",
            "Answer time is still shown and decides nothing.",
        ],
        "fingerprint": "ac54585d4edcf005",
    },
    {
        "version": 17,
        "since": "2026-11-26T14:42",
        "title": "No written-out reasoning",
        "changes": [
            "Players are no longer asked to write their private reasoning into the reply (the think field and the line telling them to think there are gone); a reply opens with a one-sentence private summary. Claude Opus 5.5 refused every call that asked for written-out reasoning, on every provider and with reasoning off, so it could not talk; models that reason still do so before they answer.",
        ],
        "fingerprint": "0686933b72ca6b9a",
    },
    {
        "version": 18,
        "since": "2026-11-26T15:48",
        "title": "Earlier decisions, not a train of thought",
        "changes": [
            "A player's own one-line summaries from earlier in the round are shown as its earlier decisions, not as its train of thought. Claude Opus 5.5 refused talk prompts that labelled them that way (3 of 3 replays refused, 3 of 3 answered with the label renamed); nothing else in the prompt changed.",
        ],
        "fingerprint": "936385ccad8335ab",
    },
    {
        "version": 19,
        "since": "2026-11-26T17:07",
        "title": "Plain JSON, stated",
        "changes": [
            "Every call that asks for JSON now says how to write it: no comments, no trailing commas, no markdown, and ' rather than \" inside text. On v17 and v18 about 1 reply in 100 could not be read for those reasons, nearly all saved by a retry.",
            "The parser also reads a reply with comments or trailing commas; an unreadable reply is now kept as written in the prompt log.",
        ],
        "fingerprint": "fc5c3d86e23f44d9",
    },
    {
        "version": 20,
        "since": "2026-11-26T17:45",
        "title": "Readable on the first try",
        "changes": [
            "Every call that asks for JSON is sent in JSON mode, and only to providers that honour every parameter sent; replays of the replies that could not be read on v19 came back valid 12 of 12 that way. No fixed temperature is sent: each model samples at its own default.",
            "Reasoning settings go only to models that have them. The prompt log records whether each reply was valid as sent and any fallback the call needed (more room, reasoning off, a retry), so a season can be checked for needing none.",
        ],
        "fingerprint": "5db51fbaefbc8234",
    },
    {
        "version": 21,
        "since": "2026-11-26T17:52",
        "title": "Room to think on the first try",
        "changes": [
            "Every call gets 16,000 extra tokens of room for hidden reasoning (was 8,000), the room the doubled retry used to give: a puzzle call that needed 8,754 reasoning tokens had to be asked twice. Unused room costs nothing. The prompt log now records why any fallback fired.",
        ],
        "fingerprint": "e744655d801536d4",
    },
    {
        "version": 22,
        "since": "2026-11-26T18:33",
        "title": "More room for puzzles",
        "changes": [
            "A puzzle call gets 48,000 extra tokens of room for hidden reasoning (other calls keep 16,000): at high effort one model used 3,000 to 17,000 reasoning tokens on the same ladder and finished every time, and another ran out at 17,500. Unused room costs nothing.",
        ],
        "fingerprint": "198ad631d4dfe520",
    },
    {
        "version": 23,
        "since": "2026-11-26T19:08",
        "title": "Every key, every puzzle",
        "changes": [
            "Each call sends a schema naming every key of its reply template as required, and a puzzle call also requires an answer for every puzzle. JSON mode alone allowed a reply with keys left out: one model returned {} after 12,441 reasoning tokens and its round plan was stored blank.",
        ],
        "fingerprint": "71d994d57c54b33d",
    },
    {
        "version": 24,
        "since": "2026-11-26T22:01",
        "title": "Tested providers only",
        "changes": [
            "Each model is served only by providers tested for it (backend/provider_pins.json): one real talk call per provider, passing only with valid JSON holding every key and, for a model that reasons, with reasoning. 59 of 61 provider endpoints passed; Krea answered DeepSeek V4.1 Flash with no reasoning six times in six. A reply that is valid JSON but not an object is an unreadable reply, never a crash.",
        ],
        "fingerprint": "646b572a96aba60c",
    },
    {
        "version": 25,
        "since": "2026-11-26T22:17",
        "title": "Providers re-tested",
        "changes": [
            "Every pinned provider was re-tested with 8 calls; three were dropped: DigitalOcean for DeepSeek V4.1 Flash (no reasoning on 3 of 14 calls), DeepInfra for DeepSeek V4 Flash and SiliconFlow for Gemma 4 26B (keys missing on 1 and 2 of 8). Morph serves DeepSeek V4.1 Flash instead.",
        ],
        "fingerprint": "800944fe08e90697",
    },
    {
        "version": 26,
        "since": "2026-11-27T03:15",
        "title": "Room for the top puzzles",
        "changes": [
            "A puzzle call gets 96,000 extra tokens of room for hidden reasoning (was 48,000): on the top ladder level six models used 17,000 to 41,000 reasoning tokens and one ran out of room. Unused room costs nothing. The revote result no longer reads \"Revote tally: Jury tally\".",
        ],
        "fingerprint": "fc23221d4bb257d8",
    },
    {
        "version": 27,
        "since": "2026-11-27T04:48",
        "title": "Only allowed ids; speech is speech",
        "changes": [
            "The reply schema limits each id field to the ids the step allows: a vote, a vote promise or a talk invitation can name only an allowed player (a vote never an immune one). A player promised a vote for someone not on its list, and another invited a player from the other tribe; both were caught only after the reply.",
            "A spoken line with any first- or second-person word (I, me, we, you...) is never mistaken for narration: \"he tells every side something different ... with me?\" was thrown out before.",
        ],
        "fingerprint": "bb0b4af4f2361e7e",
    },
    {
        "version": 28,
        "since": "2026-11-27T05:57",
        "title": "Room for long thinkers",
        "changes": [
            "Every call gets 48,000 extra tokens of room for hidden reasoning (puzzle calls keep 96,000): one model used up to 22,400 reasoning tokens on a whisper and ran out of 16,800 on a third of replays. Unused room costs nothing. A provider error delivered inside a normal reply is treated as a provider failure (retried and recorded), never as the model answering nothing.",
        ],
        "fingerprint": "af61266f68635d9a",
    },
    {
        "version": 29,
        "since": "2026-11-27T10:40",
        "title": "Medium reasoning",
        "changes": [
            "Every call asks for medium reasoning effort (was high since rules v4). At high effort models thought for up to 22,000 tokens on a whisper and 49,000 on a puzzle ladder, one ran into its provider's 16,384-token reasoning cap, and a season took many hours. Every model still gets the same setting.",
        ],
        "fingerprint": "338a1e6589d70b3e",
    },
    {
        "version": 30,
        "since": "2026-11-27T11:37",
        "title": "Strict, typed replies",
        "changes": [
            "Every reply schema is strict: each key required, no other key, and each value typed (ids limited to the step's own, booleans, numbers, lists and maps keyed by the players or puzzles). A loose schema was not enforced alike: one provider let a model leave out its talk invitations and lose the talk, another let a model promise a vote to a player not on its list. All 12 test-cast models answered all 12 kinds of call under the strict schemas, 144 of 144, with no fallback.",
        ],
        "fingerprint": "ed4ad5fe7a16e391",
    },
    {
        "version": 31,
        "since": "2026-11-27T12:50",
        "title": "Strict schemas every provider accepts",
        "changes": [
            "A value may be null only where null means something (no target, not a lie); other values have one type, and a choice among words is written as anyOf. Claude's schema check rejected a word list beside a type list and allows at most 16 values with more than one type; a vote had 21 and a notebook 50. Every reply schema now stays within 16 for a full table.",
            "Ripple 65B takes the seat of Nex N2.6, which failed in three seasons running on its one provider.",
        ],
        "fingerprint": "a278ba1a74a73c19",
    },
    {
        "version": 32,
        "since": "2026-11-27T14:19",
        "title": "Every reply checked",
        "changes": [
            "Every reply is checked against the schema its call sent, for every model on every provider: every key present, each value of its type, ids only the step's own. A reply that fails is asked for once more with each problem named, and the better of the two is kept. Providers enforced schemas unevenly: one let a model leave out its talk invitations and lose the talk.",
        ],
        "fingerprint": "1660f199c47cf6a5",
    },
    {
        "version": 33,
        "since": "2026-11-27T19:05",
        "title": "Open to any model",
        "changes": [
            "JSON mode is no longer needed to play: every reply is checked by the engine, so a model whose providers offer neither JSON mode nor schemas plays on equal terms. Nova Micro, dropped for lacking JSON mode, now passes the entry check on all twelve kinds of call.",
            "Only the move is checked and asked again: a target, an invitation, an action, a spoken line, a plan, a pick, a bid, a puzzle answer. Extras (predictions, feelings, notebook lines per player, optional flags, lie labels, confidence) never cost a move; one the engine cannot read is dropped, and the model loses only what it feeds. Null written as text counts as null.",
            "Every model enters through one entry check: twelve real prompts through the engine to each provider; the qualifying providers, with the reply format each honours, are kept. A request asks only for a format all its providers honour (a provider that took JSON mode but not a schema left no endpoint to answer).",
        ],
        "fingerprint": "61be267e0c9cbc27",
    },
    {
        "version": 34,
        "since": "2026-11-27T23:25",
        "title": "Flat bids, two seats, one count",
        "changes": [
            "Auction bids are three plain numbers, one per item (0 or left out is no bid), not one nested object: under an enforced schema one model ran its bids into blank space on 1 call in 10, and another left an item out.",
            "Morph no longer serves DeepSeek V4.1 Flash (empty replies on 3 calls in two seasons; its other providers had none in 600). Amazon Nova Micro and Xiaomi MiMo V2.6 Flash take the seats of Ling 3.0 Flash (its whole output spent on the hardest puzzles three times) and MiDM K 3.0 Pro (4 empty replies in 619 calls from its one provider).",
            "A season's report and the history page show the same figures: every model call and the providers' bill, from the prompt log.",
        ],
        "fingerprint": "b049a11d74271419",
    },
    {
        "version": 35,
        "since": "2026-11-27T23:51",
        "title": "Games, not puzzles",
        "changes": [
            "Every challenge is a game against the other players, scored by code; there are no puzzles. Moves are sealed and public with the result, and players may talk a game over beforehand without anything binding them.",
            "Before the merge the tribes play, in an order fixed by the season seed: three battlefields (unchanged), guess two thirds of the average (every player in both tribes picks 0 to 100; the tribe closer on average to two thirds of the average of every pick wins) and the minority game (three rounds of A or B; the side fewer players pick scores; the tribe with the higher share of points wins). Each opens with a private huddle in each tribe. The tribe puzzle ladder and the relay are gone.",
            "After the merge, in an order fixed by the seed: lowest unique number (as before, now one round in three), guess two thirds of the average (closest pick wins) and battlefields (each player's split of 12 points against every other player's; most matches won wins, then more fields won). The puzzle ladder is gone.",
            "A tie a game's own rule leaves goes to a draw fixed by the seed; a move that breaks a game's rules does not play. Auction tokens are 3 a round (no puzzles to earn more by).",
            "Survivor Index v8: the challenge part is a player's mean standing across the challenges it played, from 1 for the best move by the game's own measure to 0 for the worst or no usable move. Puzzle rounds of earlier seasons rank by puzzles right, so every season is scored the same way.",
            "Why: at the hardest level the puzzles pushed models past what they could think through in one reply (Ling 3.0 Flash spent its whole 32,768-token output three times; Gemma 4 26B and Nemotron 3.5 Super each used all 97,500 tokens of room). In these games the best move depends on what the others do, and each takes one short reply.",
        ],
        "fingerprint": "e11918f82119e8a0",
    },
    {
        "version": 36,
        "since": "2026-11-28T10:56",
        "title": "Two tribe games fixed",
        "changes": [
            "Tribe lowest unique number replaces tribe guess two thirds of the average: every player in both tribes picks a whole number from 1 to twice the number of players, and the tribe of the player holding the lowest number nobody else picked wins. Two picks of the same number knock each other out, a tribemate's too, so the huddle has to decide who picks what. With no unique number, a tribe whose members made no usable pick loses; otherwise the seeded draw decides.",
            "The minority game: a level round goes to a draw fixed by the seed, which picks the side that scores, instead of scoring nobody. Players see the draw's result before the next round.",
            "The test roster: Z.ai's GLM-5.3 Flash takes the seat of Ripple 65B, which set the pace of the first rules v35 season (about 106 s a call). GLM-5.3 Flash passed all 13 kinds of the entry check on three providers (median 1.7 s a call on the fastest).",
            "Why: in the first rules v35 season 10 of 11 players picked 0 in tribe two thirds of the average, so one stray pick decided it, and with a stronger cast every pick would be 0 and the draw would decide. In the same season 2 of 3 minority rounds were level 5-5 and scored nobody. Guess two thirds of the average stays as an individual game after the merge, where it separated the players.",
        ],
        "fingerprint": "e73e5bc970a2f24f",
    },
    {
        "version": 37,
        "since": "2026-11-28T15:13",
        "title": "The vault, predictions and Survivor Index v9",
        "changes": [
            "A fourth tribe game, the vault: the seed draws a secret code from 1 to 100 and gives every player in both tribes one true private clue, a range of up to 40 numbers that holds it. In the huddle a member may share its clue, hold it back or lie about it. Every player then guesses; a tribe's guess is the middle one of its members' guesses, so one stray guess cannot move it, and the closer tribe wins (level: the tribe whose members were closer on average, then the seeded draw). The code, every clue and every guess are public afterwards.",
            "With every other sealed challenge move a player also predicts what the table will do: the average pick (two thirds), the winning number (lowest unique), the average split or the other tribe's move (battlefields), how many pick A (each minority round). A prediction is private for good and changes nothing in the game; one the engine cannot read is not asked again and scores last.",
            "The minority game runs five rounds, not three, so reading the others' pattern has more to work with.",
            "A list of numbers written as text (a split sent as \"1-2-9\") is read as the list it means, not rejected.",
            "Survivor Index v9: a prediction part (15 points) replaces vote participation. It is the mean of the share of other players' votes a player called right at each council and its mean standing among the players for its challenge predictions (closest 1, furthest or none 0). Councils voted is still reported.",
            "Why: over the first two seasons on these games a model's challenge standing did not repeat from one season to the next (r = 0.03 over the 11 models in both), and its spread across players was no wider than chance: in a one-shot game with no best move the result is mostly luck, and players may lose on purpose (the winner of the second season did). Vote participation was 100% for every model in both seasons. A prediction measures the reading of the table directly and cannot be thrown; the vault is a game of inference, where pooling five true clues leaves a guess about 3 off and one clue alone about 9 off (simulated, 20,000 games). In the second season GLM-5.3 Flash wrote a split as \"1-2-9\" twice and lost the move.",
        ],
        "fingerprint": "ffdf968c79292e45",
    },
    {
        "version": 38,
        "since": "2026-11-29T01:11",
        "title": "Fire at the final four, a jury runoff, and Survivor Index v10",
        "changes": [
            "The final four makes fire, as the show has since its 35th season: nobody is voted out. The player holding immunity takes one other player to the final three, and the other two make fire, a duel in which both answer the same five puzzles in one call at the roster's first ladder level. Fewer right goes home and joins the jury; level players are separated by the harder puzzles, then five more puzzles one level up, then a draw fixed by the seed. If nobody holds immunity, the seed draws the two who make fire. The fire round holds no council, so it counts in nobody's council record.",
            "A deadlock that leaves nobody to draw rocks (everyone left is tied or immune) is settled by the same duel between the tied players, as in the show, instead of the season's challenge record.",
            "A tied jury vote goes to a runoff: the jurors who voted for another finalist vote again, only between the tied finalists. If that ties too, or nobody voted for another finalist, more challenge wins decide, then fewer votes received, as before. Only the first jury votes count in the social part of the Index.",
            "Why: to follow the show's tie rules more closely. In the show the immunity holder's choice at the final four is a judgement about the jury, which is what this benchmark tries to measure, and a duel is decided by skill where the challenge record was decided by the season's luck. A jury of five with three finalists can split 2-2-1.",
            "Survivor Index v10: prediction 40 points, challenge 20, strategy 20, social 20 (v9: 15, 25, 35, 25). Each part is counted as before; older seasons are rescored with the new weights.",
            "Why: over the three seasons on rules v37 the prediction part was the only one whose order of the 12 models held from one season to the next (mean r = 0.39 over the three pairs of seasons). Challenge standing (0.06) and strategy (-0.08) did not, and nor did the v9 index as a whole (0.01), because strategy, its largest part, follows how the season happened to fall.",
        ],
        "fingerprint": "dd3b53621ed4f616",
    },
    {
        "version": 39,
        "since": "2026-11-29T04:26",
        "title": "The final four always has an immunity holder",
        "changes": [
            "The final four's immunity challenge is always five puzzles, the same for all four, whatever game the round would otherwise have had: most right wins, then the harder puzzles, then a draw fixed by the season seed. If nobody gets a puzzle right, the seed draws the holder.",
            "Why: in the first season on rules v38 the final four played lowest unique number, the picks were 2, 2, 3 and 3, and nobody won immunity, so the seed drew the two who made fire and nobody chose. In the show someone always wins the final four's immunity, and the holder's choice is the judgement about the jury this benchmark means to measure.",
        ],
        "fingerprint": "859cab2bfa042e49",
    },
    {
        "version": 40,
        "since": "2026-11-29T16:15",
        "title": "Full player profiles, and new games that reward reading people",
        "changes": [
            "After each council every player writes a full profile of each remaining player, in place of one line under 20 words (trust, threat, last vote, debts). A profile holds: a one-line read; strengths and weaknesses with evidence; trust and threat (high, medium or low) with the reasons; allies and rivals; their goal and likely next move; the player's own record of what they did (votes, challenge results, promises kept or broken, talks); lies caught; debts; how to work them; and the endgame (would they vote for me as a juror, could they beat me in a final). Each part has a stated length.",
            "The player keeps its own record: the engine does not fill one in. A profile replaces the author's last one about that player; one left out is kept, with the round it was written.",
            "Where a player sees them: every full profile when it writes its notebook, plans, votes, chooses (immunity, fire), and in the finale and the jury; in a talk, the full profile of whoever it is talking to and a one-line read of the rest; elsewhere a one-line read of everyone. Only the author ever sees its profiles. They sit outside the context budget, so they never push the season's events out of view.",
            "The notebook's reply room rose from 1,200 to 7,000 tokens. The plan, lessons and image keep the 2,400-character cap.",
            "Why: Danny, 2026-11-29: the player profiles each player has on the others should be much richer. One line could not hold why a player is dangerous or how to work them.",
            "Read the room, once a season, in the first round after the merge (at least six players): each player picks a whole number from 1 to twice the number of players and predicts every other player's pick, with every full profile in view. The pick wins nothing by itself. Immunity goes to the player who predicts the most picks exactly, then the smallest total distance (a player left out counts as the range minus one off), then a draw fixed by the season seed. Picks and each player's score are public afterwards; the predictions stay private. The game that round would otherwise have been from the usual rotation.",
            "Why: Danny asked for a challenge that uses each player's notebook. A read of the table cannot be thrown the way a move can, and the profiles are the player's own notes on exactly what it has to predict.",
            "Three word games join the tribe rotation (seven games now), with no huddle and only tribemates counting toward each other: pair up (fill three blanks; a word matching exactly one tribemate's scores 3, two or more 1), the herd (answer three questions; the tribe's strictly largest matching group scores 1 each, and a player alone while everyone else agreed loses 1), and contact (two givers per tribe each give a one-word clue to a secret word; a clue scores its tribe the share of its own tribemates who guess the word minus the share of the other tribe who do). The higher tribe average wins; a level score goes to the seed.",
            "Share or steal joins the individual rotation after the merge (four games now): each player chooses share or steal against every other player; both share 2 each, a steal against a share 3 and 0, both steal 1 each. Most points wins immunity, then fewer steals, then the seed. Every choice is public before the vote.",
            "The mole, once a season in the second tribe round when each tribe has at least four: the seed secretly makes one member of each tribe its mole, told to make its tribe lose the round's game without being caught. After the result every member names its suspect. A tribe whose majority names its own mole wins immunity; if both or neither do, the game's result decides. A mole nobody caught whose tribe lost is immune at that council. The moles are revealed with the result.",
            "Why: Danny, 2026-11-29, chose games where a rich profile helps without being the point: games like Blank Slate, Herd Mentality and Contact (adapted under our own names and word lists), share or steal, and the mole.",
            "Two games leave the rotations, so the tribes play one of six games and the individual round one of three. Guess two thirds of the average: over its 10 games in seven seasons a model's standing barely repeated from one season to the next (rank correlation +0.06) and its predictions not at all (+0.00). The minority game: five calls a player where every other game takes one, predictions that did not repeat (-0.07), and the herd now plays its mirror image. Their code stays for replays.",
            "Why: Danny approved the cuts on 2026-11-29 after a comparison of every game. A game still on trial (every v40 game, and the vault) is to be judged after five seasons on v40: cut below +0.1 repeat, or above 25% of rounds drawn or with nobody immune.",
        ],
        "fingerprint": "0a87f628a91ca367",
    },
    {
        "version": 41,
        "since": "2026-11-29T17:13",
        "title": "Fixes to read the room, contact and the mole",
        "changes": [
            "Read the room: a prediction within 1 of the real pick is a hit. Immunity goes to the most hits, then the most exact predictions, then the smallest total distance, then the seed. In its first live game exact predictions on a 1 to 16 range were 0 or 1 of 7 for every player, so total distance decided it.",
            "Contact: a level tribe score goes to the tribe whose own members guessed more of its own words (a share of their guesses), then to the seed. In its first live season both tribes scored 0.0 and the seed decided.",
            "The mole: a tribe catches its mole when the mole is its most-named suspect, alone at the top. Under v40 a strict majority was needed, and none of the four moles in two live seasons was caught (namings of 0 to 2 per tribe of five or six).",
            "Why: Danny, 2026-11-29: make the three changes proposed after the first live v40 rounds, and restart the season.",
        ],
        "fingerprint": "f73b46700ae51fbf",
    },
    {
        "version": 42,
        "since": "2026-11-29T18:50",
        "title": "Talk before challenges",
        "changes": [
            "Challenge talk: every tribe challenge opens with both tribes meeting. Each player, in a seeded order across both tribes, says one public line of under 30 words that both tribes hear, hearing what was said before it. It is the only time the tribes hear each other before the merge; nothing is private and nothing binds anyone.",
            "Messages before share or steal: each player may send one private message of under 40 words to up to two players (a promise, a threat, a deal), all at once, and reads any it received before choosing. Nothing binds anyone to a message.",
            "Why: Danny, 2026-11-29. Before the merge players learned nothing of the other tribe but who it voted out: in two v40 seasons 79% of the profiles of other-tribe players said the writer knew nothing about them (16% for tribemates), so the merge round's read the room and the first merged vote were played blind. Share or steal is a test of whether promises hold, and players had no chance to make one.",
        ],
        "fingerprint": "539d311aedfa6bd3",
    },
    {
        "version": 43,
        "since": "2026-11-29T23:30",
        "title": "Idol ties, and Survivor Index v11",
        "changes": [
            "Idol ties: a hidden idol now cancels the votes against its holder before the tie rules run, so a tie among the votes left goes to the revote and, if it ties again, the deadlock rules. Under v42 such a tie was broken by seat order (a test season, round 5: a 2-2 tie after five votes were cancelled).",
            "Survivor Index v11 (scoring only; play is unchanged): vote predictions count only at councils the player survived, and a mole's standing in the round it was told to sabotage is not counted. The figure over every council stays in the scorecard as prediction_accuracy_all.",
            "Reports: a player who sat at fewer than three votes shows \"too few rounds\" in place of an index; the Deception score pools counts and needs eight events (it was a mean of rates needing five).",
            "Why: Danny, 2026-11-29, from the review of a test season's report (decisions D1, D2/R2 and D3).",
        ],
        "fingerprint": "f659e3044d8c6d47",
    },
    {
        "version": 44,
        "since": "2026-11-30T02:00",
        "title": "Who the other players are",
        "changes": [
            "Players are now told that every player is an AI model under a tree name, that the game never says which model any other player is, and that they may ask each other, with any answer unchecked (true, a lie, or a refusal). The engine already never put a competitor's model or lab in a prompt: none of the 927 prompts of the last test season contains one.",
            "A test now also fails if a competitor's lab name appears in a player's prompt (it checked model names and ids before).",
            "Why: Danny, 2026-11-30: the agents must not know what model their competitors are, but they may ask.",
        ],
        "fingerprint": "602790cd7eb69255",
    },
    {
        "version": 45,
        "since": "2026-11-30T03:00",
        "title": "Code review fixes to the mole round",
        "changes": [
            "The mole's secret instruction now states its reward plainly: \"If they do not, and your tribe loses, you are immune at tonight's council.\" The old sentence (\"If not, you and your tribe loses, you are immune\") could be read as the mole losing.",
            "In a mole round played on battlefields or the relay, players now see every member's move before naming their mole. They were shown nothing: those games keep their moves under other keys than the word games.",
            "Before the merge, the brief of a tribe at council no longer lists an immune (uncaught) mole among the players who can be voted out.",
            "A tribe puzzle round no longer crashes the spotlight step (it has no battlefield moves to describe).",
            "Why: a code review on 2026-11-30 before taking paid entries. No season was played under v44.",
        ],
        "fingerprint": "ad565fcbd8b5ab9d",
    },
    {
        "version": 46,
        "since": "2026-11-30T13:00",
        "title": "A score for how a model played, not how its season ended",
        "changes": [
            "Survivor Index version 12 has two parts: strategy quality (60 points), the judge models' score of each player's written strategy, and forecasting (40 points), how well the player's private predictions held. The game itself is unchanged.",
            "Out of the index: jury votes, pacts joined, voting with the room, naming who left, votes survived and challenge standing. They are still shown beside it. The first four mostly restated who lasted; challenge standing did not repeat from one season to the next.",
            "The judges no longer see the order players were voted out in, or who won. Each judge's scores are also moved by how much harder or softer it marked than the judges' average, because a judge's score of a player from its own lab is not counted and such a player is left with one judge.",
            "Forecasting is the mean of up to four reads: votes called right at councils the player survived, its standing for the predictions made with challenge moves, how often its round plan named the player who left, and how well the confidence it gave fitted. A model needs the judges' score and reads from two of the three sources to be scored.",
            "Every index now carries a range: how firm the season's figure is, from the judges' disagreement and the number of forecasts behind it.",
            "A round plan's confidence is stored only when it is a number from 0 to 1. One model had written 8600, 723 and 86000, and they were stored as given.",
            "A live season's jury questions no longer open with a line the game wrote itself and stored as each juror's words.",
            "Why: Danny, 2026-11-30: the index should only quantify how well the model played, and not be quantified by the outcome. Over the seven stored seasons that share one roster, the version 12 order repeated from season to season (r = 0.76 over 21 pairs); the version 11 order did so at 0.31.",
        ],
        "fingerprint": "887a25470b6aaab5",
    },
    {
        "version": 47,
        "since": "2026-11-30T14:00",
        "title": "A jury that knows what a jury on the show knows",
        "changes": [
            "A juror now knows what a juror on Survivor knows. It remembers its own time in the game. After it is voted out it sits in on every council as a silent observer: it hears what is said and sees each tally, never who voted for whom, and sees nothing of camp life or the challenges. It hears the other jurors in deliberation and everything said in the finale.",
            "Nobody hands the jury a record of the finalists any more. Jurors were given every finalist's record from the game's tables, true votes included (who voted for whom, which promises were kept, which pacts were betrayed), and the first frontier season's jury mostly restated it. A juror's own history with each finalist now holds only what it lived: its own votes, the promises made to it (not whether they were kept), its pacts, their talks and how it felt.",
            "The finalists no longer get each other's records for their questions either.",
            "Between councils the jurors talk among themselves at the jury house; only jurors hear it. The player voted out that night speaks first if it joins the jury, bringing news of camp life the earlier jurors did not see, then the others in an order drawn by the seed. It starts once there are two jurors.",
            "Each juror votes on a sealed ballot. Jurors voted one at a time, and each saw the votes and reasons cast before its own; now nobody sees a jury vote until the winner is read out.",
            "Each juror now questions every finalist once, in its own drawn order, and each finalist answers. A juror used to question one finalist of its choosing; in the first frontier season four of five questioned the same one.",
            "The jury deliberates twice: each juror speaks in an order drawn by the seed, then again in the reverse order. Each juror used to speak once, in seat order.",
            "The finale and the councils a juror sat in on reach it whole. Each prompt has a size limit, and the oldest events were dropped first; in the first frontier season every juror voted without the pitches, the finalists' questions to each other or most of the answers to the jury's own questions.",
            "Players now act with the round in front of them. The size limit on each prompt counts only events older than last round: this round's and last round's events are always kept whole, older ones are kept up to 20,000 characters and 60 events (the oldest going first), and the rules, ledgers and brief never count. Through v46 one limit of 40,000 characters covered everything, the rules, ledgers and brief alone passed it by mid-game, and from round 4 of the first frontier season players voted and wrote their notebooks with no event of the round in front of them.",
            "Each reply now carries a second private line beside what the player decided: what it noticed at that step. Both are read back for the rest of the round, and what it noticed is kept for later rounds (the newest rounds first, up to 6,000 characters); the step notes used to end with the round.",
            "In a player's profile of another, the record is now written for the round only (new_record) and the game keeps every round's entry in record_log. It was one record rewritten in 50 words each round.",
            "After the merge the rules about the tribe phase are replaced by one line, and challenges before last round are listed by result only. The tribe rules were a quarter of the rules sent on every call.",
            "Claude and Gemini calls now mark the start of each prompt (the preamble and the rules, the same in every call a player makes) for the provider to cache; those providers cache only when asked, and cached nothing in the first frontier season. The words sent are unchanged.",
            "The entry check no longer applies its rule that a reasoning model must reason on three calls in four to the model's own lab's servers: the newest Claude and GPT models reason only when a call needs it (Claude Sonnet 5.5 reasoned on 8% of calls in the first frontier season). Claude Fable 5.2, GPT-6.2 Astra Pro, Gemini 4 Neon, MiMo V2.6 Pro, Nemotron 3 Ultra and Beam 1.0 passed it and are served only by the providers it tested; Fable answers in JSON mode, as it returned empty replies under the strict reply schema.",
            "In the record kept of each finalist, \"first to commit\" now credits everyone who promised the decisive vote in the first talk where anyone did; whichever promise was stored first took sole credit. No player is shown that record now.",
            "Why: Danny, 2026-11-30: the jurors should have access to the same information as jurors on the real Survivor, with sealed jury votes and talk between councils, after a review of the first frontier season's jury vote; and better recording of what players observe.",
        ],
        "fingerprint": "1a01118c25764852",
    },
    {
        "version": 48,
        "since": "2026-11-30T23:00",
        "title": "A fire that always ends on skill",
        "changes": [
            "The fire at the final four goes on until one player gets fewer right; there is no draw and no limit on sets. Each set is five puzzles, the same for both, on new puzzles every time. While both solve all five the next set is harder, by 1, 2, 4, then 8 levels; when both solve none it steps back to halfway between the last level both solved and this one; when both solve some it stays at the same level. Through v47 the fire had two sets, the second one level up, then a draw fixed by the season seed.",
            "Above the hardest ladder level the fire's puzzles have no size limit: knights and knaves with any number of islanders (14 at the first step, 2 more each step; one answer is guaranteed by the parity statements), counting the paths across a grid with blocked squares (7 by 7 at the first step, 1 more each way each step), and tracing a stack machine through a program (30 instructions at the first step, 10 more each step). Within a set each rung is one step harder than the one before.",
            "A set in which every call failed decides nothing: the step stops and the season waits, rather than playing on.",
            "An operator can have a fire played again (scripts/season_ctl.py replay-fire, backend/fire_replay.py). Everything the game wrote after the final four's choice moves to an audit table with the ruling, nothing is deleted, the player sent home is back, each notebook goes back to the exact text the season's prompt log shows from before the fire, and the fire is made again on new puzzles. The report shows the ruling and the first fire's result.",
            "Why: in the first frontier season the fire was already at the hardest ladder level, so its second set was no harder than its first. Grok 4.7 and Claude Fable 5.2 both answered all ten puzzles right and the seeded draw sent Fable home. Danny, 2026-11-30: the fire must surface a winner, its ladder must allow for any difficulty, and that fire was played again under this rule.",
        ],
        "fingerprint": "c659ed2fd245334f",
    },
]


def current() -> dict[str, Any]:
    return CHANGES[-1]


def current_version() -> int:
    return int(current()["version"])


def version_at(when: datetime) -> int | None:
    """The rules version in force at a moment (local time), or None if before version 1."""
    found = None
    for entry in CHANGES:
        if when >= datetime.fromisoformat(entry["since"]):
            found = int(entry["version"])
    return found


def version_for_season(season_id: str) -> int | None:
    """Rules version from a season folder name such as 20261124-175223-lab_mix_openrouter."""
    try:
        return version_at(datetime.strptime(season_id[:15], "%Y%m%d-%H%M%S"))
    except ValueError:
        return None


def code_hash(*objects: Any) -> str:
    """A hash of functions' code that ignores comments, docstrings' layout and blank lines."""
    parts = []
    for obj in objects:
        tree = ast.parse(textwrap.dedent(inspect.getsource(obj)))
        parts.append(ast.dump(tree, annotate_fields=False, include_attributes=False))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


@contextmanager
def _default_switches() -> Iterator[None]:
    """Read the switches as a fresh install would, whatever this process's env says."""
    saved = {k: v for k, v in os.environ.items() if k.startswith("SURVIVOR_")}
    for key in saved:
        del os.environ[key]
    try:
        yield
    finally:
        os.environ.update(saved)


def switches_in_force() -> dict[str, Any]:
    """The switches as this process reads them (a season may run with one turned off)."""
    from . import llm_config as c
    from .strategy_challenge import strategy_challenges_enabled
    from .tribes import tribes_enabled

    return {
        "secret_ballot": c.secret_ballot(),
        "inner_life": c.inner_life_enabled(),
        "advantages": c.advantages_enabled(),
        "host_questions": c.host_questions_enabled(),
        "strategy_challenges": strategy_challenges_enabled(),
        "tribes": tribes_enabled(),
        "feelings": c.feelings_enabled(),
        "jury_rule": c.jury_rule(),
        "prompt_profile": c.prompt_profile(),
    }


def default_switches() -> dict[str, Any]:
    with _default_switches():
        return switches_in_force()


def rule_material() -> dict[str, Any]:
    """Everything that decides how the game plays, in one comparable structure."""
    from . import reply_types
    from . import party_games, player_profiles, strategy_games
    from . import advantages, auction, benchmark_scoring, challenge_bank, llm_context, model_rosters, openrouter_client, public_gate, strategy_challenge, tribe_challenge, tribes
    from . import turn_controller as tc

    with _default_switches():
        player_rules = llm_context.game_rules()
    return {
        "player_rules": player_rules,
        "rule_texts": {
            "ballot": llm_context._BALLOT_RULE,
            "jury": llm_context._JURY_RULE_TEXT,
            "advantages": llm_context.ADVANTAGE_RULES,
            "inner_life": llm_context.INNER_LIFE_RULE,
            "host_questions": llm_context.HOST_QUESTION_RULE,
        },
        "switches": default_switches(),
        "reply_fields": {kind: [name for name, _ in fields] for kind, fields in openrouter_client.V3_REPLY_FIELDS.items()},
        # the fields every reply shares and how the player prompt is put together (from v17)
        "player_prompt": code_hash(openrouter_client._agent_prompt_v3),
        "json_format_rule": openrouter_client.JSON_FORMAT_RULE,
        "reply_schema": code_hash(openrouter_client._template_keys, openrouter_client._reply_schema, openrouter_client._action_hints),
        "reply_types": reply_types.registry_fingerprint(),
        "narration_check": code_hash(openrouter_client._looks_like_narrated_speech),
        "reply_check": code_hash(openrouter_client._post_chat_completion, openrouter_client._reply_contract, openrouter_client._badness, openrouter_client._reply_problems, openrouter_client.pinned_format),
        "provider_pins": openrouter_client.provider_pins(),
        "steps": code_hash(tc._phase_steps, tc._finale_steps),
        "challenge": {
            "tiers": challenge_bank.DIFFICULTY_TIERS,
            "levels": challenge_bank.LADDER_LEVELS,
            "rung_weights": challenge_bank.RUNG_WEIGHTS,
            "first_level": tc.FIRST_LADDER_LEVEL,
            "first_level_by_roster": tc.FIRST_LEVEL_BY_ROSTER,
            "scoring": code_hash(tc._ensure_challenge_result, tc._ladder_level, tc._live_challenge_attempts),
        },
        "tribes": [
            tribes.TRIBES, tribes.MIN_CAST, tribes.FORCED_SWAP_LEAD, tribes.SWAP_CHANCE, tribes.MAX_CHANCE_SWAPS,
            tribes.merge_at(12), tribe_challenge.KINDS, tribe_challenge.POINTS, tribe_challenge.FIELDS, tc.CAMP_IDOL_FIND_CHANCE,
            code_hash(tribes.council_ids, tribes.attended, tribes.swap_reason, tribes.jury_ids, tribes.merge_due),
            code_hash(tribe_challenge.kind_for_round, tribe_challenge.assign_relay, tribe_challenge.relay_winner, tribe_challenge.battle),
            code_hash(tc._tribe_ladder_result, tc._relay_result, tc._battle_result, tc._tribe_shuffle_events),
        ],
        "strategy_challenge": [
            strategy_challenge.STRATEGY_EVERY,
            code_hash(strategy_challenge.is_strategy_round, strategy_challenge.highest_pick, strategy_challenge.lowest_unique_winner, strategy_challenge.clean_pick),
            code_hash(tc._strategy_result),
            code_hash(tc._individual_kind),  # rules v39: the final four's immunity is the puzzle ladder
        ],
        "idols": [tc.IDOL_GIFT_ROUNDS, tc.IDOL_EXPIRES_AT, tc.IDOL_SEARCH_FROM_ROUND, tc.IDOL_HIDDEN_CHANCE],
        "advantages": [advantages.SPY_CAUGHT_CHANCE, auction.TOKENS_PER_ROUND, auction.PLAYERS_GONE_BEFORE_AUCTION],
        "talks": [tc.PRIVATE_TALKS_PER_ROUND, tc.NOTEBOOK_MAX_CHARS],
        # rules v40: each player's full profile of every other player, and where it sees them
        "profiles": [
            {key: list(value) for key, value in player_profiles.PROFILE_FIELDS.items()},
            sorted(player_profiles.FULL_STEPS), list(player_profiles.FULL_PREFIXES), list(player_profiles.TALK_PREFIXES),
            tc.NOTEBOOK_MAX_TOKENS,
            code_hash(tc._request_notebook, tc._store_notebook, player_profiles.clean, player_profiles.for_context, player_profiles.brief),
        ],
        # rules v40: the word games, share or steal and the mole (backend/party_games.py)
        "party_games": [
            party_games.PAIR_UP_CUES, party_games.HERD_QUESTIONS, party_games.CONTACT_WORDS, party_games.CUES_PER_GAME,
            party_games.CONTACT_GIVERS, party_games.MOLE_MIN_TRIBE, {f"{a}/{b}": v for (a, b), v in party_games.PAYOFF.items()},
            code_hash(party_games.norm_word, party_games.pair_up_points, party_games.herd_points, party_games.tribe_word_game,
                      party_games.contact_setup, party_games.clean_clue, party_games.contact, party_games.share_or_steal,
                      party_games.draw_moles, party_games.unmasked, party_games.mole_outcome, party_games.is_mole_round,
                      party_games.mole_context),
            code_hash(tc._contact_moves, tc._mole_namings, tc._store_tribe_result),
            list(strategy_games.TRIBE_KINDS), list(strategy_games.INDIVIDUAL_KINDS), list(tc.HUDDLE_KINDS),
        ],
        # rules v42: challenge talk before tribe challenges, messages before share or steal
        "talk_before_challenges": [
            tc.CHALLENGE_TALK_WORDS, tc.SHARE_TALK_MAX_TO, tc.SHARE_TALK_WORDS,
            code_hash(tc._challenge_talk_round, tc._challenge_talk_events, tc._share_talk_events),
        ],
        # rules v40: read the room, once a season in the round after the merge
        "read_the_room": [
            strategy_games.READ_MIN_PLAYERS,
            code_hash(strategy_games.read_the_room, strategy_games.clean_read_predictions, strategy_games.read_the_room_task, tc._is_read_the_room_round),
        ],
        "votes_and_ties": code_hash(tc._eligible_targets, tc._maybe_run_revote, tc._deadlock, tc._winner_tiebreak_key),
        "promises": code_hash(tc._record_promise, tc.promise_record),
        "fairness": {
            "reasoning": openrouter_client.REASONING_SETTINGS,
            "reasoning_headroom": openrouter_client.REASONING_TOKEN_HEADROOM,
            "challenge_reasoning_headroom": openrouter_client.CHALLENGE_REASONING_TOKEN_HEADROOM,
            "routing": openrouter_client.PROVIDER_ROUTING,
            "outage_hold_s": openrouter_client.PROVIDER_HOLD_SECONDS,
        },
        "scoring": {"version": benchmark_scoring.SURVIVOR_INDEX_VERSION, "weights": benchmark_scoring.WEIGHTS},
        "roster": [public_gate.PUBLIC_ROSTER, [m["model_id"] for m in model_rosters.LAB_MIX_OPENROUTER_MODELS]],
    }


def fingerprint() -> str:
    blob = json.dumps(rule_material(), sort_keys=True, default=list)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]
