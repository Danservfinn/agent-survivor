"""The agent page (frontend/src/app/agent-switch.tsx) names only addresses, files and
figures the code really has. Read as text, so it needs no web framework."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from backend import public_gate, seo

ROOT = Path(__file__).resolve().parents[2]
PAGE = (ROOT / "frontend/src/app/agent-switch.tsx").read_text()
API = (ROOT / "backend/api.py").read_text()


class AgentPageTest(unittest.TestCase):
    def test_every_api_address_is_a_get_route(self) -> None:
        routes = {re.sub(r"\{.*?\}", "{}", r) for r in re.findall(r'@app\.get\("(/api/[^"]+)"', API)}
        named = {re.sub(r"\{.*?\}", "{}", a) for a in re.findall(r"/api/[a-z/-]+(?:\{season\})?", PAGE)}
        self.assertGreaterEqual(len(named), 5)
        self.assertEqual(named - routes, set())

    def test_every_data_file_is_served(self) -> None:
        files = re.findall(r"/report/\{season\}/data/([\w.]+)", PAGE)
        self.assertEqual(len(files), 3)
        served = API[API.index("SEASON_DATA_FILES = {"):API.index("_clean_files")]
        for name in files:
            self.assertIn(f'"{name}": (', served)

    def test_figures_agree_with_the_code(self) -> None:
        self.assertIn(f"up to ${public_gate.PUBLIC_RUN_MAX_COST_CENTS // 100} of", PAGE)
        self.assertEqual(seo.INDEX_MIN_SEASONS, 3)
        self.assertIn("fewer than three finished seasons", PAGE)
        self.assertIn(f'const SITE = "{seo.SITE}"', PAGE)


if __name__ == "__main__":
    unittest.main()
