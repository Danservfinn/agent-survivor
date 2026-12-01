"""The rules every player is given state numbers; each must be the number the engine enforces.

The Methodology page quotes these rules, so a rule that says "five" while the
engine uses six would put a wrong rule in front of every player and every
reader. Each check names the rule sentence and the constant behind it.
"""

from __future__ import annotations

import inspect
import os
import unittest
from unittest.mock import patch

from backend import advantages, auction, challenge_bank, llm_context, model_rosters, strategy_challenge, strategy_games, tribe_challenge, tribes
from backend import turn_controller as tc

WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def _rules(tribal: bool = True, puzzles: bool = False) -> str:
    # every switch on, so every rule is in the list; tribal False gives the
    # one-group rules (SURVIVOR_TRIBES=0), puzzles True the puzzle schedule
    # from before rules v35 (SURVIVOR_PUZZLES=1)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SURVIVOR_")}
    if not tribal:
        env["SURVIVOR_TRIBES"] = "0"
    if puzzles:
        env["SURVIVOR_PUZZLES"] = "1"
    with patch.dict(os.environ, env, clear=True):
        return "\n".join(llm_context.game_rules())


class RulesAgreeWithEngineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = _rules()
        self.one_group = _rules(tribal=False, puzzles=True)
        self.puzzle_tribes = _rules(puzzles=True)

    def says_on_puzzles(self, phrase: str) -> None:
        self.assertIn(phrase, self.puzzle_tribes, f"the puzzle-schedule rules no longer say {phrase!r}")

    def says_one_group(self, phrase: str) -> None:
        self.assertIn(phrase, self.one_group, f"the one-group rules no longer say {phrase!r}")

    def test_two_tribes_of_equal_size(self) -> None:
        self.assertEqual(tribes.TRIBES, ("Ember", "Tide"))
        self.assertEqual(model_rosters.TABLE_SEATS, 12)
        self.says("drawn into two tribes, Ember and Tide, of equal size")
        self.says("you learn only who the other tribe votes out")
        self.assertNotIn("there are no tribes", self.rules)
        self.says_one_group("there are no tribes")

    def test_the_three_tribe_games(self) -> None:
        # rules v40: three word games joined the rotation
        # rules v40: three word games joined the rotation and the minority game left
        self.assertEqual(sorted(tribe_challenge.kinds()), ["battlefields", "contact", "herd", "lowest_unique", "pair_up", "vault"])
        self.assertEqual((tribe_challenge.POINTS, tribe_challenge.FIELDS), (12, 3))
        self.assertEqual((strategy_games.POINTS, strategy_games.FIELDS), (12, 3))
        self.says("each member splits 12 points over three fields; the tribe's move is the average; two fields win")
        # rules v36: tribe lowest unique number, picks 1 to twice the players
        self.assertEqual(strategy_games.lowest_top(12), 24)
        self.says("every player in both tribes picks a whole number from 1 to twice the number of players; the tribe of "
                  "the player holding the lowest number nobody else picked wins")
        self.assertNotIn("the tribe closer to two thirds", self.rules)
        self.says("Before the merge the tribes play one of six games")
        self.assertNotIn("the minority game", self.rules)
        self.says("a word that matches exactly one tribemate's scores 3")
        self.says("a clue scores its tribe the share of its own tribemates who guess the word, minus the share of the other tribe who do")
        # rules v37: the vault
        self.assertEqual((strategy_games.VAULT_TOP, strategy_games.VAULT_WIDTH), (100, 40))
        self.says("the vault (a secret code from 1 to 100; every player holds one true private clue, a range of up to 40 "
                  "numbers containing it")
        self.says("the tribe's guess is the median of its members' guesses, and the closer tribe wins")
        # rules v37: a private prediction with each sealed move
        self.says("With most sealed moves you also predict what the table will do")
        self.says("A prediction stays private for good and changes nothing in the game")
        self.says("There is no individual immunity before the merge")
        self.says("there are no puzzles")
        self.assertNotIn("puzzle solved", self.rules)

    def test_the_three_individual_games(self) -> None:
        # rules v40: share or steal joined, two thirds of the average left
        self.assertEqual(sorted(strategy_games.INDIVIDUAL_KINDS), ["lowest_unique", "share_or_steal", "solo_battlefields"])
        from backend import party_games

        self.assertEqual(party_games.PAYOFF[("share", "share")], (2, 2))
        self.assertEqual(party_games.PAYOFF[("steal", "share")], (3, 0))
        self.assertEqual(party_games.PAYOFF[("steal", "steal")], (1, 1))
        self.says("both share 2 each, a steal against a share 3 and 0, both steal 1 each")
        self.says(f"each tribe at least {party_games.MOLE_MIN_TRIBE}), each tribe has a secret mole")
        self.says("lowest unique number (each player picks a whole number from 1 to twice the number of players")
        self.assertNotIn("guess two thirds of the average", self.rules)
        self.says(f"battlefields (your split of {strategy_games.POINTS} points is matched against every other player's; most matches won wins)")
        self.says("goes to a draw fixed by the season seed")

    def test_the_three_tribe_challenges_on_the_puzzle_schedule(self) -> None:
        self.assertEqual(sorted(tribe_challenge.KINDS), ["battlefields", "ladder", "relay"])
        self.says_on_puzzles("each member secretly splits 12 points over three fields")
        self.says_on_puzzles("winning two fields wins")
        self.says_on_puzzles("one member takes each puzzle")
        self.says_on_puzzles("the higher tribe average wins")

    def test_swaps(self) -> None:
        self.assertEqual(tribes.FORCED_SWAP_LEAD, 2)
        self.assertAlmostEqual(tribes.SWAP_CHANCE, 1 / 3)
        self.assertEqual(tribes.MAX_CHANCE_SWAPS, 2)
        self.says("always when one tribe leads by two or more players, and otherwise about one time in three (twice a season at most)")

    def test_the_merge_and_the_jury(self) -> None:
        self.assertEqual(tribes.merge_at(12), 8)
        self.says("The tribes merge when two thirds of the players remain (eight of twelve)")
        self.says("only players voted out after the merge sit on the jury")
        self.says("The players voted out after the merge sit on the jury")
        self.says_one_group("Every eliminated player sits on the jury")

    def test_camp_idols(self) -> None:
        self.assertEqual(tc.CAMP_IDOL_FIND_CHANCE, 0.5)
        self.says("one idol is hidden at each tribe's camp, and a search finds it about one time in two")
        self.assertNotIn("the challenge winner must give a hidden idol", self.rules)

    def says(self, phrase: str) -> None:
        self.assertIn(phrase, self.rules, f"the players' rules no longer say {phrase!r}")

    def test_puzzles_per_round(self) -> None:
        n = len(challenge_bank.LADDER_LEVELS[0])
        self.assertTrue(all(len(level) == n for level in challenge_bank.LADDER_LEVELS))
        self.assertEqual(len(challenge_bank.RUNG_WEIGHTS), n)
        self.says_on_puzzles(f"the same {WORDS[n]} puzzles for every player")
        self.says_on_puzzles(f"everyone solves the same {WORDS[n]} puzzles")

    def test_the_ladder_moves_on_one_perfect_score(self) -> None:
        self.says_on_puzzles("the difficulty rises when any player solves them all and falls when nobody reaches three")

    def test_idol_gift_rounds(self) -> None:
        # the gift idol belongs to the one-group game only
        self.says_one_group(f"In the first {WORDS[tc.IDOL_GIFT_ROUNDS]} rounds of the season the challenge winner must give a hidden idol")

    def test_idol_expiry(self) -> None:
        self.says(f"An unplayed idol expires when {WORDS[tc.IDOL_EXPIRES_AT]} players remain")

    def test_idol_search(self) -> None:
        self.says_one_group(f"from round {tc.IDOL_SEARCH_FROM_ROUND} while more than {WORDS[tc.IDOL_EXPIRES_AT]} players remain")
        self.assertEqual(tc.IDOL_HIDDEN_CHANCE, 0.5)
        self.says_one_group("An idol is hidden in about half those rounds")
        self.says(f"After the merge, while more than {WORDS[tc.IDOL_EXPIRES_AT]} players remain, an idol is hidden in about half the rounds")
        self.says("even if another idol is already in play")
        self.assertAlmostEqual(tc.SEARCH_SEEN_CHANCE, 1 / 3)
        self.says("One time in three the camp sees you searching")

    def test_spying_is_caught_one_time_in_three(self) -> None:
        self.assertAlmostEqual(advantages.SPY_CAUGHT_CHANCE, 1 / 3)
        self.says("one time in three it is caught: the talk's members learn who listened, and the whole camp sees someone lurking")

    def test_auction(self) -> None:
        self.says_one_group(f"once, when {WORDS[auction.PLAYERS_GONE_BEFORE_AUCTION]} players are gone")
        self.says("once, in the first round after the merge")
        self.says(f"You earn {auction.TOKENS_PER_ROUND} tokens a round (your situation brief)")
        self.says_on_puzzles(f"You earn {auction.TOKENS_PER_ROUND} tokens a round and 1 per puzzle solved")

    def test_one_talk_each_speaking_twice(self) -> None:
        self.assertEqual(tc.PRIVATE_TALKS_PER_ROUND, 1)
        self.assertIn("passes = 2 if len(participants) > 1 else 1", inspect.getsource(tc))
        self.says("every player starts one private talk")
        self.says("each speaks twice")

    def test_strategy_rounds(self) -> None:
        self.assertEqual(strategy_challenge.STRATEGY_EVERY, 2)
        self.says_one_group("Every second round, starting with round 2")
        self.says_on_puzzles("After the merge, every second round's individual challenge")
        for players in (3, 9, 12):
            self.assertEqual(strategy_challenge.highest_pick(players), 2 * players)
        self.says("picks a whole number from 1 to twice the number of players")
        self.says("the lowest number picked by exactly one player wins immunity")

    def test_fire_and_the_jury_tie(self) -> None:
        # rules v38 (backend/fire.py)
        from backend import fire

        self.assertEqual(fire.FIRE_AT, 4)
        self.says("At the final four nobody is voted out")
        self.says("the other two make fire: a duel in which both answer the same five puzzles")
        # rules v48: the fire climbs a ladder until one player gets fewer right
        self.assertEqual(fire.MAX_DUEL_SETS, 12)
        self.says("level: the harder puzzles, then five more puzzles, one step harder, and so on until one gets fewer right")
        # rules v39: the final four's immunity is the puzzle ladder, and always has a holder
        self.says("The final four's immunity challenge is always five puzzles")
        self.says("then a draw fixed by the season seed (also if nobody gets one right)")
        self.assertIn("fire.is_fire_round(conn, round_number)", inspect.getsource(tc._individual_kind))
        self.says("If nobody is left to draw rocks, the tied players make fire")
        self.says("If finalists tie, the jurors who voted for another finalist vote again, only between the tied finalists")
        self.says_one_group("At the final four nobody is voted out")

    def test_finale_at_three(self) -> None:
        self.assertIn("if len(active_agents) <= 3:", inspect.getsource(tc.start_next_round))
        self.says("When three players remain the finale starts")


if __name__ == "__main__":
    unittest.main()
