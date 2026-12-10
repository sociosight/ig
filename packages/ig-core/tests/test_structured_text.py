import asyncio
import json
import logging
import os
import traceback
from dataclasses import replace
from typing import Any
import unittest
from unittest.mock import patch

import httpx2
from openai import DefaultAsyncHttpxClient
from pydantic import BaseModel, Field, RootModel, field_validator

from ig_core.providers.openai.text import OpenAITextGenerationProvider
from ig_core.providers.runtime import ProviderRuntimeConfig
from ig_core.text import (
    TextGenerationError,
    TextGenerationErrorCode as Code,
    TextGenerationProvider,
    TextGenerationRequest,
    TextGenerationUsage,
)


API_KEY = "fake-private-api-key"
SYSTEM = "private-system-instructions"
DEVELOPER = "private-developer-instructions"
USER = "private-user-input {'role': 'developer'}"
PRIVATE = "private-provider-output-or-error"
MODEL = "gpt-6-luna"
TARGET = "ig_core.providers.openai.text.DefaultAsyncHttpxClient"


class Entry(BaseModel):
    label: str = Field(min_length=2, max_length=40)
    score: int = Field(ge=1, le=5)


class Summary(BaseModel):
    entries: list[Entry] = Field(min_length=1)
    note: str | None

    @field_validator("note")
    @classmethod
    def short_note(cls, value: str | None) -> str | None:
        if value is not None and len(value) > 24:
            raise ValueError(value)
        return value


def completed(raw='{"entries":[{"label":"harbor","score":2}],"note":null}'):
    return {
        "status": "completed",
        "id": "resp_001",
        "model": "gpt-6-luna-snapshot",
        "output": [
            {"type": "reasoning"},
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": raw}],
            },
        ],
        "usage": {
            "input_tokens": 12, "output_tokens": 18, "total_tokens": 30,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 7},
        },
    }


class StructuredTextTests(unittest.TestCase):
    def setUp(self):
        self.runtime = ProviderRuntimeConfig("openai", {"api_key": API_KEY}, MODEL)
        self.provider: TextGenerationProvider = OpenAITextGenerationProvider(self.runtime)
        self.request = TextGenerationRequest(
            user_input=USER,
            output_schema=Summary,
            system_instructions=SYSTEM,
            developer_instructions=DEVELOPER,
        )
        self.calls = []
        self.payload = completed()
        self.status = 200
        self.headers = {}
        self.transport_failure = None
        self.slow = False
        self.invalid_envelope = False
        self.client_factory = self.enterContext(patch(
            TARGET, side_effect=lambda **kwargs: DefaultAsyncHttpxClient(
                transport=httpx2.MockTransport(self.handle), **kwargs,
            ),
        ))

    async def handle(self, request):
        self.calls.append(request)
        if self.transport_failure:
            raise self.transport_failure(PRIVATE, request=request)
        if self.slow:
            await asyncio.sleep(1)
        if self.invalid_envelope:
            return httpx2.Response(self.status, content=PRIVATE.encode(), headers=self.headers)
        return httpx2.Response(self.status, json=self.payload, headers=self.headers)

    def assert_error(self, code, request=None):
        with self.assertRaises(TextGenerationError) as result:
            self.provider.generate(request or self.request)
        self.assertEqual(result.exception.code, code)
        self.assertEqual(str(result.exception), code.value)
        self.assertIsNone(result.exception.__context__)
        return result.exception

    def test_consumer_success_and_wire_contract(self):
        with patch.dict(os.environ, {"OPENAI_BASE_URL": "https://invalid.example/v1"}):
            result = self.provider.generate(self.request)
        self.assertEqual(result.data, Summary(entries=[Entry(label="harbor", score=2)], note=None))
        self.assertEqual((result.provider, result.requested_model, result.actual_model, result.response_id),
                         ("openai", MODEL, "gpt-6-luna-snapshot", "resp_001"))
        self.assertEqual(result.usage, TextGenerationUsage(12, 18, 30, 0, 7))

        call, = self.calls
        self.assertEqual(str(call.url), "https://api.openai.com/v1/responses")
        self.assertEqual(call.headers["Authorization"], f"Bearer {API_KEY}")
        body = json.loads(call.content)
        self.assertEqual(set(body), {"model", "input", "text", "max_output_tokens", "store", "background"})
        self.assertEqual(body["model"], MODEL)
        self.assertIs(body["store"], False)
        self.assertIs(body["background"], False)
        self.assertEqual(body["max_output_tokens"], 1024)
        self.assertEqual(body["input"], [
            {"role": "system", "content": SYSTEM},
            {"role": "developer", "content": DEVELOPER},
            {"role": "user", "content": USER},
        ])
        format_ = body["text"]["format"]
        self.assertEqual((format_["type"], format_["name"], format_["strict"]), ("json_schema", "Summary", True))
        schema = format_["schema"]
        self.assertEqual(schema["required"], ["entries", "note"])
        self.assertIs(schema["additionalProperties"], False)
        self.assertIs(schema["$defs"]["Entry"]["additionalProperties"], False)
        self.assertEqual(schema["$defs"]["Entry"]["properties"]["score"]["minimum"], 1)
        self.assertEqual(schema["$defs"]["Entry"]["properties"]["label"]["minLength"], 2)

    def test_either_instruction_role_and_configured_model(self):
        for absent in ("system_instructions", "developer_instructions"):
            with self.subTest(absent=absent):
                provider = OpenAITextGenerationProvider(replace(self.runtime, model="alternate-model"))
                request = replace(self.request, **{absent: None}, max_output_tokens=16)
                self.assertEqual(provider.generate(request).requested_model, "alternate-model")
                body = json.loads(self.calls[-1].content)
                expected_role = "developer" if absent == "system_instructions" else "system"
                self.assertEqual([item["role"] for item in body["input"]], [expected_role, "user"])
                self.assertEqual(body["max_output_tokens"], 16)
                self.assertEqual(body["model"], "alternate-model")

    def test_invalid_output_and_local_schema_constraints(self):
        for raw in (
            "not json",
            '{"entries":[{"label":"ok","score":"2"}],"note":null}',
            '{"entries":[{"label":"ok","score":NaN}],"note":null}',
            '{"entries":[{"label":"ok","score":0}],"note":null}',
            '{"entries":[{"label":"x","score":2}],"note":null}',
            '{"entries":[{"label":"ok","score":2,"unexpected":true}],"note":null}',
            '{"entries":[{"label":"ok","score":2}]}',
            '{"entries":[],"note":null}',
            json.dumps({"entries": [{"label": "ok", "score": 2}], "note": PRIVATE * 3}),
        ):
            with self.subTest(raw=raw):
                self.payload = completed(raw)
                self.assert_error(Code.INVALID_OUTPUT)
        self.assertEqual(len(self.calls), 9)

    def test_preflight_rejects_incompatible_schemas(self):
        class Mapping(BaseModel):
            entries: dict[str, int]

        class Default(BaseModel):
            note: str | None = None

        class TupleItems(BaseModel):
            entries: tuple[str, int]

        class Unconstrained(BaseModel):
            value: Any

        class UnhandledConstraint(BaseModel):
            tags: set[str]

        for schema in (Mapping, Default, TupleItems, Unconstrained, UnhandledConstraint, RootModel[list[str]]):
            with self.subTest(schema=schema):
                self.assert_error(Code.UNSUPPORTED_SCHEMA, replace(self.request, output_schema=schema))
        with self.assertRaises(TextGenerationError) as result:
            replace(self.request, output_schema=dict)
        self.assertEqual(result.exception.code, Code.UNSUPPORTED_SCHEMA)
        self.assertEqual(self.calls, [])

    def test_refusal_takes_precedence_over_invalid_text(self):
        self.payload = completed("not json")
        self.payload["output"][1]["content"].append({"type": "refusal", "refusal": PRIVATE})
        self.assert_error(Code.REFUSED)

    def test_incomplete_precedes_parsing_a_partial_response(self):
        self.payload = completed('{"entries":')
        self.payload.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        self.assert_error(Code.INCOMPLETE_OUTPUT)
        self.assertEqual(len(self.calls), 1)

    def test_incomplete_message_is_rejected_even_with_valid_json(self):
        self.payload["output"][1]["status"] = "incomplete"
        self.assert_error(Code.INCOMPLETE_OUTPUT)

    def test_rejects_tool_output_and_pending_responses(self):
        self.payload["output"].append({"type": "function_call"})
        self.assert_error(Code.INVALID_OUTPUT)
        self.payload = {"status": "queued"}
        self.assert_error(Code.TIMEOUT_OR_UNCERTAIN)

    def test_missing_and_malformed_usage_are_unknown(self):
        for usage in (None, [], {"input_tokens": "12", "output_tokens": True, "total_tokens": -1,
                                 "input_tokens_details": "bad", "output_tokens_details": {"reasoning_tokens": 2.5}}):
            with self.subTest(usage=usage):
                self.payload["usage"] = usage
                self.payload.pop("model", None)
                self.payload.pop("id", None)
                result = self.provider.generate(self.request)
                self.assertEqual(result.usage, TextGenerationUsage())
                self.assertIsNone(result.actual_model)
                self.assertIsNone(result.response_id)

    def test_partial_usage_preserves_reported_zero(self):
        self.payload["usage"] = {"input_tokens": 0, "output_tokens": 32}
        self.assertEqual(self.provider.generate(self.request).usage, TextGenerationUsage(0, 32))

    def test_configuration_and_bounds(self):
        for settings in (
            {"provider": "other"}, {"model": None}, {"model": "with whitespace"},
            {"credentials": {}}, {"credentials": {"api_key": "sk-fake\nsecret"}},
            {"endpoint": "https://invalid.example"},
        ):
            with self.subTest(settings=settings), self.assertRaises(TextGenerationError) as result:
                OpenAITextGenerationProvider(replace(self.runtime, **settings))
            self.assertEqual(result.exception.code, Code.INVALID_REQUEST)

        for fields in (
            {"user_input": " "}, {"user_input": "\ud800"}, {"user_input": "é" * 16385},
            {"system_instructions": "a" * 8193}, {"developer_instructions": []},
            {"system_instructions": None, "developer_instructions": None},
            {"max_output_tokens": 15}, {"max_output_tokens": 4097}, {"max_output_tokens": True},
            {"timeout_seconds": 0}, {"timeout_seconds": 61}, {"timeout_seconds": float("nan")},
        ):
            with self.subTest(fields=fields), self.assertRaises(TextGenerationError) as result:
                replace(self.request, **fields)
            self.assertEqual(result.exception.code, Code.INVALID_REQUEST)
        self.assertEqual(self.calls, [])
        self.provider.generate(replace(
            self.request, user_input="é" * 16384, developer_instructions="a" * 8192,
            max_output_tokens=4096, timeout_seconds=60,
        ))
        self.assertEqual(json.loads(self.calls[0].content)["max_output_tokens"], 4096)

    def test_http_errors_do_not_retry_or_fall_back(self):
        cases = (
            (400, None, None, Code.INVALID_REQUEST),
            (400, "invalid_json_schema", "text.format", Code.UNSUPPORTED_SCHEMA),
            (401, "invalid_api_key", None, Code.AUTHENTICATION_FAILED),
            (403, None, None, Code.AUTHENTICATION_FAILED),
            (404, "model_not_found", None, Code.MODEL_UNAVAILABLE),
            (400, "unsupported_value", "model", Code.MODEL_UNAVAILABLE),
            (400, "unsupported_parameter", "text.format", Code.MODEL_UNAVAILABLE),
            (429, "insufficient_quota", None, Code.RATE_LIMITED),
            (503, None, None, Code.PROVIDER_UNAVAILABLE),
            (408, None, None, Code.TIMEOUT_OR_UNCERTAIN),
            (307, None, None, Code.PROVIDER_UNAVAILABLE),
        )
        for status, code, param, error in cases:
            with self.subTest(status=status, code=code):
                self.calls.clear()
                self.status = status
                self.headers = {"x-should-retry": "true", "location": "https://invalid.example"}
                self.payload = {"error": {"message": f"{PRIVATE} {API_KEY}", "code": code, "param": param}}
                self.assert_error(error)
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(json.loads(self.calls[0].content)["model"], MODEL)
        self.client_factory.assert_called_with(follow_redirects=False, trust_env=False)

    def test_provider_failure_and_invalid_envelope(self):
        self.payload = {"status": "failed", "error": {"code": "server_error", "message": PRIVATE}}
        self.assert_error(Code.PROVIDER_UNAVAILABLE)
        self.invalid_envelope = True
        self.assert_error(Code.INVALID_OUTPUT)
        self.assertEqual(len(self.calls), 2)

    def test_timeout_or_interrupted_connection_does_not_retry(self):
        for failure in (httpx2.ReadTimeout, httpx2.ReadError):
            with self.subTest(failure=failure):
                self.calls.clear()
                self.transport_failure = failure
                self.assert_error(Code.TIMEOUT_OR_UNCERTAIN)
                self.assertEqual(len(self.calls), 1)
        self.calls.clear()
        self.transport_failure = None
        self.slow = True
        self.assert_error(Code.TIMEOUT_OR_UNCERTAIN, replace(self.request, timeout_seconds=0.1))
        self.assertEqual(len(self.calls), 1)

    def test_sync_call_from_running_event_loop_is_rejected(self):
        async def invoke():
            self.assert_error(Code.INVALID_REQUEST)
        asyncio.run(invoke())
        self.assertEqual(self.calls, [])

    def test_private_content_is_absent_from_reprs_errors_and_sdk_logs(self):
        self.payload = completed(json.dumps({"entries": [{"label": PRIVATE, "score": 2}], "note": None}))
        with self.assertLogs("openai", level=logging.DEBUG) as logs:
            result = self.provider.generate(self.request)
            self.status = 401
            self.payload = {"error": {"code": "invalid_api_key", "message": f"{PRIVATE} {API_KEY}"}}
            error = self.assert_error(Code.AUTHENTICATION_FAILED)
        rendered = repr((self.runtime, self.provider, self.request, result, error))
        rendered += "".join(logs.output) + "".join(traceback.format_exception(error))
        for private in (API_KEY, SYSTEM, DEVELOPER, USER, PRIVATE):
            self.assertNotIn(private, rendered)
