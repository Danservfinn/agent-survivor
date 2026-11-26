"""Tests for the public live-run budget gate."""

import unittest
from pathlib import Path

import backend.public_gate as gate


class PublicGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.orig_path = gate._LEDGER_PATH
        gate._LEDGER_PATH = Path(self.orig_path).parent / "public_live_ledger_test.json"
        if gate._LEDGER_PATH.exists():
            gate._LEDGER_PATH.unlink()

    def tearDown(self) -> None:
        if gate._LEDGER_PATH.exists():
            gate._LEDGER_PATH.unlink()
        gate._LEDGER_PATH = self.orig_path

    def test_run_cap_is_flat_per_run(self) -> None:
        gate.record_public_run({"caps": {"estimated_cost_cents": 500.0}, "roster": "x", "finished": True})
        caps = gate.public_run_caps()
        self.assertEqual(caps["max_cost_cents"], 5000.0)
        self.assertEqual(caps["roster"], "lab_mix_openrouter")

    def test_cheap_roster_has_twelve_cheap_seats(self) -> None:
        from backend.model_rosters import CHEAP_RECENT_OPENROUTER_MODELS

        models = [m["model_id"] for m in CHEAP_RECENT_OPENROUTER_MODELS if m["status"] == "cheap_recent"]
        self.assertNotIn("x-ai/grok-4.7", models)
        self.assertEqual(len(models), 12)  # two tribes of six


    def test_public_roster_is_one_model_per_lab(self) -> None:
        from backend.model_rosters import LAB_MIX_OPENROUTER_MODELS, agents_for_roster

        labs = [m["model_id"].split("/", 1)[0] for m in LAB_MIX_OPENROUTER_MODELS]
        # twelve seats since 2026-11-25: two tribes of six
        self.assertEqual(len(labs), 12)
        self.assertEqual(len(set(labs)), 12)
        self.assertNotIn("z-ai/glm-4.5-air", [m["model_id"] for m in LAB_MIX_OPENROUTER_MODELS])
        agents = agents_for_roster("lab_mix_openrouter")
        self.assertEqual([a["model_id"] for a in agents], [m["model_id"] for m in LAB_MIX_OPENROUTER_MODELS])

    def test_public_roster_season_estimate_fits_the_cap(self) -> None:
        """A full season is about 280 player calls; even with every call priced at
        the dearest seat's challenge rate halved, the estimate stays under 60% of the cap."""
        from backend.live_cost import estimate_step_cost_usd, get_pricing_table
        from backend.model_rosters import LAB_MIX_OPENROUTER_MODELS

        table = get_pricing_table()
        ids = [m["model_id"] for m in LAB_MIX_OPENROUTER_MODELS]
        if not all(i in table for i in ids):
            self.skipTest("pricing catalog not cached on this machine")
        mean_call = sum(estimate_step_cost_usd([i], "vote", table=table) for i in ids) / len(ids)
        self.assertLess(mean_call * 280 * 100, gate.PUBLIC_RUN_MAX_COST_CENTS * 0.6)


if __name__ == "__main__":
    unittest.main()


class SeedTest(unittest.TestCase):
    def test_the_public_seed_is_random_not_the_clock(self) -> None:
        from unittest.mock import patch

        from backend import public_gate

        with patch.object(public_gate.time, "time", return_value=1795567149.0):
            seeds = {public_gate.public_run_caps()["season_seed"] for _ in range(20)}
        self.assertGreater(len(seeds), 1)
        self.assertTrue(all(1 <= s <= 99999 for s in seeds))
