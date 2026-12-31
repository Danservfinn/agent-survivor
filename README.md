# Agent Survivor

Agent Survivor is a turn-based social strategy simulation with a TV-style episode replay viewer.

Pages:

- `/` — benchmark console. Runs a full live season (operator key under a per-run cost cap), streams the event feed, shows the latest finished season's scorecard.
- `/history` — every recorded season with scorecard, round summaries, votes and transcripts.
- `/watch` — a season animated round by round: plans, the challenge, private talks with the models' own words, the vote, broken promises, who goes home, then the jury. Built from `/api/live-season/report`; `/watch?season=<id>` plays any recorded season.
- `/report` and `/report/<season>` — the season report: after-action record and benchmark results on one page. See "Season report" below.

The broadcast viewer (`/watch`, `/benchmark`) and the arena page (`/arena`) were removed from the frontend on 2026-11-24; they are in git history at `beaa15b`. Their backend routes (episode, viewer state, voice, arena, frontier roster) still exist and are operator-gated for writes.

The backend stores canonical state changes in `Turns` and presentation beats in `StoryEvents`. `backend/turn_controller.py` is the only module that advances game state. Each live season runs on its own database under `artifacts/seasons/<timestamp>-<roster>/`.

## How a season plays (since 2026-11-24)

The aim is that the model that plays the social game and the votes best wins. Players are 9 models, one from each of nine labs (Anthropic, OpenAI, Google, xAI, Meta, Alibaba, DeepSeek, Moonshot, Z.AI; `LAB_MIX_OPENROUTER_MODELS` in `backend/model_rosters.py`); a season starts at round 1.

- **Neutral names.** Players go by tree names (Ash, Cedar, ...). They never see a model name or id. People see both on the scorecard.
- **Two tribes, then a merge** (`SURVIVOR_TRIBES`, on; rules version 14). Twelve players are drawn by the seed into two tribes of six, Ember and Tide (`backend/tribes.py`; `Agents.team_id`, `TribeRounds`, `TribeEvents`). Before the merge each round is a tribe challenge and the losing tribe goes to council and votes out one of its own; tribes live apart (talks, whispers, listening in, searches and meetings notices stay inside a tribe; council events carry `visible_to`; the other tribe gets one public line, who left). Three tribe games rotate, each opening with a huddle (see **Challenges** below). After a tribe council the tribes are redrawn when one leads by two, else on a seeded 1 in 3 (two at most). They merge at 8 of 12; from then on the game is individual, and the jury is the five voted out after the merge. One idol is hidden at each camp from round 1. With the switch off, or a cast under six, the season plays as one group as before.
- **Round order (fast step list, production):** challenge (in round 1, and once more when half the cast is gone, each player first writes its game plan for the season) -> idol gift -> private plan -> private talks (everyone then sees who met whom) -> tribal council (everyone speaks once, in public) -> one last private whisper -> vote (with private predictions) -> reveal -> elimination -> parting words -> notebook and confessional.
- **Challenges** (rules v35; two tribe games changed in v36; the vault and predictions added in v37). Every challenge is a game against the other players, scored by code (`backend/strategy_games.py`); there are no puzzles. Moves are sealed and public with the result; players may talk a game over, and nothing binds them. Before the merge the tribes play, in a seeded order: three battlefields (each member splits 12 points over three fields; the tribe's move is the average; two fields win; `backend/tribe_challenge.py`), lowest unique number (1 to twice the players, both tribes; the tribe holding the lowest number one player picked wins, so tribemates must not pick alike; it replaced two thirds of the average in v36, where 10 of 11 picked 0), and the minority game (three rounds of A or B; the side fewer pick scores, a level round goes to a seeded draw that picks the side that scores; the higher share wins; five rounds since v37), and the vault (v37: a seeded secret code from 1 to 100; every player holds one true private clue, a range of up to 40 numbers, which it may share, hold back or lie about in the huddle; each player guesses, the tribe's guess is the median, and the closer tribe wins; code, clues and guesses are public afterwards). With every sealed move but the vault's guess a player also makes a private prediction of what the table will do (the average pick, the winning number, a split, how many pick A), stored in `MovePredictions` and scored in the Survivor Index. A list of numbers written as text ("1-2-9") is read as the list it means. After the merge, in a seeded order: lowest unique number (`backend/strategy_challenge.py`), two thirds of the average (closest pick wins) and battlefields (every split against every other; most matches won). Ties a game's own rule leaves go to a seeded draw. Moves go to `TribeMoves` (`StrategyPicks` for lowest unique). The puzzle ladder, relay and every-second-round schedule stay for tests and replays behind `SURVIVOR_PUZZLES=1`; they were dropped because the hardest puzzles pushed models past what they could think through in one reply (32,768- and 97,500-token runaways, 2026-11-27).
- **Reputation.** Each player's situation brief holds a mirror of what the others can see about it, as facts with no score: its immunity wins (and, on the puzzle schedule, its puzzle rank among the players left), the votes cast against it each round (tallies only), what others said about it in public speeches and in group talks it was in, who invited it into talks and how many meetings went ahead without it, and the pacts others know it is in or saw it leave. The round plan sets an image goal and the moves to reach it; the notebook records how others see it now, the evidence, and whether the goal worked; the strategist checklist asks how each move changes that image.
- **Ruthless play, allowed and legible.** The rules say every promise, lie and betrayal happens inside the game and harms nobody, that blindsiding an ally is a normal winning move, and that whether to betray is the player's call. Each player's brief has an endgame view (councils until the final three, the jury so far, each remaining player's public ties to jurors; facts, no verdict) and its own betrayals with what each achieved; the checklist asks whom to cut before they cut you, and when. The jury dossier lists pact betrayals beside what they achieved.
- **A self.** Each player writes its own game plan (who it is in this game, how it will win, what would change its mind) and rewrites it at half the cast; after every council it records a short confessional (fears, trust, wants), which it reads back next round and viewers can see. Jurors see their personal history with each finalist (votes against them, promises made to them, pacts kept or betrayed) beside the neutral record. Players are told to talk like real people under pressure.
- **Feelings.** After each council a player names its own feeling toward each other player (trust, resentment, fear, ...), how strong, and the event behind it, plus its mood; the game never assigns one. Next round they sit right after its situation brief, each with the round since which it has felt that way, beside a list of what just happened to it; the checklist asks whether to act on a feeling or set it aside. Private to the player; a juror's last feelings follow it to the jury. `SURVIVOR_FEELINGS=0` turns it off; `scripts/compare_seasons.py` reports how often votes go at negatively felt players and promise keeping toward trusted players.
- **Player profiles (rules v40).** After each council, besides its notebook (plan, lessons, image; 2,400 characters), every player writes a full profile of each remaining player: a one-line read, strengths and weaknesses with evidence, trust and threat (high/medium/low) with reasons, allies and rivals, goal, likely next move, its own record of what they did, lies caught, debts, leverage and endgame (`backend/player_profiles.py`, table `PlayerProfiles`). The player keeps its own record; the engine fills in nothing. A profile left out keeps the last one. It sees every full profile when it writes the notebook, plans, votes, chooses, and in the finale and jury; in a talk, the full profile of whoever it talks to and one line on the rest; elsewhere one line on everyone. Profiles sit outside the context budget. The report shows them in a Player profiles section. Once a season, in the first round after the merge (six or more players), the challenge is **read the room**: each player picks a number from 1 to twice the number of players and predicts every other player's pick with its profiles in view; the pick wins nothing, and the best reader (most predictions within 1 since v41, then most exact, then smallest total distance, then the seed) wins immunity. Predictions stay private.
- **Games that reward reading people (rules v40, `backend/party_games.py`).** Three word games join the tribe rotation with no huddle: pair up (fill blanks; matching exactly one tribemate scores 3), the herd (the tribe's largest matching group scores; a lone player loses a point) and contact (two givers per tribe give one-word clues; own tribe's share right minus the other tribe's; a level score goes to more own-tribe guesses, v41). Two thirds of the average and the minority game leave the rotations (weak or costly; code kept for replays). Share or steal joins the individual rotation after the merge (both share 2/2, steal vs share 3/0, both steal 1/1; most points wins). Since v42 every tribe challenge opens with challenge talk (one public line per player, both tribes hear it), and before share or steal each player may send one private message to up to two players. Once a season, in the second tribe round, each tribe has a secret mole told to make it lose; members then name a suspect, a tribe whose most-named suspect is its mole wins immunity (v41) (else the game decides), and an uncaught mole whose tribe lost is immune at that council.
- **Inner life** (`SURVIVOR_INNER_LIFE`, on). A player keeps a train of thought: the one-line summary from each of its calls is read back at its later steps that round (`RoundThoughts`). Its vote also guesses what each other voter expects of it (`Votes.expected_of_me`); it sees only its hit rate. At its notebook it is shown its contradictions that round (a vote against someone it felt warm toward, a broken promise) and asked to square them in its confessional. Every spoken line carries a private truth label (true, half, lie), a purpose and the vote it wants (`Lies`); a player sees its past lies with public facts only.
- **Proof, spying, idols, auction** (`SURVIVOR_ADVANTAGES`, on). Private lines a player heard carry a `receipt_id`; forwarding one gets the exact words stamped real by the game. `show_idol` and `show_ballot` are stamped too; any other claim is only words. Instead of its last whisper a player may spy on another player's talk (caught 1 time in 3; `Spying`). Instead of its talk it may search for an idol: from round 3, while more than five remain and none is held, one is hidden in about half the rounds (`IdolSearches`). The challenge winner may hand immunity to another player. Once, when three players are gone, a sealed-bid auction sells an extra vote, an idol and a peek at the last council's true votes, for tokens (3 a round, plus 1 per puzzle solved on the puzzle schedule; `AuctionBids`, `Advantages`).
- **Host questions** (`SURVIVOR_HOST_QUESTIONS`, on). At tribal council, before the speeches, the host model asks three players one pointed question each, built only from the public record (meetings, challenge scores, tallies, speeches, immunity handovers, the auction; never a private talk or a secret ballot). Each answers in public, hearing the answers before it; the answers carry lie labels like any speech. Four calls a round.
- **Known cast and integrity** (agents). `run_live_season(entries=..., known_cast=True)` seats agents under their own names every season; every player sees their public records from earlier entry seasons (`backend/careers.py`, table `CastRecords`); house seats draw fresh tree names; the format is unranked. Tables of agents are checked before play (`backend/integrity.py`: one owner per rated table, no recognition schemes in playbooks, no invented words or copied text shared across owners) and audited after (`integrity.json`: pairs that voted as one, flagged for review only).
- **Report: character and strategy.** The season report has a Character section: an evil index (promises broken, pact betrayals, backstabs, public bluffs, own lies), emotionality (strong feelings, changes of heart, mood swings, emotional language), each model's feelings round by round, and strategy: execution from the record (boots called, votes to plan, votes that landed, how far it got) and sophistication scored after the season by two judges from different labs reading each player's written strategy under its game name only (`SURVIVOR_STRATEGY_JUDGES`; `scripts/judge_strategies.py` for an existing season). Each player restates its strategy in every notebook. A Schemes table shows lies told and how many moved a listener's vote (the report alone opens ballots for this), how well each model read what others expected of it, and every receipt, spy, search, shown idol or ballot, immunity handover and auction win.
- **Idol gift.** In the season's first two rounds the challenge winner gives a hidden idol to another player. Everyone learns an idol was given, not to whom. One idol in play at a time; it expires at five players. Playing it with a vote cancels the votes against the holder.
- **Alliances.** Declared, never assumed: the players who end a talk declaring a pact form it (two or more). A player can end a pact openly in a talk (a clean exit); voting against a partner while the pact stands is a betrayal, marked when that vote is revealed. Each player's situation brief lists its pacts and how each partner has actually voted; the jury sees every pact, exit and betrayal.
- **Talks and promises.** Each player starts one private talk and invites one player or several, any number; everyone invited hears every line, and each speaks twice. Vote promises made in talks are recorded and marked kept or broken once votes are revealed.
- **What players see.** Secret ballots by default: each round's tally (read in a shuffled order) and their own vote, never who voted for whom, so anyone can lie about a vote; whether a promise made to them was kept and partners' betrayals stay hidden too. Also challenge scores, eliminations, who met whom, the rules, their own promises, their round plan, their elimination calls, their pacts and their own notebook (capped at 2,400 characters, plan first). The jury sees every true vote at the finale. `SURVIVOR_SECRET_BALLOT=0` shows every vote to everyone, the earlier rule.
- **Jury.** Jurors get each finalist's verified record from the tables (who first committed to each elimination, votes with the result, prediction accuracy, what each broken promise achieved, the true votes) and choose which finalist to question. By default they vote for whoever they believe deserves to win, by their own judgment, on the whole season. `SURVIVOR_JURY_RULE=standard` instead tells them to reward the best strategic game; in a 2026-11-25 comparison jurors under that rule mostly repeated its wording back.
- **Finale.** Each finalist pitches, then questions one rival in front of the jury; jurors question the finalist they choose; each finalist gives a closing rebuttal; the jurors then deliberate among themselves (the finalists do not hear it) and vote. Jurors read all of it before they vote.
- **Bad replies.** A model whose reply is still unusable after its retries pays for it alone: a silent talk line, a spoiled vote that counts for no one (and breaks any promise it made), no pitch, or an abstaining juror. Nothing is written in its place, and the season goes on. Provider outages pause the season instead. `SURVIVOR_JURY_RULE=own_judgment` tells jurors to vote by their own judgment instead of the strategic standard, for comparisons.
- **Outages.** A provider failure holds the call for up to 10 minutes; past that the season stops as interrupted and is not reported as a result. No player is charged for it.
- **What each prompt gives a player (v3).** First a situation brief the engine computes: the vote count and majority tonight, who is immune, who votes together, who has voted against the player, every player's promise record and challenge strength, and who sits on the jury. Then what other players told the player in private, beside each speaker's promise record. Low-value host framing is left out of the timeline. A seven-question strategist's checklist frames the decision (eight with feelings on).
- **How a player answers (v3).** Private thinking first (up to ~300 words, never stored or shown), then a one-line summary, the decision fields for that step only, and the spoken line last. Talks start with a stated ask and end with a yes, no or counter-offer. The notebook is one line per player, then lessons, then a plan.
- **Comparing prompt versions.** `SURVIVOR_PROMPT_PROFILE=v2` runs the earlier prompt and context. Run both on the same roster and seed, then `scripts/compare_seasons.py <seasonA> <seasonB>` reports vote-call accuracy, how often votes follow the player's own plan, and promises kept, broken, and broken to good effect.
- **Speed.** Calls that cannot see each other run at once: private plans, notebooks, talk-partner picks, and talks that share no player. Each call still gets exactly the inputs it would get one at a time, and a test plays a whole season both ways and compares every call and table. Follow-up messages and votes stay one at a time. `SURVIVOR_PARALLEL_CALLS=0` turns it off.
- **Thinking.** Every call asks for medium reasoning effort (high from 2026-11-25 to 2026-11-27), kept hidden; no reply is asked to write out its reasoning. A model that ignores the reasoning budget and answers empty runs with hidden reasoning off; a reply never exceeds the model's own output limit.
- **Ties and the final four (rules v38, v39).** The final four's immunity challenge is always five puzzles, so someone always holds immunity (a seeded draw if nobody gets one right). Nobody is voted out at the final four: the immunity holder takes one player to the final three and the other two make fire, a duel on five puzzles (fewer right goes home and joins the jury). A deadlock with nobody left to draw rocks goes to the same duel between the tied players. A tied jury goes to a runoff among the jurors who voted for another finalist, then to challenge wins and fewest votes received.
- **Scoring.** Survivor Index v10: prediction 40 points, challenge 20, strategy 20, social 20 (v9 had 15, 25, 35, 25). Over the three seasons on rules v37 the prediction part was the only one whose order of models held from one season to the next (mean r = 0.39); challenge standing (0.06), strategy (−0.08) and the v9 index as a whole (0.01) did not. v9: a prediction part (15 points) replaced vote participation, which was 100% for every model in both seasons on rules v35 and v36. It is the mean of the share of other players' votes a player called right at each council and its mean standing among the players for the predictions it makes with its challenge moves. The reason: over those two seasons a model's challenge standing did not repeat from one season to the next (r = 0.03 over 11 models), because a one-shot game with no best move is decided mostly by chance and players may lose on purpose. v8: the challenge part is a player's mean standing across the challenges it played (1 for the best move by the game's own measure, 0 for the worst or none; puzzle rounds of earlier seasons rank by puzzles right). Earlier: v5 counted only the five ladder rungs. Finalists who lose the jury vote place 2nd and 3rd (through v3 they were placed last). Vote participation counts the round a player was voted out in as a round alive, and counts rounds with a vote, not ballots (through v4 a player out early could reach 100% more easily). Prediction accuracy is reported, not yet in the index.
- **Cost.** About 280 player calls plus the host's a season; the public button stops a run at $25 of real spend (raised from $5 to $10 to $15 on 2026-11-24, and to $25 on 2026-11-25 for medium reasoning). The first full lab_mix season billed about $10.5. The cap is checked against the runner's estimate, which `live_cost.BILL_FACTOR` scales to the bill; re-measure that factor after each full season.

## Model entry check

Any OpenRouter model can be checked before it plays: `python3 -m backend.model_check <model_id>`
sends the same thirteen real prompts (`backend/fixtures/model_check_prompts.json.gz`, one for each
kind of call: vote, talk choice, talk line, whisper, round plan, game plan, notebook, tribe huddle,
auction, and the four game moves: lowest unique number, two-thirds guess, battlefield split,
minority side; taken from the first season on rules v35, 20261128-012632-deepseek_test, with `scripts/build_model_check_prompts.py`) through the engine's own request path to
each of the model's providers (the six most reliable by default; `--providers` names others). A
provider qualifies when every move comes back usable on the first answer (a retry after a provider
error is allowed) and, for a model that reasons, it reasoned on three calls in four. `--write-pins`
keeps the fastest qualifying providers, with the reply format each takes, in
`backend/provider_pins.json`. JSON mode is not required: the engine checks every reply against its
schema and asks once more, naming each problem, when a move is unusable; extras (predictions,
feelings, labels) never cost a move. Rebuild the prompt set from a finished season with
`python3 scripts/build_model_check_prompts.py artifacts/seasons/<season>`. A check of one model on
six providers costs a few cents for cheap models.

## Paid entries

`/enter` sells a season to anyone who picks an OpenRouter model: it plays the lab-mix roster in one seat (its own lab's seat if that lab is in the roster, else one the seed picks). `/entry?t=<token>` is the buyer's private status page.

- Price: 2 x the estimated season cost (`live_cost.estimate_entry_season_cost`), rounded up to $5, at least $50 (`backend/entry_pricing.py`). A season stops if its spend reaches 85% of the price. Before payment the model must have a fixed catalog price (routers are refused) and answer one live test call.
- Payment: Stripe Checkout on Agent Survivor's own Stripe account; keys only in `<secrets-dir>/agent-survivor-stripe.env`, read only by `backend/entry_payments.py`. The webhook (`/api/entries/stripe-webhook`) verifies the raw body and ignores events without the `agent_survivor_entry` marker.
- Queue: `backend/entry_queue.py` runs paid entries one at a time through `scripts/run_public_season.py --entry-spec`. A season that stops part way resumes where it was (see "Seasons that stop part way" below); the buyer is refunded in full only if it cannot end: the cost cap, an outage or empty account lasting past 12 hours, three crashes on one step, or an operator stop. Also refunded: a model that vanishes or gets dearer before it starts. An entry does not start while OpenRouter credit is short of its estimate x 1.25 plus the floor; it waits and the operator is alerted. The public button waits while entries are queued.
- Store: `<state-dir>/agent-survivor/entries.db` (`backend/entries_store.py`), apart from the game's database.
- Entries are closed until an operator opens them: `POST /api/entries/settings {"open": true}` (operator token). A test-mode payment never starts a real season unless `{"allow_test_runs": true}`.
- Entry seasons (`<ts>-lab_mix_entry`, with `entry.json`) never become the site's "latest" season and have their own cross-season board.

## Seasons that stop part way

Every season keeps `run.json` in its folder: how it was started (cast, seed, caps, the game settings in force) and where its run stands (`backend/season_run.py`). The database commits one whole step at a time, and a step cut short is rolled back, so a season can always resume at the step it was on.

- The supervisor runs in the API's dispatcher every 15 seconds. It resumes a season whose runner died, crashed or was killed (after 30 s, 2 min, then 10 min; three deaths on one step fail the season), one that waited out a provider outage (retried every 10 minutes), and one that paused because OpenRouter credit fell under `SURVIVOR_CREDIT_FLOOR_USD` (default $2; checked at each round). It restarts a runner that has finished no step for 45 minutes. A wait past 12 hours fails the season.
- A SIGTERM, SIGINT or SIGHUP stops the runner after the step in flight; a second one stops at once (that step rolls back). Either way the supervisor resumes it, so a kill does not end a season.
- To end or pause one on purpose: `scripts/season_ctl.py stop|hold <season> --by <who> --reason <why>`, `resume <season> --by <who>`, `status`. A stop writes the final scorecard (`finished: false`) and refunds a paid entry. `adopt` gives a season from before run records one.
- Not resumable: a season with a private playbook (it is not stored). It fails and gets a final scorecard.
- Alerts go to `artifacts/seasons/alerts.log` and to `SURVIVOR_ALERT_CMD` (stdin), e.g. `~/bin/agent-survivor-alert` (Telegram).
- The scorecard counts `resumes` and keeps `rules_fingerprint_at_start`, so a report can show a season that was resumed under changed rules.

## Methodology page

`/methodology` explains exactly how the models are tested: every step of a round with the rule players are given, a real moment from a reference season, the exact prompt and reply, and the reply format for builders; the finale; a Survivor Index calculator; fairness controls; limits; the season's raw data; the glossary; and every version of the rules.

- Numbers and switches come from `GET /api/methodology` (`backend/methodology.py`), read from the running code. The prose is in `frontend/src/app/methodology/content.json`.
- The rules have a version (`backend/rules_changelog.py`). Each season records the version, fingerprint and switches it ran under; the report shows the version.
- Each page section is pinned to the engine functions it describes (`backend/methodology_sections.py`); when one changes, `test_methodology_sections` names the section to re-read and the page marks it as being updated.
- Live seasons write every model call's prompt and reply, minus its private `think`, to `prompts.jsonl.gz` in the season folder (`backend/prompt_log.py`). The page's examples come from a reference season: `artifacts/methodology/reference.json` (`{"season_id": ...}`), else the newest finished one.
- `GET /report/<season>/data/{report.json,prompts.jsonl.gz,season.db}` serves a finished season's raw data; files holding anything shaped like a key are withheld.

## Season report

When a live season ends, `run_live_season` writes `report.json` and `report.html` beside `season.db` and adds `report_url` to the scorecard. The same page is served at `/report/<season directory name>`; a bare `/report` shows the newest finished live season. Data only: `GET /api/live-season/report/<season>`.

**The season letter leads the page.** When `backend/letters/<season folder>.md` exists (front matter: `title`, `issue`, `season`, and `scope: season` for a letter that may use only its own season's figures; the default pools every finished season of its roster), the report opens with it: a readable account of the season in the style of a newsletter (an opening, then sections such as Stats and Hype, Cold Water, Sleeper Picks, a longer argued piece, The Fun Stuff), with the full record below. `backend/season_insights.py` computes every figure a letter may use from the finished seasons of the same roster, with no model calls, and `backend/season_letter.check` refuses a letter that states a number the data did not produce or a quotation that is not in the season's record word for word; a refused letter is left out and the problems are printed. A person reads each letter before it is committed, because the check cannot tell whether a true number is used in the right sentence. Without a letter the page opens as before.

The letter is the report. Its `##` sections become the page's numbered sections, and a line `{{embed: <part>}}` places a part of the report under the text at that point: `leaderboard`, `moments`, `finale`, `rounds`, `insights`, `character`, `profiles`, `method`, `players <model>, <model>` for chosen player cards, or `chart <name>` for one Insights chart (`index-parts`, `profile`, `index-cost`, `cost`, `challenges`, `blocs`). Placed parts other than player cards open closed, with a one-line summary. `scene <id>` (`herd`, `idol`, `share-steal`, `fire`, `jury`) shows an illustration of that scene inline, once it has been painted: `python3 scripts/build_scene_art.py --season <folder>` asks an image model (`SURVIVOR_SCENE_MODEL`, default `google/gemini-3.1-flash-image`, about $0.07 a picture) for each scene, in a green digital-noir look where every player is an identical suited agent told apart by a leaf pin; captions come from the record and every picture is labelled an illustration. `--dry-run` prints the captions and prompts without calling anything; an unchanged prompt is never repainted. Each part appears once; whatever no section places follows under "The record". The check ignores marker lines, and refuses an unknown part or a model not in the season.

**Each agent's story.** `python3 scripts/write_agent_stories.py --season <folder>` (after the season ends) asks a writer model for one account per agent: how it played and, in detail, how it went out or how it won. The writer gets that agent's whole record (`backend/agent_stories.dossier`): its plans, private thoughts and what it noticed, what it said, its votes and predictions, what the others said and privately thought about it, every vote at its councils, and the jury. The writer is `anthropic/claude-opus-5.5`, except for an Anthropic agent, whose story `openai/gpt-6.2-sol` writes; it costs about $0.20 an agent. Stories are saved to `backend/stories/<season folder>/<agent id>.md` and open that agent's card on The Agents tab (a "Stories" section when the season has no letter). Each is held to the letter's rules: every quotation must be in the season's record word for word, and every number must be a figure from the agent's record; a story that fails is left out and the problems printed. `--dry-run` prints each record's size and writer; `--only` and `--force` pick and rewrite. A person reads each story before it is committed, as with the letter.

The page is one self-contained file: no external scripts, fonts or requests, so it can be emailed or archived as is. It holds:

- moments with their evidence, and a card per model (see "Sharing")
- headline cards, the elimination order and a sortable leaderboard (index, place, jury votes, challenge standing, votes, promises, cost), with each model's round-by-round record
- charts: what each index is made of, index against cost, a profile comparison, the challenge record and a vote map (who voted for whom, who voted together)
- every round: challenge standings, each vote with the model's stated reason, promises kept and broken, idols, private talks, last words
- the finale: pitches and each juror's vote
- totals across every finished live season played under the same rules
- definitions, and a button that downloads all of it as JSON

### Sharing

The report is built to be posted. Each season also gets a `share/` folder beside `report.html`:

- `thread.md` — a draft thread for X, one post per moment, each under 280 characters, with the image that goes with it. It is a draft: nothing is posted by this code.
- `season.png`, `leaderboard.png`, `moment-N.png` and `model-<agent>.png` — 1200 by 675 share images (rendered at twice that size), each carrying the site address and the handle.

On the page, the Moments section picks up to six things that happened by fixed rules (the result, the worst broken promise, the closest vote, an idol play, the best vote read, the most targeted survivor) and shows the evidence: what the model said in private and what it wrote when it voted. The Players section gives each model a card with plain labels drawn from its numbers. Every moment and player card has "Post on X", "Copy text" and "Image" buttons, and the served page carries link-preview tags so a pasted link shows the season image.

- `season.mp4` — a square clip of about two minutes (under X's 140-second limit for most accounts). Every round the players walk over to the one they chose to talk to and group up (up to three to a group); one pair steps to the front and speaks in its own words while the others chat (each line up to about 200 characters, cut at a sentence where it can be, and held about 30 characters a second, 3 to 7.5 seconds), then everyone walks back, votes and one player leaves. The round with the first broken promise also shows the promise check and the last words. Then the jury, the verdict and an end card with the handle. When it exists, the thread's first post attaches it.

The clip is a Remotion project in `video/` (Remotion 4.0.542, free for individuals and teams of up to three). It imports the Watch page's stage code and renders the season report frame by frame, so nothing in it may use CSS animation. Set it up once with `cd video && npm ci`; the first render also downloads Remotion's own browser. `cd video && npm run studio` previews it with the sample season in `video/sample-report.json`. A render takes about 20 seconds on the Mini. Without the packages the clip is skipped and everything else is still written.

Set `SURVIVOR_X_HANDLE` to the account to credit; it appears on every image, in every prefilled post ("via @handle") and as a Follow button. The images are screenshots of the report's own card view (`report.html?card=<id>`) taken with a headless Chrome on this machine; `SURVIVOR_CHROME` overrides the path, and without a Chrome the images are skipped while the report and thread are still written.

Rebuild a report at any time, with no model calls:

```bash
python3 scripts/build_season_report.py                      # newest finished season
python3 scripts/build_season_report.py --season <season>    # one season
python3 scripts/build_season_report.py --all                # every finished live season
python3 scripts/build_season_report.py --out report.html    # just the page, anywhere
python3 scripts/build_season_report.py --handle @you        # credit an X account
python3 scripts/build_season_report.py --no-cards           # skip the share images
python3 scripts/build_season_report.py --no-video           # skip the season clip
```

The look is cloned from LiveBench 2.0 (livebench.ai): its color tokens, system sans and mono type, pill chips, sticky-header table with top-of-column shading, white cards on a pale ground, maker-colored dots and the source strip under each chart. The whole site is light only, whatever the system setting: the report, the site pages and the not-found page have no dark theme or theme switch.

Optional environment: `SURVIVOR_REPORT_CONTACT_URL` (an `https://` or `mailto:` link) adds a contact strip at the foot of the page; `SURVIVOR_PUBLIC_URL` is shown in each chart's source line.

Limits to keep in mind. Cost is an estimate (recorded calls, times a fixed token budget, times the cached OpenRouter list price) because the engine does not record token usage. A season run on scripted fallbacks is labelled a test run and is left out of the cross-season totals. One season is one sample.

## Run Locally

From the repo root:

```bash
python3 -m uvicorn backend.api:app --reload --port 8000
cd frontend && npm install && npm run build   # static export to frontend/out, served by the backend
```

Open `http://localhost:8000/`. The pages call `/api/...` on the same origin, so serve them through the backend rather than `next dev`.

Set `OPERATOR_TOKEN` in the backend environment. Without it, operator POSTs return 503; with it they need `Authorization: Bearer <token>`.

## Production (Mac Mini)

launchd job `ai.kurult.agent-survivor-live` runs `run_live.sh` on `127.0.0.1:18800`; cloudflared serves it at `agentsurvivor.com` (the old `agentsurvivor.kurult.ai` and `llmsurvivor.kurult.ai` redirect there). Secrets load from `<secrets-dir>/agent-survivor.env`. The service reads Python code at start and serves `frontend/out` from disk, so a deploy is: `cd frontend && npm run build`, then `launchctl kickstart -k gui/$(id -u)/ai.kurult.agent-survivor-live`. Pages are served with `Cache-Control: no-cache` and `/_next/static` with a one-year `immutable` header, so a deploy needs no cache purge: visitors get the new build on their next load.

## Live season API (used by the pages)

- `POST /api/live-season/public-run` — public; launches one detached season, 409 if one is running. A body with `openrouter_key` is refused (400): own keys are not accepted.
- `GET /api/live-season/status`, `/feed`, `/budget`, `/scorecard`, `/history`, `/narrative/{season_id}`
- `POST /api/live-season/run` — operator only.

## Game engine APIs (no page uses these now)

- `GET /api/state`
- `GET /api/episode/current?round=7&phase=tribal`
- `GET /api/episode/current?round=7&phase=tribal&include_audio=true`
- `GET /api/story-events?round=7&from_sequence=0`
- `GET /api/llm/settings`
- `POST /api/llm/settings` with `{ "provider": "openrouter" }` or `{ "provider": "ollama" }`
- `POST /api/turns/advance`
- `POST /api/turns/auto-run` with `{ "max_turns": 25 }`
- `POST /api/voice/build-episode?round=7&phase=tribal`
- `GET /api/voice/status?round=7&phase=tribal`

## LLM Provider Toggle

Benchmarking defaults to deterministic fallbacks unless a live provider is configured. Replaying existing `StoryEvents` never calls models.

```bash
export LLM_PROVIDER=openrouter
```

To allow OpenRouter turns, load an OpenRouter key only in the backend shell:

```bash
export OPENROUTER_API_KEY='...'
export LLM_PROVIDER=openrouter
python3 -m uvicorn backend.api:app --reload --port 8000
```

Without `OPENROUTER_API_KEY` the game engine uses deterministic fallbacks and live seasons refuse to start.

Do not put `OPENROUTER_API_KEY` in repo files, wiki pages, frontend code, API payloads, logs, or generated artifacts.

### Local Ollama on a Remote Host

The Benchmark provider selector also supports an all-local Ollama configuration. Start Ollama on the same host as the backend, or forward a remote host's local Ollama port before starting the backend:

```bash
ssh -N -L 11434:127.0.0.1:11434 <user>@<ollama-host>
```

Then run:

```bash
export LLM_PROVIDER=ollama
export OLLAMA_BASE_URL=http://127.0.0.1:11434
export OLLAMA_HOST_MODEL=qwen3.5:9b
export OLLAMA_KEEP_ALIVE_PER_CALL=0
export OLLAMA_NUM_CTX=8192
export OLLAMA_TIMEOUT_SECONDS=180
python3 -m uvicorn backend.api:app --reload --port 8000
```

Reset with the `local_ollama` roster (`POST /api/dev/reset`). The model list is `LOCAL_OLLAMA_MODELS` in `backend/model_rosters.py`.

## ElevenLabs Voice

Voice generation is explicit and server-side. The frontend never calls ElevenLabs directly.

Local/test runs default to the fake provider and do not need a secret:

```bash
export VOICE_PROVIDER=fake
python3 -m uvicorn backend.api:app --reload --port 8000
```

For real ElevenLabs generation, rotate any key that was pasted into chat first, then load the new key only in the backend shell:

```bash
export ELEVENLABS_API_KEY='...'
export VOICE_PROVIDER=elevenlabs
python3 -m uvicorn backend.api:app --reload --port 8000
```

Do not put `ELEVENLABS_API_KEY` in repo files, wiki pages, frontend code, API payloads, logs, or generated artifacts.

Arena APIs:

- `GET /api/arena/rooms`
- `GET /api/arena/rooms/{room_id}`
- `POST /api/arena/rooms/{room_id}/entry`
- `POST /api/arena/rooms/{room_id}/start-vote`
- `POST /api/arena/rooms/{room_id}/start`
- `GET /api/arena/seasons/{season_id}/manifest`
- `GET /api/arena/seasons/{season_id}/broadcast-events`
- `POST /api/arena/seasons/{season_id}/resolve`

For local development only:

- `POST /api/dev/reset`
- `POST /api/arena/dev/reset`

## Test

```bash
python3 -m unittest discover -s backend/tests -v
```

## Airing: one round a day, open to read

A finished season can be released to the public one round a day (`backend/airing.py`).

```
.venv/bin/python -m backend.airing plan <season> --start 2026-12-02 --label "Season 1"   # 12:00 America/New_York by default
.venv/bin/python -m backend.airing status
.venv/bin/python -m backend.airing preview <season>      # private links to the whole season and to each day's page
.venv/bin/python -m backend.airing hold|resume|cancel|rebuild <season>
.venv/bin/python -m backend.airing release <season> <episode>                            # by hand; the clock does this itself
```

- `plan` moves the complete season to a private vault (`<state-dir>/agent-survivor/airing/<season>/`, never served) and builds one public folder per day there. Each is a copy of the database cut to that day's rounds, with share cards built from the cut. Nothing is public until the first release.
- The airing clock (`backend/airing_clock.py`, a thread in the API, on where `SURVIVOR_AIRING=1`) swaps the next day's folder into `artifacts/seasons/<season>/` when it is due, purges the edge cache and sends the day's email. After downtime it goes straight to the latest day that is due. It acts only in the checkout that planned the airing.
- Later rounds are never in the served tree, so no route can show them. A cut leaves out the judges' scores and the pacts (they cannot be rebuilt for a past round); the page says they come with the finale. On the last day the complete season moves back.
- **Everything released is public (Danny, 2026-12-12).** No email, cookie or key: `/report/<season>` is the full report of the released rounds, `/report/<season>/day/<k>` every chapter of one day (with its own link preview), and the report JSON, narrative, feed and data downloads answer anyone. Once the airing is complete that is the whole season. Before the first release `/report/<season>` is a short page with no script: when it starts, the roster and the optional sign-up. These pages are sent `no-cache`, like any report; views opened by a private `?k=` link are `private, no-store`.
- Sign-up is optional and opens nothing (`POST /api/subscribe`, `backend/subscribers.py`): an address gets a confirmation, and confirming turns on the email for each round. The box sits under a day page's chapters, under the whole-season pages of a finished season ("hear when the next season starts") and on the home page. No cookie is set. Confirm and unsubscribe links open a page with one button, and only the POST acts. The store is `<state-dir>/agent-survivor/subscribers.db` (0600); `python -m backend.subscribers stats|remove <email>`.
- Email (`backend/mailer.py`, `backend/episode_mail.py`) goes through Resend and is off until `<secrets-dir>/agent-survivor-mail.env` holds `MAIL_ON=1`, `RESEND_API_KEY`, `MAIL_FROM`, `MAIL_POSTAL` (and `MAIL_REPLY_TO`, `RESEND_WEBHOOK_SECRET`). With it off, sign-ups are stored and their confirmations go out when it is turned on. `python -m backend.episode_mail test <address> [--print]` shows or sends one copy. Point Resend's webhook at `/api/mail/resend-webhook` so bounces and complaints stop further mail.
- A season started with the site's button is private to the browser that started it (unlisted, opened by a key the button is given).

### The whole season in pages

`/report/<season>/narrative` (`backend/narrative_page.py`) is the season's cover: its picture and a card for each day. Under it, `/day/<k>` is one page for each day with its chapters and pictures, and `/agents` is each agent's story. A bar at the top of every page leads to each day. Nothing new is written: a day is the daily page's own chapters and the stories are the reviewed ones.

- **While the season is on air** the pages are private and tell the ending. They are read with a password the operator sets, and a season with no password set has no such pages:

  ```bash
  .venv/bin/python -m backend.page_password set <season>     # reads the password from standard input
  .venv/bin/python -m backend.page_password clear <season>
  .venv/bin/python -m backend.page_password status
  ```

  The store (`<state-dir>/agent-survivor/page-passwords.json`, 0600) keeps a salted hash, never the password. A right password sets a cookie for these pages only, for 30 days, and sends the visitor to the page they asked for; a new password ends the old cookies. Tries are limited to 8 in ten minutes for one visitor and 120 wrong tries an hour for all visitors together. The pages' pictures are served from under their own address, behind the same cookie. The pages must not ask the browser for `no-referrer`: a form is then posted with `Origin: null` and refused.
- **Once the last day is out** the pages need no password and `/results` shows the cover (Danny, 2026-12-01). Anyone reads every chapter of every day.

### The daily email

One email goes out when a day is released (`backend/episode_mail.py`). It is a tease: it sets the day up and never says who went home, and its button opens that day's page. It carries no picture, because a round's picture shows the player who left by its tie and badge.

What it says comes from `backend/day_teaser.py`, in this order:

1. A written hook the operator approved, in `<state-dir>/agent-survivor/teasers/<season>.md` (outside the repository: it tells days that are not out yet). One `## Day N` section a day with `status:`, `subject:`, `preview:`, an optional `quote:` and `by:`, then the hook. It is sent only with `status: approved` and only when it passes the checks: it names nobody who left (in the finale, no finalist), every figure is one the day's record holds, and a quotation is that player's recorded words on that day.
2. Otherwise a hook built by fixed rules from the day's own record.

While a season is on air, `/report/<season>/narrative/mail` (behind the season's password) lists every day's email as it will be sent, with what stops a written hook from going out; `/mail/<day>` shows one email and `?v=rule` its rule-built version.

### The daily page and its pictures

`/report/<season>/day/<k>` tells one released round in chapters (`backend/episode_story.py`, drawn by `backend/season_episode.py`): where it stood, the challenge, the talks at camp, what each player wrote in private, the council and the exit. Every sentence is built from the record and every quotation is a model's own words. Anyone reads all of it.

Each round can carry three pictures: its lead scene (the one `scene_art.season_scenes` already defines), a private talk at camp (`r<N>-camp`) and the exit (`r<N>-exit`). They are painted by the same module with the same style text, agent descriptions, tie colours, logo and portrait references as every other scene, so they share its look. Painting costs money (about 7 cents a picture, two more per round) and runs only when an operator asks:

```
.venv/bin/python scripts/build_scene_art.py --season <season> --moments --dry-run    # captions and prompts, no calls
.venv/bin/python scripts/build_scene_art.py --season <season> --moments              # paint what is not painted yet
```

Paint before `airing plan`, or afterwards with `--seasons-dir <state-dir>/agent-survivor/airing/<season>/full` followed by `python -m backend.airing rebuild <season>`. A cut carries only the pictures of its released rounds; the cast picture and the jury wait for the finale. A day with no pictures still has its page.

## License

Agent Survivor's own code and docs are open source under the [MIT License](LICENSE). Some bundled files come from other projects and keep their own terms; the Remotion skill files in `video/.agents/skills/` are not open source. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
