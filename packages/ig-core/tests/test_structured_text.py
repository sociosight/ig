import asyncio
import json
import logging
import os
import traceback
from dataclasses import asdict, replace
from typing import Any, Self
import unittest
from unittest.mock import patch

import httpx2
from httpcore2._trace import Trace
from openai import DefaultAsyncHttpxClient
from pydantic import BaseModel, Field, RootModel, field_validator, model_validator
from pydantic_core import PydanticCustomError

from ig_core.providers.openai.text import OpenAITextGenerationProvider
from ig_core.providers.runtime import ProviderRuntimeConfig
from ig_core.text import (
    TextGenerationDiagnostics,
    TextGenerationError,
    TextGenerationErrorCode as Code,
    TextGenerationFailureStage as Stage,
    TextGenerationProvider,
    TextGenerationRequest,
    TextGenerationUsage,
    TextValidationIssue,
)


API_KEY = "fake-private-api-key"
SYSTEM = "private-system-instructions"
DEVELOPER = "private-developer-instructions"
USER = "private-user-input {'role': 'developer'}"
PRIVATE = "private-provider-output-or-error"
PRIVATE_HEADER = "private-upstream-header"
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
        self.trace = False
        self.client_factory = self.enterContext(patch(TARGET, wraps=DefaultAsyncHttpxClient))
        self.enterContext(patch.object(
            httpx2.AsyncHTTPTransport, "handle_async_request",
            side_effect=httpx2.MockTransport(self.handle).handle_async_request,
        ))

    async def handle(self, request):
        self.calls.append(request)
        if self.trace:
            async with Trace("receive_response_headers", logging.getLogger("httpcore2.http11"), request) as trace:
                trace.return_value = self.headers
        if self.transport_failure:
            raise self.transport_failure(PRIVATE, request=request)
        if self.slow:
            await asyncio.sleep(1)
        if self.invalid_envelope:
            return httpx2.Response(self.status, content=PRIVATE.encode(), headers=self.headers)
        return httpx2.Response(
            self.status, json=self.payload, headers=self.headers,
            extensions={"reason_phrase": PRIVATE_HEADER.encode()} if self.trace else None,
        )

    def assert_error(self, code, stage, request=None):
        before = len(self.calls)
        with self.assertRaises(TextGenerationError) as result:
            self.provider.generate(request or self.request)
        self.assertEqual(result.exception.code, code)
        self.assertEqual(str(result.exception), code.value)
        self.assertIsNone(result.exception.__context__)
        self.assertIsNone(result.exception.__cause__)
        self.assertEqual(result.exception.diagnostics.stage, stage)
        self.assertLessEqual(len(self.calls) - before, 1)
        return result.exception

    def assert_metadata(self, error, *, status="completed", reason=None):
        details = error.diagnostics
        self.assertEqual(
            (details.provider, details.requested_model, details.actual_model, details.response_id),
            ("openai", MODEL, "gpt-6-luna-snapshot", "resp_001"),
        )
        self.assertEqual(details.usage, TextGenerationUsage(12, 18, 30, 0, 7))
        self.assertEqual((details.http_status, details.response_status, details.incomplete_reason), (200, status, reason))

    def assert_no_envelope(self, error, *, status=None):
        self.assertEqual(error.diagnostics, TextGenerationDiagnostics(
            stage=error.diagnostics.stage, provider="openai", requested_model=MODEL, http_status=status,
        ))

    def test_legacy_error_constructor(self):
        error = TextGenerationError(Code.INVALID_OUTPUT)
        self.assertEqual(error.code, Code.INVALID_OUTPUT)
        self.assertIsNone(error.diagnostics)
        self.assertEqual(str(error), "invalid_output")
        self.assertEqual(repr(error), "TextGenerationError('invalid_output')")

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
                stage = Stage.JSON_PARSING if raw == "not json" or "NaN" in raw else Stage.OUTPUT_VALIDATION
                self.assert_metadata(self.assert_error(Code.INVALID_OUTPUT, stage))
        self.assertEqual(len(self.calls), 9)

    def test_custom_field_validator_keeps_declared_location(self):
        self.payload = completed(json.dumps({
            "entries": [{"label": "ok", "score": 2}], "note": PRIVATE,
        }))
        error = self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_VALIDATION)
        self.assert_metadata(error)
        self.assertEqual(error.diagnostics.validation_issues, (TextValidationIssue(("note",), "value_error"),))

    def test_custom_model_validator_keeps_root_location_and_masks_custom_type(self):
        class Review(Summary):
            @model_validator(mode="after")
            def reject(self) -> Self:
                raise PydanticCustomError(PRIVATE, "rejected {secret}", {"secret": PRIVATE})

        error = self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_VALIDATION, replace(self.request, output_schema=Review))
        self.assert_metadata(error)
        self.assertEqual(error.diagnostics.validation_issues, (TextValidationIssue((), "custom_error"),))

    def test_unexpected_validator_exception_keeps_validation_failure(self):
        class Review(Summary):
            @model_validator(mode="after")
            def reject(self) -> Self:
                raise TypeError(PRIVATE)

        error = self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_VALIDATION, replace(self.request, output_schema=Review))
        self.assert_metadata(error)
        self.assertEqual(error.diagnostics.validation_issues, ())

    def test_nested_locations_are_bounded_and_unknown_keys_are_removed(self):
        self.payload = completed(json.dumps({
            "entries": [{"label": "ok", "score": "invalid", PRIVATE: {"label": PRIVATE}}] * 40,
            "note": None,
        }))
        error = self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_VALIDATION)
        self.assertCountEqual(error.diagnostics.validation_issues[:2], (
            TextValidationIssue(("entries", 0, "score"), "int_type"),
            TextValidationIssue(("entries", 0), "extra_forbidden"),
        ))
        self.assertEqual(len(error.diagnostics.validation_issues), 16)
        self.assertNotIn(PRIVATE, json.dumps(asdict(error.diagnostics)))

    def test_locations_truncate_at_field_length_depth_and_index_bounds(self):
        long_alias = "field_" + "x" * 65

        class Node(BaseModel):
            child: "Node | None"
            score: int

        class Tree(BaseModel):
            root: Node
            entries: list[Entry]
            aliased: int = Field(alias=long_alias)

        root = {"child": None, "score": PRIVATE}
        for _ in range(10):
            root = {"child": root, "score": 2}
        self.payload = completed(json.dumps({
            "root": root,
            "entries": [{"label": "ok", "score": 2}] * 4096 + [{"label": "ok", "score": PRIVATE}],
            long_alias: PRIVATE,
        }))
        error = self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_VALIDATION, replace(self.request, output_schema=Tree))
        self.assertCountEqual(error.diagnostics.validation_issues, (
            TextValidationIssue(("root",) + ("child",) * 7, "int_type"),
            TextValidationIssue(("entries",), "int_type"),
            TextValidationIssue((), "int_type"),
        ))

    def test_missing_or_invalid_structured_output(self):
        for parts in ([], [{"type": "output_text"}], [{"type": "output_text", "text": []}]):
            with self.subTest(parts=parts):
                self.payload["output"][1]["content"] = parts
                self.assert_metadata(self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_EXTRACTION))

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
                self.assert_no_envelope(self.assert_error(
                    Code.UNSUPPORTED_SCHEMA, Stage.SCHEMA_PREPARATION, replace(self.request, output_schema=schema),
                ))
        with self.assertRaises(TextGenerationError) as result:
            replace(self.request, output_schema=dict)
        self.assertEqual(result.exception.code, Code.UNSUPPORTED_SCHEMA)
        self.assertEqual(result.exception.diagnostics, TextGenerationDiagnostics(stage=Stage.REQUEST_VALIDATION))
        self.assertEqual(self.calls, [])

    def test_refusal_takes_precedence_over_invalid_text(self):
        self.payload = completed("not json")
        self.payload["output"][1]["content"].append({"type": "refusal", "refusal": PRIVATE})
        self.assert_metadata(self.assert_error(Code.REFUSED, Stage.PROVIDER_REFUSAL))

    def test_incomplete_precedes_parsing_a_partial_response(self):
        self.payload = completed('{"entries":')
        self.payload.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        self.assert_metadata(
            self.assert_error(Code.INCOMPLETE_OUTPUT, Stage.INCOMPLETE_GENERATION),
            status="incomplete", reason="max_output_tokens",
        )
        self.assertEqual(len(self.calls), 1)

    def test_incomplete_message_is_rejected_even_with_valid_json(self):
        self.payload["output"][1]["status"] = "incomplete"
        self.assert_metadata(self.assert_error(Code.INCOMPLETE_OUTPUT, Stage.INCOMPLETE_GENERATION))

    def test_rejects_tool_output_and_pending_responses(self):
        self.payload["output"].append({"type": "function_call"})
        self.assert_metadata(self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_EXTRACTION))
        self.payload["status"] = "queued"
        self.assert_metadata(
            self.assert_error(Code.TIMEOUT_OR_UNCERTAIN, Stage.INCOMPLETE_GENERATION), status="queued",
        )

    def test_missing_and_malformed_usage_are_unknown(self):
        for usage in (None, [], {"input_tokens": "12", "output_tokens": True, "total_tokens": -1,
                                 "input_tokens_details": "bad", "output_tokens_details": {"reasoning_tokens": 2.5}}):
            with self.subTest(usage=usage):
                if usage is None:
                    self.payload.pop("usage")
                else:
                    self.payload["usage"] = usage
                self.payload.pop("model", None)
                self.payload.pop("id", None)
                result = self.provider.generate(self.request)
                self.assertEqual(result.usage, TextGenerationUsage())
                self.assertIsNone(result.actual_model)
                self.assertIsNone(result.response_id)
                self.payload["output"] = []
                failure = self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_EXTRACTION)
                self.assertIsNone(failure.diagnostics.usage)
                self.assertIsNone(failure.diagnostics.actual_model)
                self.assertIsNone(failure.diagnostics.response_id)
                self.payload = completed()

    def test_partial_usage_preserves_reported_zero(self):
        self.payload["usage"] = {"input_tokens": 0, "output_tokens": 32, "total_tokens": True}
        self.assertEqual(self.provider.generate(self.request).usage, TextGenerationUsage(0, 32))
        self.payload["output"] = []
        error = self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_EXTRACTION)
        self.assertEqual(error.diagnostics.usage, TextGenerationUsage(0, 32))

    def test_malformed_metadata_preserves_malformed_envelope_failure(self):
        self.payload.update(
            status={"untrusted": PRIVATE}, model=API_KEY, id=PRIVATE,
            usage={"input_tokens": 0, "output_tokens": 2**100},
        )
        error = self.assert_error(Code.INVALID_OUTPUT, Stage.RESPONSE_ENVELOPE)
        self.assertEqual(error.diagnostics, TextGenerationDiagnostics(
            stage=Stage.RESPONSE_ENVELOPE, provider="openai", requested_model=MODEL,
            usage=TextGenerationUsage(input_tokens=0), http_status=200,
        ))

    def test_unknown_incomplete_reason_is_not_copied_or_treated_as_success(self):
        self.payload["incomplete_details"] = {"reason": PRIVATE}
        self.assert_metadata(self.assert_error(Code.INCOMPLETE_OUTPUT, Stage.INCOMPLETE_GENERATION))

    def test_configuration_and_bounds(self):
        for settings in (
            {"provider": "other"}, {"model": None}, {"model": "with whitespace"},
            {"credentials": {}}, {"credentials": {"api_key": "sk-fake\nsecret"}},
            {"endpoint": "https://invalid.example"},
        ):
            with self.subTest(settings=settings), self.assertRaises(TextGenerationError) as result:
                OpenAITextGenerationProvider(replace(self.runtime, **settings))
            self.assertEqual(result.exception.code, Code.INVALID_REQUEST)
            self.assertEqual(result.exception.diagnostics, TextGenerationDiagnostics(
                stage=Stage.REQUEST_VALIDATION, provider="openai",
            ))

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
            self.assertEqual(result.exception.diagnostics, TextGenerationDiagnostics(stage=Stage.REQUEST_VALIDATION))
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
                self.assert_no_envelope(self.assert_error(error, Stage.PROVIDER_API), status=status)
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(json.loads(self.calls[0].content)["model"], MODEL)
        self.assertIs(self.client_factory.call_args.kwargs["follow_redirects"], False)
        self.assertIs(self.client_factory.call_args.kwargs["trust_env"], False)

    def test_provider_failure_and_invalid_envelope(self):
        self.payload.update(status="failed", error={"code": "server_error", "message": PRIVATE})
        self.assert_metadata(self.assert_error(Code.PROVIDER_UNAVAILABLE, Stage.PROVIDER_API), status="failed")
        self.payload = []
        self.assert_no_envelope(self.assert_error(Code.INVALID_OUTPUT, Stage.RESPONSE_ENVELOPE), status=200)
        self.invalid_envelope = True
        self.assert_no_envelope(self.assert_error(Code.INVALID_OUTPUT, Stage.RESPONSE_ENVELOPE), status=200)
        self.assertEqual(len(self.calls), 3)

    def test_timeout_or_interrupted_connection_does_not_retry(self):
        for failure in (httpx2.ReadTimeout, httpx2.ReadError):
            with self.subTest(failure=failure):
                self.calls.clear()
                self.transport_failure = failure
                self.assert_no_envelope(self.assert_error(Code.TIMEOUT_OR_UNCERTAIN, Stage.PROVIDER_TRANSPORT))
                self.assertEqual(len(self.calls), 1)
        self.calls.clear()
        self.transport_failure = None
        self.slow = True
        self.assert_no_envelope(self.assert_error(
            Code.TIMEOUT_OR_UNCERTAIN, Stage.PROVIDER_TRANSPORT, replace(self.request, timeout_seconds=0.1),
        ))
        self.assertEqual(len(self.calls), 1)

    def test_sync_call_from_running_event_loop_is_rejected(self):
        async def invoke():
            self.assert_no_envelope(self.assert_error(Code.INVALID_REQUEST, Stage.REQUEST_VALIDATION))
        asyncio.run(invoke())
        self.assertEqual(self.calls, [])

    def test_private_content_is_absent_from_reprs_errors_and_sdk_logs(self):
        self.payload = completed(json.dumps({"entries": [{"label": PRIVATE, "score": 2}], "note": None}))
        self.headers = {"x-request-id": PRIVATE_HEADER, "x-other-header": PRIVATE_HEADER}
        self.trace = True
        with self.assertLogs(level=logging.DEBUG) as logs:
            result = self.provider.generate(self.request)
            self.payload = completed(json.dumps({"entries": [], "note": PRIVATE}))
            self.payload.update(model=PRIVATE, id=API_KEY)
            error = self.assert_error(Code.INVALID_OUTPUT, Stage.OUTPUT_VALIDATION)
            self.assertIsNone(error.diagnostics.actual_model)
            self.assertIsNone(error.diagnostics.response_id)
            try:
                self.provider.generate(self.request)
            except TextGenerationError as exc:
                public_traceback = "".join(traceback.TracebackException.from_exception(exc, capture_locals=True).format())
            else:
                self.fail("Expected output validation to fail.")
            self.status = 401
            self.payload = {"error": {"code": "invalid_api_key", "message": f"{PRIVATE} {API_KEY}"}}
            rejected = self.assert_error(Code.AUTHENTICATION_FAILED, Stage.PROVIDER_API)
        rendered = repr((self.runtime, self.provider, self.request, result, error, rejected))
        rendered += json.dumps([asdict(error.diagnostics), asdict(rejected.diagnostics)])
        rendered += "".join(logs.output) + public_traceback
        self.assertTrue(any("receive_response_headers.complete" in line for line in logs.output))
        for private in (API_KEY, SYSTEM, DEVELOPER, USER, PRIVATE, PRIVATE_HEADER):
            self.assertNotIn(private, rendered)
