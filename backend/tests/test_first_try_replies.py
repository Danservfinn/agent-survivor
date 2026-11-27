"""Every reply readable as sent (2026-11-26): JSON mode where the model has it,
no fixed temperature, only parameters the model honours, and a record of any
fallback a call needed."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import live_cost, openrouter_client, prompt_log
from backend.openrouter_client import _post_chat_completion

CATALOG = {
    "org/json-reasoner": {"prompt_per_m": 1.0, "completion_per_m": 1.0, "max_out": 400000, "reasoning": True, "json_mode": True, "structured_outputs": True},
    "org/plain-small": {"prompt_per_m": 0.1, "completion_per_m": 0.1, "max_out": 16000, "reasoning": False, "json_mode": True, "structured_outputs": False},
    "org/no-json": {"prompt_per_m": 0.1, "completion_per_m": 0.1, "max_out": 16000, "reasoning": False, "json_mode": False, "structured_outputs": False},
}


def _ok(content: str, finish: str = "stop") -> io.BytesIO:
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": content}, "finish_reason": finish}]}).encode())


class FirstTryRequestTest(unittest.TestCase):
    def setUp(self) -> None:
        for patcher in (
            patch.dict(os.environ, {"LLM_PROVIDER": "openrouter"}, clear=False),
            patch.dict(live_cost._ACTIVE_TABLE, CATALOG, clear=True),
            patch.object(openrouter_client.time, "sleep"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        openrouter_client._RUNAWAY_REASONING_MODELS.clear()
        openrouter_client._RUNAWAY_STREAKS.clear()
        self.sent: list[dict] = []

    def _run(self, model: str, responses: list, **extra) -> dict:
        def fake_urlopen(request, timeout=None, context=None):
            self.sent.append(json.loads(request.data.decode()))
            return responses.pop(0)

        payload = {"model": model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 420, "temperature": 0.7}
        payload.update(extra)
        with patch.object(openrouter_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            return _post_chat_completion(payload, "test-key")

    def test_json_mode_and_only_providers_that_honour_every_parameter(self) -> None:
        response = self._run("org/json-reasoner", [_ok('{"ok": true}')])
        sent = self.sent[0]
        self.assertEqual(sent["response_format"], {"type": "json_object"})
        self.assertTrue(sent["provider"]["require_parameters"])
        self.assertIn("reasoning", sent)
        # a fixed temperature ruled out every Claude and GPT provider
        self.assertNotIn("temperature", sent)
        self.assertEqual(response["_fallbacks"], [])

    def test_no_reasoning_is_sent_to_a_model_without_it(self) -> None:
        self._run("org/plain-small", [_ok('{"ok": true}')])
        self.assertNotIn("reasoning", self.sent[0])
        self.assertEqual(self.sent[0]["response_format"], {"type": "json_object"})

    def test_no_json_mode_for_a_model_without_it_or_a_plain_text_call(self) -> None:
        self._run("org/no-json", [_ok('{"ok": true}')])
        self.assertNotIn("response_format", self.sent[0])
        self._run("org/json-reasoner", [_ok("Just words.")], _response_format="text")
        self.assertNotIn("response_format", self.sent[1])

    def test_a_puzzle_call_gets_more_reasoning_room(self) -> None:
        self._run("org/json-reasoner", [_ok('{"ok": true}')], _reasoning_room=openrouter_client.CHALLENGE_REASONING_TOKEN_HEADROOM)
        self.assertEqual(self.sent[0]["max_tokens"], 420 + openrouter_client.CHALLENGE_REASONING_TOKEN_HEADROOM)
        self._run("org/json-reasoner", [_ok('{"ok": true}')])
        self.assertEqual(self.sent[1]["max_tokens"], 420 + openrouter_client.REASONING_TOKEN_HEADROOM)

    def test_an_empty_reply_records_the_fallback_it_needed(self) -> None:
        response = self._run("org/json-reasoner", [_ok(""), _ok('{"ok": true}')])
        [stage] = response["_fallbacks"]
        # the record says what the first reply looked like
        self.assertTrue(stage.startswith("double_room after: finish stop"), stage)
        # the doubled-room retry still asks for JSON mode
        self.assertEqual(self.sent[1]["response_format"], {"type": "json_object"})

    def test_a_model_without_reasoning_never_gets_the_reasoning_off_retry_parameter(self) -> None:
        response = self._run("org/plain-small", [_ok(""), _ok(""), _ok('{"ok": true}')])
        self.assertTrue(all("reasoning" not in sent for sent in self.sent))
        self.assertTrue(any(stage.startswith("reasoning_off") for stage in response["_fallbacks"]))


TEMPLATE_PROMPT = (
    "Scene...\n\nReply with one JSON object, fields in this order:\n"
    '{\n  "summary": "one private sentence",\n  "target_id": "an allowed id",\n  "dialogue": "what you say"\n}\n\nRules for dialogue: ...'
)


class ReplySchemaTest(FirstTryRequestTest):
    def _schema_run(self, model: str, messages: list, **extra) -> dict:
        def fake_urlopen(request, timeout=None, context=None):
            self.sent.append(json.loads(request.data.decode()))
            return _ok('{"summary": "s", "target_id": "a", "dialogue": "d"}')

        payload = {"model": model, "messages": messages, "max_tokens": 420, **extra}
        with patch.object(openrouter_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            return _post_chat_completion(payload, "test-key")

    def test_every_key_of_the_reply_template_is_required(self) -> None:
        self._schema_run("org/json-reasoner", [{"role": "user", "content": TEMPLATE_PROMPT}])
        fmt = self.sent[0]["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertEqual(fmt["json_schema"]["schema"]["required"], ["summary", "target_id", "dialogue"])

    def test_a_model_without_structured_outputs_keeps_json_mode(self) -> None:
        self._schema_run("org/plain-small", [{"role": "user", "content": TEMPLATE_PROMPT}])
        self.assertEqual(self.sent[0]["response_format"], {"type": "json_object"})

    def test_puzzle_calls_require_an_answer_per_puzzle(self) -> None:
        self._schema_run(
            "org/json-reasoner",
            [{"role": "user", "content": "puzzles"}],
            _reply_keys=["answers", "thrown", "explanation"],
            _schema_hints={"puzzles": ["p1", "p2"]},
        )
        fmt = self.sent[0]["response_format"]["json_schema"]
        self.assertTrue(fmt["strict"])
        self.assertEqual(fmt["schema"]["required"], ["answers", "thrown", "explanation"])
        self.assertEqual(fmt["schema"]["properties"]["answers"]["required"], ["p1", "p2"])
        self.assertEqual(fmt["schema"]["properties"]["thrown"]["items"]["enum"], ["p1", "p2"])

    def test_a_prompt_without_a_template_gets_json_mode(self) -> None:
        self._schema_run("org/json-reasoner", [{"role": "user", "content": "no template here"}])
        self.assertEqual(self.sent[0]["response_format"], {"type": "json_object"})

    def test_a_rejected_schema_falls_back_to_json_mode_and_says_so(self) -> None:
        import urllib.error

        calls = []

        def fake_urlopen(request, timeout=None, context=None):
            sent = json.loads(request.data.decode())
            calls.append(sent)
            if sent["response_format"]["type"] == "json_schema":
                body = json.dumps({"error": {"message": "Invalid schema for response_format", "code": 400}}).encode()
                raise urllib.error.HTTPError("https://openrouter.ai", 400, "bad", {}, io.BytesIO(body))
            return _ok('{"summary": "s", "target_id": "a", "dialogue": "d"}')

        with patch.object(openrouter_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            response = _post_chat_completion(
                {"model": "org/json-reasoner", "messages": [{"role": "user", "content": TEMPLATE_PROMPT}], "max_tokens": 420}, "k"
            )
        self.assertEqual(calls[-1]["response_format"], {"type": "json_object"})
        self.assertIn("schema_rejected", response["_fallbacks"])


class PromptLogStrictnessTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(tempfile.mkdtemp()) / "prompts.jsonl"

    def _log(self, content: str, fallbacks: list[str] | None = None) -> dict:
        body = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}], "_fallbacks": fallbacks or []}
        logged = prompt_log.wrap(lambda payload, key: body, self.path)
        logged({"model": "m", "messages": [{"role": "user", "content": "x"}]}, "key")
        return [json.loads(line) for line in self.path.read_text().splitlines()][-1]

    def test_a_reply_valid_as_sent_is_strict(self) -> None:
        entry = self._log('{"summary": "s", "dialogue": "d"}')
        self.assertEqual((entry["parse"], entry["fallbacks"]), ("strict", []))

    def test_a_reply_that_needed_the_lenient_parser_says_so(self) -> None:
        entry = self._log('```json\n{"summary": "s", // note\n "dialogue": "d"}\n```', ["double_room"])
        self.assertEqual(entry["parse"], "lenient")
        self.assertEqual(entry["reply"]["dialogue"], "d")
        self.assertEqual(entry["fallbacks"], ["double_room"])


class CatalogTest(unittest.TestCase):
    def test_supports_reads_the_loaded_catalog(self) -> None:
        with patch.dict(live_cost._ACTIVE_TABLE, CATALOG, clear=True):
            self.assertTrue(live_cost.supports("org/json-reasoner", "json_mode"))
            self.assertFalse(live_cost.supports("org/plain-small", "reasoning"))
            self.assertIsNone(live_cost.supports("org/unknown", "json_mode"))


if __name__ == "__main__":
    unittest.main()


class ProviderPinsTest(unittest.TestCase):
    def test_a_pinned_model_is_served_only_by_its_tested_providers(self) -> None:
        sent = []

        def fake_urlopen(request, timeout=None, context=None):
            sent.append(json.loads(request.data.decode()))
            return _ok('{"ok": true}')

        pins = {"org/json-reasoner": ["Fast One", "Slow Two"]}
        with patch.dict(os.environ, {"LLM_PROVIDER": "openrouter"}), patch.dict(live_cost._ACTIVE_TABLE, CATALOG, clear=True), patch.object(
            openrouter_client, "provider_pins", return_value=pins
        ), patch.object(openrouter_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            _post_chat_completion({"model": "org/json-reasoner", "messages": [{"role": "user", "content": "x"}], "max_tokens": 100}, "k")
            _post_chat_completion({"model": "org/plain-small", "messages": [{"role": "user", "content": "x"}], "max_tokens": 100}, "k")
        self.assertEqual(sent[0]["provider"]["only"], ["Fast One", "Slow Two"])
        self.assertTrue(sent[0]["provider"]["require_parameters"])
        self.assertNotIn("only", sent[1]["provider"])

    def test_the_pins_file_reads_its_models(self) -> None:
        pins = openrouter_client.provider_pins()
        self.assertIsInstance(pins, dict)
        for model, providers in pins.items():
            self.assertTrue(providers, model)


class IdLimitsAndNarrationTest(unittest.TestCase):
    def test_id_fields_are_limited_to_the_steps_allowed_ids(self) -> None:
        from backend import reply_types

        allowed = [{"agent_id": "agent-02"}, {"agent_id": "agent-03", "immune": True}, {"agent_id": "agent-05"}]
        hints = openrouter_client._action_hints("vote", allowed)
        self.assertEqual(hints["target_ids"], ["agent-02", "agent-05"])  # never an immune player on a ballot
        schema = reply_types.schema_for(["summary", "target_id", "predicted_votes", "invite", "dialogue"], hints)
        props = schema["properties"]
        self.assertEqual(props["target_id"]["anyOf"][0]["enum"], ["agent-02", "agent-05"])
        self.assertEqual(props["invite"]["items"]["enum"], ["agent-02", "agent-03", "agent-05"])
        # a prediction map is keyed by every other voter, immune or not
        self.assertEqual(props["predicted_votes"]["required"], ["agent-02", "agent-03", "agent-05"])
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(openrouter_client._action_hints("talk_choice", []), {})

    def test_speech_with_tells_and_a_pronoun_is_speech(self) -> None:
        # Muse Ember's real talk line, 2026-11-27, thrown out as narration before
        line = (
            "Ash, Rowan, we did Maple clean. Cedar is the danger now, he tells every side something different. "
            "Are we three locked for next time we lose, and will you both actually vote Cedar with me?"
        )
        self.assertFalse(openrouter_client._looks_like_narrated_speech(line))
        self.assertTrue(openrouter_client._looks_like_narrated_speech("Hazel tells Ash that the plan is set."))
        self.assertTrue(openrouter_client._looks_like_narrated_speech("The model explains its plan."))


class ErrorInsideOkResponseTest(FirstTryRequestTest):
    def test_an_error_body_is_a_provider_failure_not_an_empty_answer(self) -> None:
        # Granite 4.2 8B, 2026-11-27: a reply with no choices, read as empty
        error_body = io.BytesIO(json.dumps({"error": {"message": "upstream provider failed", "code": 502}}).encode())
        response = self._run("org/json-reasoner", [error_body, _ok('{"ok": true}')])
        self.assertEqual(response["_fallbacks"], ["transient_retry"])
        self.assertEqual(self.sent[1]["max_tokens"], self.sent[0]["max_tokens"])  # no doubled room


class ReplyValidatorTest(FirstTryRequestTest):
    """Every reply checked against its schema; one re-ask naming the problems (rules v32)."""

    def _talk(self, replies: list[str]) -> dict:
        prompt = (
            "Scene...\n\nReply with one JSON object, fields in this order:\n"
            '{\n  "summary": "s",\n  "action": "talk or search",\n  "invite": "ids",\n  "confidence": "0-1",\n  "dialogue": "d"\n}\n'
        )
        return self._run(
            "org/json-reasoner",
            [_ok(text) for text in replies],
            messages=[{"role": "user", "content": prompt}],
            _schema_hints={"ids": ["agent-01", "agent-03"], "vote_ids": ["agent-01", "agent-03"], "target_ids": ["agent-01", "agent-03"], "voters": ["agent-01", "agent-03"]},
        )

    def test_a_missing_key_is_asked_for_once_by_name(self) -> None:
        # GPT-6 Luna's real talk choice on Google, 2026-11-27: "invite" left out
        bad = '{"summary": "talk with Yew", "action": "talk", "confidence": 0.8, "dialogue": "Yew, pact?"}'
        good = '{"summary": "talk with Yew", "action": "talk", "invite": ["agent-03"], "confidence": 0.8, "dialogue": "Yew, pact?"}'
        response = self._talk([bad, good])
        self.assertEqual(len(self.sent), 2)
        asked = self.sent[1]["messages"][-1]["content"]
        self.assertIn('missing key "invite"', asked)
        self.assertEqual(self.sent[1]["messages"][-2], {"role": "assistant", "content": bad})
        self.assertIn("agent-03", openrouter_client._message_content(response))
        self.assertTrue(response["_fallbacks"][0].startswith("validation_retry: missing key"))

    def test_an_id_outside_the_list_is_named(self) -> None:
        bad = '{"summary": "s", "action": "talk", "invite": ["agent-12"], "confidence": 0.5, "dialogue": "d"}'
        good = '{"summary": "s", "action": "talk", "invite": ["agent-01"], "confidence": 0.5, "dialogue": "d"}'
        self._talk([bad, good])
        self.assertIn('"invite[0]" must be one of agent-01, agent-03', self.sent[1]["messages"][-1]["content"])

    def test_a_valid_reply_is_not_asked_again(self) -> None:
        good = '{"summary": "s", "action": "search", "invite": [], "confidence": "0.4", "dialogue": "d"}'
        response = self._talk([good])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(response["_fallbacks"], [])

    def test_the_better_reply_is_kept_when_both_fail(self) -> None:
        worse = "[]"
        better = '{"summary": "s", "action": "talk", "confidence": 0.5, "dialogue": "d"}'
        response = self._talk([better, worse])
        self.assertEqual(openrouter_client._message_content(response), better)
        self.assertTrue(any(f.startswith("still invalid after retry") for f in response["_fallbacks"]))

    def test_a_plain_text_call_is_not_checked(self) -> None:
        self._run("org/json-reasoner", [_ok("Just words.")], _response_format="text")
        self.assertEqual(len(self.sent), 1)
