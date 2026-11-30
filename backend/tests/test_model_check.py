"""The entry check (backend/model_check.py), offline: replies are stubbed."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import model_check
from backend import openrouter_client as oc

PROVIDERS = [
    {"provider": "Good", "uptime_1d": 100, "json_mode": True, "structured_outputs": True, "reasoning": True},
    {"provider": "Sloppy", "uptime_1d": 99, "json_mode": True, "structured_outputs": False, "reasoning": True},
    {"provider": "NoThink", "uptime_1d": 98, "json_mode": True, "structured_outputs": True, "reasoning": True},
    {"provider": "Down", "uptime_1d": 90, "json_mode": False, "structured_outputs": False, "reasoning": True},
]


def _fake_post(payload, api_key):
    provider = payload["_providers"][0]
    if provider == "Down":
        raise oc.SeasonInterrupted(payload["model"], "no endpoints")
    response = {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}], "provider": provider,
                "usage": {"cost": 0.001, "completion_tokens_details": {"reasoning_tokens": 0 if provider == "NoThink" else 500}}}
    response["_fallbacks"] = ["validation_retry: missing key \"invite\""] if provider == "Sloppy" and payload["messages"][1]["content"] else []
    if provider == "Good":
        response["_fallbacks"] = ["transient_retry"]  # a provider error, retried: allowed
    return response


class ModelCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        for patcher in (
            patch.object(model_check, "eligible_providers", return_value=PROVIDERS),
            patch.object(model_check.live_cost, "get_pricing_table", return_value={}),
            patch.object(model_check.live_cost, "supports", return_value=True),
            patch.object(oc, "_post_chat_completion", side_effect=_fake_post),
            patch.object(oc, "_reply_problems", return_value=[]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_fixture_holds_every_kind_of_call(self) -> None:
        kinds = {case["kind"] for case in model_check.load_cases()}
        # rules v35: the six games replace the puzzles and the relay
        self.assertEqual(kinds, {"auction", "battle", "followup", "game_plan", "guess", "huddle", "notebook", "pick",
                                 "round_plan", "side", "talk_choice", "talk_line", "vote"})

    def test_each_provider_is_judged_on_its_own_calls(self) -> None:
        report = model_check.check_model("org/model", api_key="k")
        p = report["providers"]
        self.assertTrue(p["Good"]["ok"])  # a provider retry is allowed
        self.assertFalse(p["Sloppy"]["ok"])
        self.assertIn("validation_retry", p["Sloppy"]["failures"][0])
        self.assertFalse(p["NoThink"]["ok"])
        self.assertIn("reasoned on only 0 of 13", p["NoThink"]["failures"][-1])
        self.assertFalse(p["Down"]["ok"])
        self.assertEqual(report["passing"], ["Good"])
        self.assertTrue(report["ok"])

    def test_every_call_names_its_one_provider(self) -> None:
        seen = []
        with patch.object(oc, "_post_chat_completion", side_effect=lambda payload, key: seen.append(payload["_providers"]) or _fake_post(payload, key)):
            model_check.check_model("org/model", providers=["Good"], api_key="k")
        self.assertTrue(seen)
        self.assertTrue(all(p == ["Good"] for p in seen))

    def test_pins_keep_the_passing_providers_and_drop_a_model_with_none(self) -> None:
        path = Path(tempfile.mkdtemp()) / "pins.json"
        path.write_text(json.dumps({"models": {"org/model": {"providers": ["Old"]}}}))
        report = model_check.check_model("org/model", api_key="k")
        self.assertEqual(model_check.write_pins(report, path=path), ["Good"])
        entry = json.loads(path.read_text())["models"]["org/model"]
        self.assertEqual(entry["providers"], ["Good"])
        self.assertEqual(entry["formats"], {"Good": "schema"})
        self.assertIn("Sloppy", entry["failed"])
        report["passing"] = []
        model_check.write_pins(report, path=path)
        self.assertNotIn("org/model", json.loads(path.read_text())["models"])


class FormatTest(unittest.TestCase):
    def test_a_request_takes_the_strongest_format_every_pinned_provider_honours(self) -> None:
        path = Path(tempfile.mkdtemp()) / "pins.json"
        path.write_text(json.dumps({"models": {"org/m": {"providers": ["A", "B"], "formats": {"A": "schema", "B": "json"}},
                                               "org/n": {"providers": ["A"]}}}))
        with patch.object(oc, "PROVIDER_PINS_PATH", path):
            self.assertEqual(oc.pinned_format("org/m"), "json")
            self.assertEqual(oc.pinned_format("org/m", ["A"]), "schema")
            self.assertIsNone(oc.pinned_format("org/n"))  # nothing recorded: the catalog decides

    def test_the_check_sends_each_provider_its_own_format(self) -> None:
        self.assertEqual(model_check.provider_format({"structured_outputs": True, "json_mode": True}), "schema")
        self.assertEqual(model_check.provider_format({"structured_outputs": False, "json_mode": True}), "json")
        self.assertEqual(model_check.provider_format({}), "none")


class RequestPathTest(unittest.TestCase):
    def test_a_call_can_name_its_providers(self) -> None:
        import io

        sent = []

        def fake_urlopen(request, timeout=None, context=None):
            sent.append(json.loads(request.data.decode()))
            return io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"}]}).encode())

        with patch.dict("os.environ", {"LLM_PROVIDER": "openrouter"}), patch.object(oc.urllib.request, "urlopen", side_effect=fake_urlopen):
            oc._post_chat_completion({"model": "org/x", "messages": [{"role": "user", "content": "hi"}], "_providers": ["Only One"]}, "k")
        self.assertEqual(sent[0]["provider"]["only"], ["Only One"])


class FirstPartyTest(unittest.TestCase):
    def test_a_labs_own_endpoint_is_first_party(self) -> None:
        from backend import model_check

        self.assertTrue(model_check.first_party("anthropic/claude-fable-5.2", "Anthropic"))
        self.assertTrue(model_check.first_party("openai/gpt-6.2-astra", "OpenAI"))
        self.assertFalse(model_check.first_party("anthropic/claude-fable-5.2", "Google"))
        self.assertFalse(model_check.first_party("deepseek/deepseek-v4.1-flash-1017", "DeepInfra"))


if __name__ == "__main__":
    unittest.main()
