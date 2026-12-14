"""Run interactive admission end to end against SQLite and mocked OpenAI HTTP."""
from collections.abc import Callable
import json
import os
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi import HTTPException
import httpx2

from tests.test_media_job_contracts import MediaJobTestCase, app, get_current_user, set_provider_config
from app.db.models import TenantMembership
from app.auth.principal import RequestPrincipal
from app.api.text import MAX_CONTEXT_BYTES, MAX_TASK_BYTES, MAX_TIMEOUT
from app.tenancy.dependencies import get_authenticated_tenant_context
from app.text.admission import TextAdmission

LUNA, TERRA = "gpt-6-luna", "gpt-6.1-terra"
CAPS = "/v2/text/capabilities"
GENERATE = "/v2/text/generations"
PRIVATE = "private-test-content"
CREDENTIAL = "sk-fake-unpublished-tenant-key"


class TextLabTests(MediaJobTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"TENANT_SECRET_ENCRYPTION_KEY": Fernet.generate_key().decode()}))
        self.enterContext(patch("app.api.text.admission", TextAdmission()))
        self.calls = []
        self.payload = {
            "status": "completed", "id": "resp_fixture", "model": "snapshot",
            "output": [{"type": "message", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": '{"text":"fixture result"}'}]}],
            "usage": {"input_tokens": 0, "output_tokens": 12, "total_tokens": None,
                      "output_tokens_details": {"reasoning_tokens": 2}},
        }
        self.provider_status = 200
        self.at_transport: Callable | None = None

        async def transport(request):
            await request.aread()
            self.calls.append(request)
            if self.at_transport:
                self.at_transport(request)
            return httpx2.Response(self.provider_status, json=self.payload)

        self.enterContext(patch.object(
            httpx2.AsyncHTTPTransport, "handle_async_request",
            side_effect=httpx2.MockTransport(transport).handle_async_request,
        ))
        self.configure()

    def configure(self, *, enabled=True, models=(LUNA, TERRA), default=None):
        with self.sessions() as db:
            set_provider_config(db, tenant_id="tenant-one", provider="openai", enabled=enabled,
                credentials={"api_key": CREDENTIAL}, config={
                    "enabled_models": {"text": list(models)}, "default_models": {"text": default} if default else {},
                })

    def post(self, key=None, headers=None, **kwargs):
        return self.client.post(GENERATE, headers={"Idempotency-Key": key or str(uuid4()), **(headers or {})},
                                json={"task_instructions": PRIVATE, **kwargs})

    def test_interactive_membership_is_required_and_configuration_is_scoped(self):
        def unauthenticated():
            raise HTTPException(401, "Not authenticated")
        with patch.dict(app.dependency_overrides, {get_current_user: unauthenticated}):
            self.assertEqual(self.client.get(CAPS).status_code, 401)
            self.assertEqual(self.post().status_code, 401)
        def editor():
            return RequestPrincipal(tenant=None, caller_type="editor")
        with patch.dict(app.dependency_overrides, {get_authenticated_tenant_context: editor}):
            self.assertEqual(self.client.get(CAPS).status_code, 403)
        other = self.client.get(CAPS, headers={"Host": "other.test"})
        self.assertEqual(other.json()["models"], [])
        self.assertEqual(self.post(headers={"Host": "other.test"}).status_code, 409)
        with self.sessions() as db:
            db.delete(db.get(TenantMembership, ("tenant-two", "user-one")))
            db.commit()
        self.assertEqual(self.client.get(CAPS, headers={"Host": "other.test"}).status_code, 403)
        self.assertEqual(self.post(headers={"Origin": "https://other.test"}).status_code, 403)
        self.assertEqual(self.calls, [])

    def test_disabled_provider_model_and_unknown_model_fail_before_transport(self):
        self.configure(enabled=False)
        self.assertEqual(self.post().json()["detail"]["reasons"][0]["code"], "PROVIDER_DISABLED")
        self.configure(models=(TERRA,))
        self.assertEqual(self.client.get(CAPS).json()["default_model"], LUNA)
        self.assertEqual(self.post().json()["detail"]["reasons"][0]["code"], "MODEL_DISABLED")
        self.assertEqual(self.post(model="unknown").json()["detail"]["reasons"][0]["code"], "MODEL_UNREGISTERED")
        self.assertEqual(self.calls, [])

    def test_plain_text_default_and_private_wire(self):
        self.configure(default=TERRA)
        lookup = self.client.get(CAPS)
        self.assertEqual((lookup.json()["default_model"], lookup.json()["default_source"]), (TERRA, "application"))
        self.assertEqual(lookup.json()["limits"]["default_timeout_seconds"], 30)
        self.assertEqual(lookup.headers["cache-control"], "no-store")
        self.assertNotIn(CREDENTIAL, lookup.text)
        response = self.post(user_input="user context")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual((data["output"], data["requested_model"], data["actual_model"], data["response_id"]),
                         ("fixture result", TERRA, "snapshot", "resp_fixture"))
        self.assertEqual(data["usage"], {"input_tokens": 0, "output_tokens": 12, "total_tokens": None,
            "cached_input_tokens": None, "reasoning_tokens": 2})
        self.assertEqual(response.headers["cache-control"], "no-store")
        call, = self.calls
        self.assertEqual(call.headers["authorization"], "Bearer " + CREDENTIAL)
        wire = json.loads(call.content)
        self.assertEqual(wire["max_output_tokens"], 1024)
        self.assertTrue(wire["text"]["format"]["strict"])
        self.assertFalse(wire["store"])
        self.assertEqual([message["role"] for message in wire["input"]], ["developer", "user"])
        self.assertNotIn(PRIVATE, str(wire["input"][0]))
        self.assertIn(PRIVATE, str(wire["input"][1]))
        self.assertNotIn(CREDENTIAL, response.text)

    def test_explicit_alternative_and_structured_schema(self):
        self.payload["output"][0]["content"][0]["text"] = '{"summary":"ok","key_points":["a","b"]}'
        catalog = self.client.get(CAPS).json()
        self.assertEqual({model["max_output_tokens"] for model in catalog["models"]}, {128000})
        self.assertEqual(catalog["limits"]["max_timeout_seconds"], 45)
        result = self.post(model=TERRA, mode="json", schema_id="summary", max_output_tokens=128000)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["output"], {"summary": "ok", "key_points": ["a", "b"]})
        wire = json.loads(self.calls[0].content)
        self.assertEqual((wire["model"], wire["max_output_tokens"]), (TERRA, 128000))

    def test_invalid_request_limits_and_unknown_fields_are_redacted(self):
        for fields in (
            {"task_instructions": "é" * (MAX_TASK_BYTES // 2 + 1)},
            {"user_input": "é" * (MAX_CONTEXT_BYTES // 2 + 1)},
            {"task_instructions": " "}, {"max_output_tokens": 15}, {"max_output_tokens": 128001},
            {"max_output_tokens": 131072}, {"max_output_tokens": "128000"}, {"max_output_tokens": True},
            {"timeout_seconds": MAX_TIMEOUT + 1}, {"timeout_seconds": True},
            {"mode": "json"}, {"schema_id": "summary"}, {"developer_instructions": PRIVATE},
            {"schema_id": PRIVATE}, {"endpoint": PRIVATE},
        ):
            with self.subTest(fields=fields.keys()):
                response = self.post(**fields)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["detail"]["code"], "invalid_request")
                self.assertNotIn(PRIVATE, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.client.post(GENERATE, json={"task_instructions": PRIVATE}).status_code, 400)
        self.assertEqual(self.client.post(GENERATE, content=b"x" * (256 * 1024 + 1)).status_code, 413)
        self.assertEqual(self.calls, [])

    def test_duplicate_keys_and_in_flight_submissions_are_rejected(self):
        started, release = Event(), Event()

        def hold(_request):
            started.set()
            release.wait(5)

        self.at_transport = hold
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.post, key="one")
            try:
                self.assertTrue(started.wait(4))
                overlap = self.post(key="different")
                self.assertEqual(overlap.json()["detail"]["code"], "generation_in_progress")
            finally:
                release.set()
            self.assertEqual(first.result().status_code, 200)
        self.assertEqual(self.post(key="one").json()["detail"]["code"], "duplicate_submission")
        self.assertEqual(len(self.calls), 1)

    def test_failure_categories_stop_after_one_request(self):
        def connection_lost(request):
            raise httpx2.ReadTimeout(PRIVATE, request=request)

        content = self.payload["output"][0]["content"]
        fixtures = (
            ({"type": "refusal", "refusal": PRIVATE}, "completed", None, 200, 422, "refused"),
            ({"type": "output_text", "text": PRIVATE}, "incomplete", None, 200, 422, "incomplete_output"),
            ({"type": "output_text", "text": PRIVATE}, "completed", None, 200, 502, "invalid_output"),
            (content[0], "completed", connection_lost, 200, 504, "timeout_or_uncertain"),
            (content[0], "completed", None, 401, 502, "authentication_failed"),
            (content[0], "completed", None, 429, 429, "rate_limited"),
        )
        for index, (chunk, status, callback, provider_status, http_status, code) in enumerate(fixtures, 1):
            with self.subTest(code=code):
                content[:] = [chunk]
                self.payload.update(status=status, error={"message": PRIVATE} if provider_status != 200 else None)
                self.at_transport = callback
                self.provider_status = provider_status
                response = self.post(key=code)
                self.assertEqual(response.status_code, http_status, response.text)
                self.assertEqual(response.json()["detail"]["code"], code)
                self.assertNotIn(PRIVATE, response.text)
                self.assertNotIn(CREDENTIAL, response.text)
                self.assertEqual(self.post(key=code).status_code, 409)
                self.assertEqual(len(self.calls), index)

    def test_admin_policy_edit_preserves_shared_key_and_image_policy(self):
        with self.sessions() as db:
            membership = db.get(TenantMembership, ("tenant-one", "user-one"))
            membership.role = "admin"
            db.commit()
        edit = self.client.patch("/v2/tenant/model-governance/openai", json={
            "media_type": "text", "enabled_models": [TERRA], "default_model": TERRA,
        })
        self.assertEqual(edit.status_code, 200, edit.text)
        media = next(item["media"] for item in edit.json()["providers"] if item["id"] == "openai")
        self.assertIn("image", [item["media_type"] for item in media])
        self.assertNotIn(CREDENTIAL, edit.text)
        self.assertEqual(self.client.get(CAPS).json()["default_model"], TERRA)
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.calls[0].headers["authorization"], "Bearer " + CREDENTIAL)

        disabled_default = self.client.patch("/v2/tenant/model-governance/openai", json={
            "media_type": "text", "enabled_models": [LUNA], "default_model": TERRA,
        })
        self.assertEqual(disabled_default.status_code, 200, disabled_default.text)
        self.assertEqual(self.client.get(CAPS).json()["default_model"], TERRA)
        self.assertEqual(self.post().json()["detail"]["reasons"][0]["code"], "MODEL_DISABLED")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.post(model=LUNA).status_code, 200)
