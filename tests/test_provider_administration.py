"""Tenant-admin provider settings with isolated persistence and no provider traffic."""

import os
from unittest.mock import patch

from cryptography.fernet import Fernet

from tests import test_media_job_contracts as contracts

from app.auth.dependencies import get_current_user
from app.auth.session import create_session
from app.db.models import TenantMembership, TenantProviderConfig
from app.main import app
from app.media.providers.registry import MEDIA_PROVIDERS
from app.security.secrets import decrypt_credentials

CATALOG = "/v2/tenant/providers/catalog"
PROVIDER = "/v2/tenant/providers/openai"
INITIAL = "local-only-initial-credential"
REPLACEMENT = "local-only-replacement-credential"


class ProviderAdministrationTests(contracts.MediaJobTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"TENANT_SECRET_ENCRYPTION_KEY": Fernet.generate_key().decode()}))
        with self.sessions() as db:
            db.get(TenantMembership, ("tenant-one", "user-one")).role = "admin"
            db.commit()

    def catalog(self, provider):
        response = self.client.get(CATALOG)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return next(item for item in response.json()["providers"] if item["id"] == provider)

    def test_registered_catalog_lists_unconfigured_adapters(self):
        document = self.client.get(CATALOG).json()
        for media, registrations in MEDIA_PROVIDERS.items():
            for name, adapter in registrations.items():
                provider = next(item for item in document["providers"] if item["id"] == name)
                self.assertFalse(provider["configured"])
                self.assertFalse(provider["enabled"])
                self.assertFalse(provider["credentials_supplied"])
                self.assertFalse(provider["locally_validated"])
                self.assertTrue(provider["credential_fields"][0]["required"])
                entry = next(item for item in provider["media"] if item["media_type"] == media)
                self.assertEqual([model["id"] for model in entry["models"]], [model.id for model in adapter.CAPABILITIES.models])

    def test_initial_configuration_rotation_disable_and_discovery(self):
        provider = self.catalog("openai")
        image = next(media for media in provider["media"] if media["media_type"] == "image")
        selected = image["models"][-1]["id"]
        with self.assertLogs("app.tenancy.provider_configs", level="INFO") as audit:
            response = self.client.put(PROVIDER, json={
                "enabled": True, "credentials": {"api_key": INITIAL},
                "model_policies": {"image": {"enabled_models": [selected], "default_model": selected}},
            })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(INITIAL, response.text)
            with self.sessions() as db:
                row = db.get(TenantProviderConfig, ("tenant-one", "openai"))
                ciphertext = row.encrypted_credentials
                self.assertEqual(decrypt_credentials(ciphertext), {"api_key": INITIAL})
                self.assertNotIn(INITIAL, ciphertext)
                row.config_json = {**row.config_json, "private_legacy_payload": INITIAL}
                db.commit()
            self.assertTrue(self.catalog("openai")["locally_validated"])
            self.assertEqual(self.client.put(PROVIDER, json={"enabled": False, "credentials": {"api_key": ""}}).status_code, 200)
            with self.sessions() as db:
                self.assertEqual(db.get(TenantProviderConfig, ("tenant-one", "openai")).encrypted_credentials, ciphertext)
            self.assertTrue(self.catalog("openai")["credentials_supplied"])
            self.assertFalse(self.catalog("openai")["enabled"])
            response = self.client.put(PROVIDER, json={"enabled": True, "credentials": {"api_key": REPLACEMENT}})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(REPLACEMENT, response.text)
        for event in ("configured", "credentials_replaced", "enabled", "disabled", "enabled_models_changed", "default_models_changed"):
            self.assertTrue(any(f"tenant_provider.{event} " in line for line in audit.output), audit.output)
        for path in (PROVIDER, "/v2/tenant/providers", CATALOG, "/v2/tenant/model-governance"):
            text = self.client.get(path).text
            for forbidden in (INITIAL, REPLACEMENT, ciphertext, "private_legacy_payload"):
                self.assertNotIn(forbidden, text)
        self.assertNotIn(INITIAL, str(audit.output))
        self.assertNotIn(REPLACEMENT, str(audit.output))
        with self.sessions() as db:
            row = db.get(TenantProviderConfig, ("tenant-one", "openai"))
            self.assertEqual(row.config_json["private_legacy_payload"], INITIAL)
            self.assertEqual(decrypt_credentials(row.encrypted_credentials), {"api_key": REPLACEMENT})
        image = self.client.get("/v2/media/capabilities").json()["media_types"][0]
        configured = next(item for item in image["providers"] if item["id"] == "openai")
        self.assertEqual(configured["default_model"], selected)
        self.assertEqual([model["id"] for model in configured["models"] if model["usable"]], [selected])

    def test_validation_errors_are_atomic_and_do_not_echo_input(self):
        for update, status in (
            ({"credentials": {"api_key": {"private": INITIAL}}}, 422),
            ({"credentials": {"api_key": "********"}}, 400),
            ({"credentials": {"unknown": INITIAL}}, 400),
            ({"credentials": {"api_key": INITIAL}, "config": {"unknown": INITIAL}}, 400),
            ({"credentials": {"api_key": INITIAL}, "config": {"default_models": {"image": INITIAL}}}, 400),
            ({"credentials": {"api_key": INITIAL}, "model_policies": {
                "image": {"enabled_models": [], "default_model": "gpt-image-2"}}}, 400),
            ({"enabled": True}, 400),
        ):
            with self.subTest(status=status):
                response = self.client.put(PROVIDER, json=update)
                self.assertEqual(response.status_code, status, response.text)
                self.assertNotIn(INITIAL, response.text)
        self.assertFalse(self.catalog("openai")["configured"])

    def test_video_endpoint_validation_and_non_secret_edits(self):
        url = "/v2/tenant/providers/alibaba"
        for origin in ("https://127.0.0.1", "https://host.test", "https://studio.ap-southeast-1.maas.aliyuncs.com:8443"):
            response = self.client.put(url, json={"credentials": {"api_key": INITIAL}, "config": {"base_url": origin}})
            self.assertEqual(response.status_code, 400, response.text)
        for workspace in ("studio", "staging"):
            origin = f"https://{workspace}.ap-southeast-1.maas.aliyuncs.com"
            body = {"config": {"base_url": origin}}
            if workspace == "studio":
                body["credentials"] = {"api_key": INITIAL}
            response = self.client.put(url, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(self.catalog("alibaba")["settings"], {"base_url": origin})
        with self.sessions() as db:
            row = db.get(TenantProviderConfig, ("tenant-one", "alibaba"))
            self.assertEqual(decrypt_credentials(row.encrypted_credentials), {"api_key": INITIAL})

    def test_byteplus_validates_origin_and_preserves_or_replaces_encrypted_key(self):
        from ig_core.providers.byteplus.video import BASE_URL, FLASH, STANDARD

        url = "/v2/tenant/providers/byteplus"
        unsupported = self.client.put(url, json={"credentials": {"api_key": INITIAL},
            "config": {"base_url": "https://example.test"}})
        self.assertEqual(unsupported.status_code, 400)
        self.assertNotIn(INITIAL, unsupported.text)
        response = self.client.put(url, json={"enabled": True, "credentials": {"api_key": INITIAL},
            "config": {"base_url": BASE_URL}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.catalog("byteplus")["media"][0]["default_model"], FLASH)
        with self.sessions() as db:
            ciphertext = db.get(TenantProviderConfig, ("tenant-one", "byteplus")).encrypted_credentials
            self.assertNotIn(INITIAL, ciphertext)
        update = self.client.put(url, json={"credentials": {"api_key": ""}, "model_policies": {
            "video": {"enabled_models": [STANDARD], "default_model": STANDARD}}})
        self.assertEqual(update.status_code, 200, update.text)
        with self.sessions() as db:
            self.assertEqual(db.get(TenantProviderConfig, ("tenant-one", "byteplus")).encrypted_credentials, ciphertext)
        rotated = self.client.put(url, json={"enabled": False, "credentials": {"api_key": REPLACEMENT}})
        self.assertEqual(rotated.status_code, 200, rotated.text)
        self.assertNotIn(REPLACEMENT, rotated.text)
        with self.sessions() as db:
            row = db.get(TenantProviderConfig, ("tenant-one", "byteplus"))
            self.assertFalse(row.enabled)
            self.assertEqual(decrypt_credentials(row.encrypted_credentials), {"api_key": REPLACEMENT})

    def test_member_other_tenant_and_foreign_origin_denied(self):
        app.dependency_overrides.pop(get_current_user)
        with self.sessions() as db:
            _, admin_session = create_session(db, user_id="user-one")
            _, member_session = create_session(db, user_id="user-two")
        self.client.cookies.set("ig_session", admin_session)
        for headers in ({"host": "other.test"}, {"Origin": "https://other.test"}, {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.client.put(PROVIDER, headers=headers, json={"enabled": False}).status_code, 403)
        self.assertEqual(self.client.get(CATALOG, headers={"host": "other.test"}).status_code, 403)
        self.assertEqual(self.client.put(
            PROVIDER, headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
            json={"enabled": False},
        ).status_code, 200)
        self.client.cookies.set("ig_session", member_session)
        self.assertEqual(self.client.get(CATALOG).status_code, 403)
        self.assertEqual(self.client.put(PROVIDER, json={"enabled": False}).status_code, 403)
        with self.sessions() as db:
            self.assertFalse(db.get(TenantProviderConfig, ("tenant-one", "openai")).enabled)
            self.assertIsNone(db.get(TenantProviderConfig, ("tenant-two", "openai")))
