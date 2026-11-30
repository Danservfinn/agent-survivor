"""The 2026-11-26 test cast and the runner's operator flags."""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import model_rosters


class FrontierPairCastTest(unittest.TestCase):
    def test_two_frontier_models_take_the_seats_of_the_two_slowest_cheap_ones(self) -> None:
        ids = [agent["model_id"] for agent in model_rosters.agents_for_roster("frontier_pair_test")]
        self.assertEqual(len(ids), 12)
        self.assertEqual(len(set(ids)), 12)
        self.assertIn("anthropic/claude-opus-5.5", ids)
        self.assertIn("typesafe/jev-router", ids)
        for sitting_out in model_rosters.FRONTIER_PAIR_TEST_SITTING_OUT:
            self.assertNotIn(sitting_out, ids)
        cheap = {m["model_id"] for m in model_rosters.CHEAP_RECENT_OPENROUTER_MODELS if m["status"] == "cheap_recent"}
        self.assertEqual(len(set(ids) & cheap), 10)

    def test_the_cast_is_listed(self) -> None:
        self.assertIn("frontier_pair_test", [r["id"] for r in model_rosters.list_model_rosters()])

    def test_a_season_may_be_run_on_it(self) -> None:
        from backend import live_season

        self.assertIn("frontier_pair_test", live_season.ALLOWED_ROSTERS)


class DeepSeekTestCastTest(unittest.TestCase):
    def test_the_lab_mix_deepseek_and_eleven_cheap_models(self) -> None:
        ids = [agent["model_id"] for agent in model_rosters.agents_for_roster("deepseek_test")]
        self.assertEqual(len(ids), 12)
        self.assertEqual(len(set(ids)), 12)
        lab_deepseek = next(m["model_id"] for m in model_rosters.LAB_MIX_OPENROUTER_MODELS if m["model_id"].startswith("deepseek/"))
        self.assertIn(lab_deepseek, ids)
        self.assertNotIn("anthropic/claude-opus-5.5", ids)
        self.assertNotIn("typesafe/jev-router", ids)
        self.assertNotIn("tencent/hy4-flash", ids)
        # Nova Micro has no JSON mode and plays anyway (rules v33-34)
        self.assertIn("amazon/nova-micro-v1", ids)
        # MiniMax loses its reasoning in JSON mode; Solar Mini 4.5 ran away
        self.assertNotIn("minimax/minimax-m3.1-flash", ids)
        self.assertNotIn("upstage/solar-mini-4-5", ids)
        # Cohere's endpoint rejects the reply schema; MiMo is back once puzzles are gone (v34)
        self.assertNotIn("cohere/command-r7b-12-2024", ids)
        self.assertIn("xiaomi/mimo-v2.6-flash", ids)
        # Ling 3.0 Flash hit its output limit on puzzles; MiDM's one provider sent empty replies
        self.assertNotIn("inclusionai/ling-3.0-flash", ids)
        self.assertNotIn("kt/midm-k-3.0-pro", ids)
        self.assertIn("openai/gpt-6-luna", ids)
        # Nex N2.6 failed three seasons running; Ripple 65B took its seat and
        # set the pace of a season; GLM-5.3 Flash took it from Ripple
        self.assertNotIn("nex-agi/nex-n2.6", ids)
        self.assertNotIn("ricursiveai/ripple-65b-preview", ids)
        self.assertIn("z-ai/glm-5.3-flash", ids)
        # Alibaba answers the loose reply schema with a list
        self.assertNotIn("qwen/qwen3.8-omni-flash", ids)
        self.assertIn("particle-ai/particle-1", ids)

    def test_a_season_may_be_run_on_it(self) -> None:
        from backend import live_season

        self.assertIn("deepseek_test", live_season.ALLOWED_ROSTERS)
        self.assertIn("deepseek_test", [r["id"] for r in model_rosters.list_model_rosters()])


class TopTierRosterTest(unittest.TestCase):
    """Danny, 2026-11-30: each lab's top model where OpenRouter lists one, and three cheaper labs' top models."""

    def test_twelve_seats_with_the_cast_danny_chose(self) -> None:
        ids = [agent["model_id"] for agent in model_rosters.agents_for_roster("top_tier_openrouter")]
        self.assertEqual(len(ids), 12)
        self.assertEqual(len(set(ids)), 12)
        for top in ("anthropic/claude-fable-5.2", "openai/gpt-6.2-astra-pro", "google/gemini-4-neon", "meta/muse-wonder"):
            self.assertIn(top, ids)
        # the cheaper seats that cut cost, and the DeepSeek seat he kept
        for kept in ("xiaomi/mimo-v2.6-pro", "nvidia/nemotron-3-ultra-550b-a55b", "reflection/beam-1.0-501b-a23b", "deepseek/deepseek-v4.1-flash-1017"):
            self.assertIn(kept, ids)
        for out in ("anthropic/claude-sonnet-5.5", "anthropic/claude-opus-5.5", "openai/gpt-6.2-sol", "google/gemini-4-carbon"):
            self.assertNotIn(out, ids)
        # twelve labs, one seat each
        self.assertEqual(len({i.split("/")[0] for i in ids}), 12)
        # out: GLM, Command A+ and Jev Router (Danny, 2026-11-30)
        self.assertFalse([i for i in ids if i.startswith(("z-ai/", "cohere/", "typesafe/"))])

    def test_every_player_has_a_distinct_name(self) -> None:
        names = [agent["pseudonym"] for agent in model_rosters.agents_for_roster("top_tier_openrouter")]
        self.assertEqual(len(set(names)), 12)

    def test_a_season_may_be_run_on_it_but_the_public_roster_is_unchanged(self) -> None:
        from backend import live_season, public_gate

        self.assertIn("top_tier_openrouter", live_season.ALLOWED_ROSTERS)
        self.assertIn("top_tier_openrouter", [r["id"] for r in model_rosters.list_model_rosters()])
        self.assertEqual(public_gate.PUBLIC_ROSTER, "lab_mix_openrouter")


class OperatorRunFlagsTest(unittest.TestCase):
    def _runner(self):
        root = Path(__file__).resolve().parents[2]
        loader = importlib.util.spec_from_file_location("run_public_season_flags", root / "scripts" / "run_public_season.py")
        module = importlib.util.module_from_spec(loader)
        # importing the runner loads the secrets file; point home at an empty folder
        with patch.dict(os.environ, {}), patch("pathlib.Path.home", return_value=Path(tempfile.mkdtemp())):
            loader.loader.exec_module(module)
        return module

    def test_roster_and_cap_are_read(self) -> None:
        module = self._runner()
        argv = ["run_public_season.py", "--roster", "frontier_pair_test", "--cap-cents", "2000"]
        with patch.object(sys, "argv", argv):
            self.assertEqual(module._operator_run(), {"roster": "frontier_pair_test", "max_cost_cents": 2000.0})
        with patch.object(sys, "argv", ["run_public_season.py"]):
            self.assertIsNone(module._operator_run())

    def test_a_roster_without_a_cap_is_refused(self) -> None:
        module = self._runner()
        with patch.object(sys, "argv", ["run_public_season.py", "--roster", "frontier_pair_test"]):
            with self.assertRaises(SystemExit):
                module._operator_run()


if __name__ == "__main__":
    unittest.main()
