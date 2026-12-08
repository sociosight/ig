"""Exercise the IG BFF through ASGI with a cryptographic IS protocol fixture."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from time import time
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
import jwt
from sqlalchemy import select

from tests.test_media_job_contracts import MediaJobTestCase

from app.api.auth_nexus import NONCE_COOKIE
from app.auth.nexus_crypto import assertion_jwk, hash_b64, thumbprint
from app.auth.nexus_oauth import AUTHORIZE_PATH, CALLBACK_PATH, OPERATION, SCOPES, configuration
from app.auth.nexus_store import DatabaseEvidenceStore, claim_flow, finish_flow, purge_expired, start_flow
from app.auth.session import create_session, revoke_session
from app.core.time import utc_now
from app.db.models import Artifact, Job, NexusConsumerFlow, NexusConsumerGrant, Tenant, UserIdentity
from app.jobs.worker import execute_job
from app.tenancy.nexus import NexusDenied
from app.tenancy.nexus_access import WorkOrigin, authorize_work
from ig_core.artifacts.types import ArtifactPayload
from ig_core.execution.result import Completed


TENANT = "12345678-1234-4234-8234-123456789012"
OTHER = "22345678-1234-4234-8234-123456789012"
APPLICATION = "32345678-1234-4234-8234-123456789012"
ISSUER = "https://is.example.test/api/auth"
RESOURCE = "https://is.example.test/api/nexus/v1"
ORIGIN = "https://testserver"
CLIENT = "ig-consumer-fixture"
SUBJECT = "opaque-is-subject"


class Response:
    def __init__(self, value, status=200, headers=None):
        self.value, self.status_code, self.headers = value, status, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def iter_content(self, *_):
        yield json.dumps(self.value).encode()


class ProviderFixture:
    def __init__(self, case, client_key):
        self.case = case
        self.client_jwk = assertion_jwk(client_key)
        self.key = ed25519.Ed25519PrivateKey.generate()
        self.public = jwt.algorithms.OKPAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        self.public["kid"] = "is-test-key"
        self.seen = set()
        self.tokens = set()
        self.nonce = "resource-nonce"
        self.resource_challenges = 0
        self.subject = SUBJECT
        self.patch_claims = {}
        self.denied = self.outage = self.revoked = self.hidden = False
        self.role = "member"
        self.membership_active = self.entitled = self.operation_enabled = True
        self.redirect_query = {}
        self.operations = []
        self.membership_overrides = {}
        self.decision_overrides = {}

    def verify(self, proof, method, url, token=None, expected_nonce=None):
        header = jwt.get_unverified_header(proof)
        self.case.assertEqual(header["typ"], "dpop+jwt")
        self.case.assertEqual(set(header["jwk"]), {"crv", "kty", "x", "y"})
        public = jwt.PyJWK.from_dict(header["jwk"])
        claims = jwt.decode(proof, public.key, algorithms=["ES256"], options={"require": ["jti", "iat", "htu", "htm"]})
        self.case.assertEqual((claims["htu"], claims["htm"]), (url, method))
        self.case.assertEqual(claims.get("ath"), hash_b64(token) if token else None)
        self.case.assertEqual(claims.get("nonce"), expected_nonce)
        self.case.assertNotIn(claims["jti"], self.seen)
        self.seen.add(claims["jti"])
        return thumbprint(header["jwk"])

    def post(self, url, *, data, headers, **kwargs):
        self.case.assertFalse(kwargs["allow_redirects"])
        self.case.assertEqual(url, ISSUER + "/oauth2/token")
        assertion = data["client_assertion"]
        header = jwt.get_unverified_header(assertion)
        self.case.assertEqual(header["kid"], self.client_jwk["kid"])
        claims = jwt.decode(assertion, jwt.PyJWK.from_dict(self.client_jwk).key, algorithms=["ES256"],
                            audience=url, issuer=CLIENT, subject=CLIENT)
        self.case.assertNotIn(claims["jti"], self.seen)
        self.seen.add(claims["jti"])
        self.case.assertEqual(claims["exp"] - claims["iat"], 60)
        self.case.assertEqual(data["redirect_uri"], ORIGIN + CALLBACK_PATH)
        self.case.assertEqual(data["resource"], RESOURCE)
        self.case.assertEqual(hash_b64(data["code_verifier"]), self.redirect_query["code_challenge"][0])
        proof_nonce = jwt.decode(headers["DPoP"], options={"verify_signature": False}).get("nonce")
        jkt = self.verify(headers["DPoP"], "POST", url, expected_nonce=proof_nonce)
        self.case.assertEqual(jkt, self.redirect_query["dpop_jkt"][0])
        self.case.assertNotEqual(jkt, thumbprint(self.client_jwk))
        if proof_nonce is None:
            return Response({"error": "use_dpop_nonce"}, 400, {"DPoP-Nonce": "token-endpoint-nonce"})
        self.case.assertEqual(proof_nonce, "token-endpoint-nonce")
        now = int(time())
        token = jwt.encode({
            "iss": ISSUER, "sub": self.subject, "aud": RESOURCE, "iat": now, "exp": now + 300,
            "client_id": CLIENT, "jti": str(uuid4()), "sid": "is-session", "scope": " ".join(SCOPES),
            "cnf": {"jkt": jkt}, **self.patch_claims,
        }, self.key, algorithm="EdDSA", headers={"typ": "at+jwt", "kid": self.public["kid"]})
        self.tokens.add(token)
        return Response({"access_token": token, "token_type": "DPoP"})

    def get(self, url, **kwargs):
        self.case.assertEqual(url, ISSUER + "/jwks")
        self.case.assertFalse(kwargs["allow_redirects"])
        return Response({"keys": [self.public]})

    def resource(self, method, url, *, headers, json, **kwargs):
        self.case.assertFalse(kwargs["allow_redirects"])
        if self.outage:
            return Response({}, 503)
        if self.revoked:
            return Response({}, 401, {"WWW-Authenticate": 'DPoP error="invalid_token"'})
        scheme, token = headers["Authorization"].split(" ", 1)
        self.case.assertEqual(scheme, "DPoP")
        self.case.assertIn(token, self.tokens)
        proof = headers["DPoP"]
        proof_nonce = jwt.decode(proof, options={"verify_signature": False}).get("nonce")
        jkt = self.verify(proof, method, url, token=token, expected_nonce=proof_nonce)
        claims = jwt.decode(token, self.key.public_key(), algorithms=["EdDSA"], audience=RESOURCE, issuer=ISSUER)
        self.case.assertEqual(claims["cnf"], {"jkt": jkt})
        if proof_nonce != self.nonce:
            self.resource_challenges += 1
            return Response({}, 401, {"DPoP-Nonce": self.nonce})
        actor = {"kind": "human", "issuer": ISSUER, "subject": SUBJECT}
        if method == "GET":
            self.case.assertEqual(url, f"{RESOURCE}/tenants/{TENANT}/membership")
            if self.hidden or not self.membership_active or not self.entitled:
                return Response({"code": "resource_not_available"}, 404)
            return Response({"tenantId": TENANT, "actor": actor,
                             "membership": {"role": self.role, "status": "active", "version": 1},
                             **self.membership_overrides})
        self.case.assertEqual(url, f"{RESOURCE}/access-decisions")
        self.case.assertEqual(headers["Origin"], ORIGIN)
        self.case.assertEqual(json, {"tenantId": TENANT, "applicationId": APPLICATION, "operation": OPERATION})
        self.operations.append(json["operation"])
        now = utc_now()
        if self.denied or not self.operation_enabled:
            return Response({"allowed": False, "code": "access_denied",
                             "decisionId": "42345678-1234-4234-8234-123456789012"})
        return Response({"allowed": True, "code": "access_allowed", "tenantId": TENANT, "actor": actor,
                         "caller": {"clientId": CLIENT, "applicationId": APPLICATION, "environment": "staging"},
                         "target": {"applicationId": APPLICATION, "operation": OPERATION}, "membershipVersion": 1,
                         "decisionId": "42345678-1234-4234-8234-123456789012",
                         "evaluatedAt": now.isoformat(), "validUntil": (now + timedelta(seconds=5)).isoformat(),
                         **self.decision_overrides})


class ConsumerIntegrationTests(MediaJobTestCase):
    def setUp(self):
        super().setUp()
        from tests.test_media_job_contracts import app, get_current_user
        app.dependency_overrides.pop(get_current_user)
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode()
        self.encryption_key = Fernet.generate_key().decode()
        self.enterContext(patch.dict("os.environ", {
            "NEXUS_TENANCY_MODE": "enforce", "IG_NEXUS_ISSUER": ISSUER,
            "IG_NEXUS_BFF_ORIGIN": ORIGIN, "IG_NEXUS_ENVIRONMENT": "staging",
            "IG_NEXUS_APPLICATION_ID": APPLICATION, "IG_NEXUS_CLIENT_ID": CLIENT,
            "IG_NEXUS_CANONICAL_TENANT_ID": TENANT, "IG_NEXUS_SESSION_ENCRYPTION_KEYS": self.encryption_key,
            "IG_NEXUS_ASSERTION_PKCS8": pem,
        }))
        with self.sessions() as db, db.begin():
            db.get(Tenant, "tenant-one").nexus_tenant_id = TENANT
            db.get(Tenant, "tenant-two").nexus_tenant_id = OTHER
            db.add_all([
                UserIdentity(identity_id="is-user-one", user_id="user-one", issuer=ISSUER, subject=SUBJECT),
                UserIdentity(identity_id="is-user-two", user_id="user-two", issuer=ISSUER, subject="different-subject"),
            ])
        with self.sessions() as db:
            first, self.token = create_session(db, user_id="user-one", oidc_identity_id="is-user-one")
            self.session_id = first.session_id
            _, self.other_token = create_session(db, user_id="user-two", oidc_identity_id="is-user-two")
            _, self.legacy_token = create_session(db, user_id="user-one")
        self.client.cookies.set("ig_session", self.token)
        self.provider = ProviderFixture(self, key)
        http = self.enterContext(patch("app.auth.nexus_oauth.requests.Session")).return_value.__enter__.return_value
        http.post.side_effect, http.get.side_effect = self.provider.post, self.provider.get
        self.exchange_requests = http.post
        self.resource_requests = self.enterContext(patch("app.tenancy.nexus.requests.request", side_effect=self.provider.resource))
        self.enterContext(patch("app.jobs.worker.SessionLocal", self.sessions))
        self.enterContext(patch("app.api.auth.SessionLocal", self.sessions))
        self.enterContext(patch("app.artifacts.service.SessionLocal", self.sessions))
        self.enterContext(patch("app.api.artifacts.SessionLocal", self.sessions))

    def start(self):
        response = self.client.post(ORIGIN + AUTHORIZE_PATH, headers={"Origin": ORIGIN}, follow_redirects=False)
        self.assertEqual(response.status_code, 303, response.text)
        params = parse_qs(urlsplit(response.headers["location"]).query)
        self.assertEqual(params["scope"], [" ".join(SCOPES)])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["redirect_uri"], [ORIGIN + CALLBACK_PATH])
        self.assertTrue(response.headers["cache-control"].startswith("no-store"))
        self.provider.redirect_query = params
        return params["state"][0]

    def callback(self, state):
        return self.client.get(ORIGIN + CALLBACK_PATH, params={"state": state, "code": "fixture-code"},
                               follow_redirects=False)

    def provide_grant(self):
        response = self.callback(self.start())
        self.assertEqual(response.status_code, 303, response.text)
        self.assertEqual(response.headers["location"], "/")

    def view(self, path="/v2/tenant"):
        return self.client.get(ORIGIN + path)

    def logged_view(self, path="/v2/tenant"):
        with self.assertLogs("app.tenancy.nexus_diagnostics", level="INFO") as captured:
            response = self.view(path)
        events = []
        for record in captured.records:
            name, data = record.getMessage().split(" ", 1)
            events.append((name, json.loads(data)))
        self.assertEqual(len({data["request_id"] for _, data in events}), 1)
        self.assertEqual(events[-1][0], "nexus.authorization.result")
        return response, [data for _, data in events]

    def test_request_diagnostics_correlate_routes_and_nonce_attempts_without_credentials(self):
        self.provide_grant()
        request_ids, grant_refs = set(), set()
        for path, route in (("/v2/tenant", "/v2/tenant"), ("/v2/jobs", "/jobs"),
                            ("/v2/media/capabilities", "/media/capabilities")):
            response, events = self.logged_view(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(events[-1]["reason_code"], "authorized")
            self.assertEqual(events[-1]["consumer_environment"], "staging")
            self.assertEqual(events[-1]["route"], route)
            request_ids.add(events[-1]["request_id"])
            grant_refs.add(events[-1]["grant_ref"])
            statuses = [(e["stage"], e["attempt"], e["http_status"]) for e in events
                        if e["reason_code"] == "upstream_http_status"]
            expected = [("membership_http", 1, 401), ("membership_http", 2, 200)] if path == "/v2/tenant" else [
                ("membership_http", 1, 200)]
            self.assertEqual(statuses, expected + [("access_decision_http", 1, 200)])
            if path == "/v2/tenant":
                self.assertIn("dpop_nonce_retry", [e["reason_code"] for e in events])
                self.assertIn("nonce_saved", [e["reason_code"] for e in events])
            logs = json.dumps(events)
            for secret in (self.token, self.session_id, self.encryption_key, self.provider.nonce, SUBJECT,
                           *self.provider.tokens, self.resource_requests.call_args.kwargs["headers"]["DPoP"]):
                self.assertNotIn(secret, logs)
        self.assertEqual(len(request_ids), 3)
        self.assertEqual(len(grant_refs - {None}), 1)

    def test_request_diagnostics_distinguish_upstream_and_local_denials(self):
        missing, events = self.logged_view()
        self.assertEqual(missing.json()["detail"]["code"], "NEXUS_REAUTHORIZATION_REQUIRED")
        self.assertEqual(events[-1]["reason_code"], "grant_missing")
        self.provide_grant()
        self.provider.hidden = True
        response, events = self.logged_view()
        self.assertEqual(response.json(), {"detail": {"code": "NEXUS_ACCESS_DENIED"}})
        self.assertEqual((events[-1]["stage"], events[-1]["reason_code"]), ("membership_http", "upstream_http_denied"))
        self.assertFalse(any(e["stage"] == "access_decision_http" for e in events))
        self.provider.hidden = False
        self.provider.denied = True
        response, events = self.logged_view()
        self.assertEqual(response.json(), {"detail": {"code": "NEXUS_ACCESS_DENIED"}})
        self.assertEqual(events[-1]["reason_code"], "decision_denied")
        self.provider.denied = False

        self.provider.membership_overrides = {"membership": {"status": "active", "role": "owner", "version": True}}
        response, events = self.logged_view()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(events[-1]["reason_code"], "membership_version_invalid")
        self.provider.membership_overrides = {}

        now = utc_now()
        for overrides, reason in [
            ({"caller": {"clientId": "another-consumer", "applicationId": APPLICATION, "environment": "staging"}},
             "decision_caller_client_mismatch"),
            ({"caller": {"clientId": CLIENT, "applicationId": APPLICATION, "environment": "production"}},
             "decision_caller_environment_mismatch"),
            ({"membershipVersion": 2}, "decision_membership_version_mismatch"),
            ({"evaluatedAt": "not-a-timestamp"}, "decision_timestamp_invalid"),
            ({"evaluatedAt": (now + timedelta(seconds=30)).isoformat()}, "decision_evaluated_in_future"),
            ({"evaluatedAt": (now - timedelta(seconds=30)).isoformat(), "validUntil": now.isoformat()},
             "decision_deadline_expired"),
            ({"validUntil": (now + timedelta(seconds=60)).isoformat()}, "decision_window_exceeds_five_seconds"),
        ]:
            with self.subTest(reason=reason):
                self.provider.decision_overrides = overrides
                response, events = self.logged_view()
                self.assertEqual(response.json(), {"detail": {"code": "NEXUS_ACCESS_DENIED"}})
                self.assertEqual(events[-1]["reason_code"], reason)
                if reason == "decision_caller_environment_mismatch":
                    self.assertEqual(events[-2]["caller_environment"], "production")
                if reason == "decision_evaluated_in_future":
                    self.assertLess(events[-2]["decision_age_ms"], 0)

    def test_request_diagnostics_expose_nonce_exhaustion_and_concurrent_grant_replacement(self):
        self.provide_grant()
        nonce = "unpersisted-nonce"
        self.resource_requests.side_effect = [Response({}, 401, {"DPoP-Nonce": nonce}) for _ in range(2)]
        response, events = self.logged_view()
        self.assertEqual(response.json(), {"detail": {"code": "NEXUS_ACCESS_DENIED"}})
        self.assertEqual(events[-1]["reason_code"], "dpop_nonce_retry_exhausted")
        self.assertNotIn(nonce, json.dumps(events))

        def replace_grant_on_decision(method, *args, **kwargs):
            response = self.provider.resource(method, *args, **kwargs)
            if method == "POST":
                with self.sessions() as db, db.begin():
                    db.get(NexusConsumerGrant, self.session_id).grant_id = str(uuid4())
            return response

        self.resource_requests.side_effect = replace_grant_on_decision
        response, events = self.logged_view()
        self.assertEqual(response.json(), {"detail": {"code": "NEXUS_ACCESS_DENIED"}})
        self.assertIn("decision_time_valid", [e["reason_code"] for e in events])
        self.assertEqual(events[-1]["reason_code"], "grant_replaced")

    def test_effective_policy_rejections_never_use_the_local_membership(self):
        self.provide_grant()
        self.assertEqual(self.view().status_code, 200)
        self.assertEqual(self.view("/v2/tenant/providers").status_code, 403)

        for field, stage, reason in (
            ("membership_active", "membership_http", "upstream_http_denied"),
            ("entitled", "membership_http", "upstream_http_denied"),
            ("operation_enabled", "decision_outcome", "decision_denied"),
        ):
            with self.subTest(policy=field), patch.object(self.provider, field, False):
                response, records = self.logged_view()
                self.assertEqual(response.json(), {"detail": {"code": "NEXUS_ACCESS_DENIED"}})
                self.assertEqual((records[-1]["stage"], records[-1]["reason_code"]), (stage, reason))

        self.provider.role = "admin"
        self.assertEqual(self.view("/v2/tenant/providers").status_code, 200)

    def test_concurrent_requests_each_obtain_a_fresh_tenant_decision(self):
        self.provide_grant()
        self.assertEqual(self.view().status_code, 200)
        barrier = Barrier(3)

        def overlap_at_membership(method, *args, **kwargs):
            if method == "GET":
                barrier.wait(timeout=10)
            return self.provider.resource(method, *args, **kwargs)

        self.resource_requests.side_effect = overlap_at_membership
        routes = ("/v2/tenant", "/v2/jobs", "/v2/media/capabilities")
        with ThreadPoolExecutor(max_workers=len(routes)) as pool:
            self.assertEqual([response.status_code for response in pool.map(self.view, routes)], [200] * len(routes))
        self.assertEqual(self.provider.operations, [OPERATION] * (1 + len(routes)))
        self.assertEqual(self.exchange_requests.call_count, 2)

    def test_inactive_local_session_prevents_request_and_worker_authorization(self):
        from app.db.models import UserSession

        self.provide_grant()
        now = utc_now().replace(tzinfo=None)
        for field in ("expires_at", "revoked_at"):
            with self.subTest(field=field):
                with self.sessions() as db, db.begin():
                    session = db.get(UserSession, self.session_id)
                    original = getattr(session, field)
                    setattr(session, field, now - timedelta(seconds=1))
                try:
                    self.assertEqual(self.view().status_code, 401)
                    with self.assertRaises(NexusDenied):
                        authorize_work(self.sessions, WorkOrigin(self.session_id, TENANT), "tenant-one", "user-one")
                finally:
                    with self.sessions() as db, db.begin():
                        setattr(db.get(UserSession, self.session_id), field, original)
        self.resource_requests.assert_not_called()

    def test_flow_validates_state_browser_nonce_pkce_and_replay(self):
        state = self.start()
        self.assertEqual(self.callback("x" * 43).status_code, 400)
        headers = {"Cookie": f"ig_session={self.token}; {NONCE_COOKIE}={'x' * 43}"}
        self.assertEqual(self.client.get(ORIGIN + CALLBACK_PATH, headers=headers,
                         params={"state": state, "code": "fixture-code"}).status_code, 403)
        self.exchange_requests.assert_not_called()
        self.assertEqual(self.callback(state).status_code, 303)
        self.assertEqual(self.exchange_requests.call_count, 2)
        self.assertEqual(self.callback(state).status_code, 400)
        self.assertEqual(self.exchange_requests.call_count, 2)
        self.assertEqual(self.view().status_code, 200)
        self.assertEqual(self.view().status_code, 200)
        self.assertEqual(self.provider.resource_challenges, 1)
        with self.sessions() as db:
            grant = db.get(NexusConsumerGrant, self.session_id)
            self.assertIsNotNone(grant.nonce_ciphertext)
            self.assertNotIn("PRIVATE KEY", grant.ciphertext)
            self.assertFalse(any(token in grant.ciphertext for token in self.provider.tokens))
            self.assertIsNone(db.get(NexusConsumerFlow, self.session_id))

    def test_substituted_session_subject_and_token_binding_are_denied(self):
        state = self.start()
        self.client.cookies.set("ig_session", self.other_token)
        self.assertEqual(self.callback(state).status_code, 400)
        self.exchange_requests.assert_not_called()
        self.client.cookies.set("ig_session", self.token)
        self.provider.subject = "unexpected-is-subject"
        self.assertEqual(self.callback(state).status_code, 403)
        self.provider.subject = SUBJECT
        for claims in ({"aud": ISSUER}, {"cnf": {"jkt": "wrong"}}, {"client_id": "wrong"},
                       {"exp": int(time()) - 1}, {"scope": "openid"}):
            with self.subTest(claims=claims):
                self.provider.patch_claims = claims
                self.assertEqual(self.callback(self.start()).status_code, 403)
        with self.sessions() as db:
            self.assertIsNone(db.get(NexusConsumerGrant, self.session_id))

    def test_code_only_consumer_rejects_an_unsolicited_refresh_credential(self):
        self.provide_grant()
        with self.sessions() as db:
            grant_id = db.get(NexusConsumerGrant, self.session_id).grant_id

        def issue_with_refresh(*args, **kwargs):
            response = self.provider.post(*args, **kwargs)
            if response.status_code == 200:
                response.value["refresh_token"] = "unsupported-fixture-credential"
            return response

        self.exchange_requests.side_effect = issue_with_refresh
        rejected = self.callback(self.start())
        self.assertEqual(rejected.status_code, 403)
        self.assertNotIn("unsupported-fixture-credential", rejected.text)
        with self.sessions() as db:
            self.assertEqual(db.get(NexusConsumerGrant, self.session_id).grant_id, grant_id)
        self.assertEqual(self.view().status_code, 200)
        self.assertEqual(self.exchange_requests.call_count, 4)

    def test_reauthorization_expiry_cleanup_and_session_logout(self):
        self.provide_grant()
        old_jkt = self.provider.redirect_query["dpop_jkt"]
        with self.sessions() as db:
            row = db.get(NexusConsumerGrant, self.session_id)
            old_id = row.grant_id
            row.expires_at = utc_now() - timedelta(seconds=1)
            db.commit()
            self.assertIsNone(DatabaseEvidenceStore(db, configuration(), "tenant-one").get(self.session_id))
            purge_expired(db)
            self.assertIsNone(db.get(NexusConsumerGrant, self.session_id))
        self.assertEqual(self.view().status_code, 403)
        self.provide_grant()
        self.assertNotEqual(self.provider.redirect_query["dpop_jkt"], old_jkt)
        with self.sessions() as db:
            self.assertNotEqual(db.get(NexusConsumerGrant, self.session_id).grant_id, old_id)
        state = self.start()
        self.assertEqual(self.client.post(ORIGIN + "/v2/auth/logout").status_code, 200)
        self.assertEqual(self.callback(state).status_code, 400)
        with self.sessions() as db:
            self.assertIsNone(db.get(NexusConsumerGrant, self.session_id))
            self.assertIsNone(db.get(NexusConsumerFlow, self.session_id))

    def test_restarted_or_logged_out_callback_cannot_store_after_exchange(self):
        config = configuration()
        with self.sessions() as db:
            url, nonce = start_flow(db, self.session_id, "tenant-one", config)
            state = parse_qs(urlsplit(url).query)["state"][0]
            flow = claim_flow(db, self.session_id, "tenant-one", config, state, nonce)
            start_flow(db, self.session_id, "tenant-one", config)
            with self.assertRaises(NexusDenied):
                finish_flow(db, self.session_id, "tenant-one", config, flow, "synthetic", utc_now() + timedelta(seconds=30))
            db.rollback()
            from app.db.models import UserSession
            revoke_session(db, db.get(UserSession, self.session_id))
            with self.assertRaises(NexusDenied):
                finish_flow(db, self.session_id, "tenant-one", config, flow, "synthetic", utc_now() + timedelta(seconds=30))

    def test_protected_routes_fail_closed_and_enforce_local_owners(self):
        access = self.view()
        self.assertEqual(access.status_code, 403)  # A legacy member alone is insufficient.
        self.assertEqual(access.json()["detail"]["code"], "NEXUS_REAUTHORIZATION_REQUIRED")
        self.assertEqual(self.client.post(ORIGIN + AUTHORIZE_PATH, headers={"Origin": "https://other.test"}).status_code, 403)
        self.client.cookies.set("ig_session", self.legacy_token)
        self.assertEqual(self.client.post(ORIGIN + AUTHORIZE_PATH, headers={"Origin": ORIGIN}).status_code, 403)
        self.client.cookies.set("ig_session", self.token)
        self.provide_grant()
        self.assertEqual(self.view().json()["membership"]["role"], "member")
        self.assertEqual(self.client.get("https://other.test/v2/tenant").status_code, 403)
        self.provider.outage = True
        self.assertEqual(self.view().status_code, 503)
        self.provider.outage = False
        self.provider.denied = True
        self.assertEqual(self.view().status_code, 403)
        self.provider.denied = False

        with self.sessions() as db, db.begin():
            for item, tenant, user in (("own", "tenant-one", "user-one"), ("cross", "tenant-two", "user-one"),
                                       ("another", "tenant-one", "user-two")):
                db.add(Artifact(artifact_id=item, tenant_id=tenant, user_id=user, storage_uri="local://test",
                                filename=f"{item}.png", mime_type="image/png", size_bytes=1, media_type="image"))
        self.assertEqual(self.view("/v2/artifacts/own").status_code, 200)
        self.assertEqual(self.view("/v2/artifacts/cross").status_code, 404)
        self.assertEqual(self.view("/v2/artifacts/another").status_code, 404)
        self.provider.revoked = True
        self.assertEqual(self.view("/v2/artifacts/own").status_code, 403)
        with self.sessions() as db:
            self.assertIsNone(db.get(NexusConsumerGrant, self.session_id))

    def test_worker_checks_persisted_origin_and_never_runs_after_denial(self):
        self.provide_grant()
        response = self.client.post(ORIGIN + "/v2/jobs", json={"capability": "system.noop", "input": {}})
        self.assertEqual(response.status_code, 202, response.text)
        job_id = response.json()["job_id"]
        with self.sessions() as db:
            job = db.scalar(select(Job).where(Job.job_id == job_id))
            self.assertEqual((job.origin_session_id, job.origin_nexus_tenant_id), (self.session_id, TENANT))
        with self.assertRaises(NexusDenied):
            authorize_work(self.sessions, WorkOrigin(self.session_id, OTHER), "tenant-one", "user-one")
        with self.assertRaises(NexusDenied):
            authorize_work(self.sessions, WorkOrigin(self.session_id, TENANT), "tenant-one", "user-two")
        self.provider.denied = True
        with patch("app.jobs.worker.get_handler", return_value=Mock(return_value=Completed())) as dispatch:
            with self.assertRaises(NexusDenied):
                execute_job(job_id)
            dispatch.assert_not_called()
        self.provider.denied = False
        self.assertEqual(self.view(f"/v2/jobs/{job_id}").json()["status"], "failed")
        self.assertTrue(all(operation == OPERATION for operation in self.provider.operations))


    def test_staged_output_cannot_publish_after_revocation(self):
        self.provide_grant()
        response = self.client.post(ORIGIN + "/v2/jobs", json={"capability": "system.noop", "input": {}})
        self.assertEqual(response.status_code, 202)
        job_id = response.json()["job_id"]
        outcome = Completed(artifact=ArtifactPayload("image", "image/png", "png", b"fixture"))

        def stage(*_, **__):
            self.provider.revoked = True
            return ("local://unpublished", "fixture.png")

        with (patch("app.jobs.worker.get_handler", return_value=Mock(return_value=outcome)),
              patch("app.jobs.worker.inspect_media", return_value={}),
              patch("app.jobs.worker.stage_media_result", side_effect=stage),
              patch("app.jobs.worker.persist_media_result") as publish,
              patch("app.jobs.worker.discard_unpublished") as discard):
            with self.assertRaises(NexusDenied):
                execute_job(job_id)
            publish.assert_not_called()
            self.assertEqual(discard.call_args.args[0], "local://unpublished")

    def test_grant_custody_rotation_accepts_old_key_during_overlap(self):
        self.provide_grant()
        new_key = Fernet.generate_key().decode()
        with patch.dict("os.environ", {"IG_NEXUS_SESSION_ENCRYPTION_KEYS": f"{new_key},{self.encryption_key}"}):
            self.assertEqual(self.view().status_code, 200)
            self.provide_grant()
        with patch.dict("os.environ", {"IG_NEXUS_SESSION_ENCRYPTION_KEYS": new_key}):
            self.assertEqual(self.view().status_code, 200)

    def test_revocation_prevents_an_existing_continuation_from_polling(self):
        from app.db.models import Execution
        from app.jobs.continuation import continue_job
        from app.jobs.service import create_job
        from ig_core.execution.result import Pending

        self.provide_grant()
        with self.sessions() as db:
            job_id = create_job(db, "fixture.async", {}, "tenant-one", "user-one",
                                work_origin=WorkOrigin(self.session_id, TENANT)).job_id
        with patch("app.jobs.worker.get_handler", return_value=Mock(
                return_value=Pending("fixture", "synthetic", "operation-1", {}))):
            execute_job(job_id)
        with self.sessions() as db:
            execution = db.scalar(select(Execution).where(Execution.job_id == job_id))
            continuation_id = execution.metadata_json["continuation"]["id"]
        self.provider.revoked = True
        with patch("app.jobs.continuation.get_resume_handler") as get_handler:
            continue_job(job_id, continuation_id)
            get_handler.return_value.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.scalar(select(Job.status).where(Job.job_id == job_id)), "failed")

    def test_workflow_cannot_advance_after_canonical_access_is_denied(self):
        from app.db.models import MediaWorkflow
        from app.workflows.service import advance_workflow

        self.provide_grant()
        with self.sessions() as db, db.begin():
            db.add(MediaWorkflow(workflow_id="workflow-fixture", tenant_id="tenant-one",
                                 user_id="user-one", status="queued", next_check_at=utc_now(),
                                 origin_session_id=self.session_id, origin_nexus_tenant_id=TENANT,
                                 submission_hash="fixture", definition={},
                                 steps={"image": {"status": "pending", "job_ids": []}}))
        self.provider.denied = True
        with (patch("app.workflows.service.SessionLocal", self.sessions),
              patch("app.workflows.service.submit_step") as submit):
            advance_workflow("workflow-fixture")
            submit.assert_not_called()
        with self.sessions() as db:
            row = db.get(MediaWorkflow, "workflow-fixture")
            self.assertEqual(row.status, "failed")
            self.assertEqual(row.steps["image"]["error"], "NEXUS_AUTHORIZATION_DENIED")


    def test_upload_rechecks_access_before_publishing_storage_locator(self):
        from io import BytesIO
        from PIL import Image

        self.provide_grant()
        image = BytesIO()
        Image.new("RGB", (1, 1)).save(image, format="PNG")
        writer = Mock()

        def put_bytes(**_):
            self.provider.denied = True
            return "local://upload-denied"

        writer.put_bytes.side_effect = put_bytes
        with (patch("app.artifacts.storage.selection.select_write_store", return_value=writer),
              patch("app.artifacts.orphans.discard_unpublished") as discard):
            response = self.client.post(ORIGIN + "/v2/artifacts/uploads",
                                        files={"file": ("fixture.png", image.getvalue(), "image/png")})
            self.assertEqual(response.status_code, 403)
            self.assertEqual(discard.call_args.args[0], "local://upload-denied")
        with self.sessions() as db:
            self.assertIsNone(db.scalar(select(Artifact).where(Artifact.storage_uri == "local://upload-denied")))


    def test_shared_callback_resolves_both_pending_flows_from_server_records(self):
        from secrets import token_urlsafe

        ordinary_state, ordinary_nonce, ordinary_verifier = token_urlsafe(32), token_urlsafe(32), token_urlsafe(64)
        with patch("app.api.auth_is.create_authorization_request", return_value=(
            ISSUER + "/oauth2/authorize", ordinary_state, ordinary_nonce, ordinary_verifier,
        )):
            login = self.client.get(ORIGIN + "/v2/auth/is/login", follow_redirects=False)
            self.assertEqual(login.status_code, 302)
        consumer_state = self.start()
        with patch("app.api.auth_is.exchange_authorization_code", side_effect=ValueError("synthetic")) as exchange:
            wrong_browser = self.client.get(ORIGIN + CALLBACK_PATH,
                params={"state": consumer_state, "code": "consumer-code", "flow": "login"},
                headers={"Cookie": f"ig_session={self.token}; ig_oidc_state={ordinary_state}"})
            self.assertEqual(wrong_browser.status_code, 403)
            exchange.assert_not_called()
            self.exchange_requests.assert_not_called()

            ordinary = self.client.get(ORIGIN + CALLBACK_PATH,
                params={"state": ordinary_state, "code": "ordinary-code", "flow": "consumer"})
            self.assertEqual(ordinary.status_code, 401)
            exchange.assert_called_once_with(code="ordinary-code", code_verifier=ordinary_verifier)
            self.exchange_requests.assert_not_called()
            self.assertEqual(self.callback(ordinary_state).status_code, 400)

            consumer = self.client.get(ORIGIN + CALLBACK_PATH,
                params={"state": consumer_state, "code": "consumer-code", "flow": "link"}, follow_redirects=False)
            self.assertEqual(consumer.status_code, 303)
            exchange.assert_called_once()
            self.assertEqual(self.exchange_requests.call_count, 2)

    def test_shadow_compares_without_changing_access_or_provider_admin_role(self):
        from app.db.models import TenantMembership

        with patch.dict("os.environ", {"NEXUS_TENANCY_MODE": "shadow"}):
            self.provide_grant()
            self.provider.role = "owner"
            with self.assertLogs("app.tenancy.governance", level="INFO") as observations:
                self.assertEqual(self.view().json()["membership"]["role"], "member")
                self.assertEqual(self.view("/v2/tenant/providers").status_code, 403)
                self.provider.denied = True
                self.assertEqual(self.view().status_code, 200)
                self.provider.denied, self.provider.outage = False, True
                self.assertEqual(self.view().status_code, 200)
            messages = " ".join(observations.output)
            self.assertIn("legacy=allow nexus=allow role_match=False", messages)
            self.assertIn("legacy=allow nexus=deny", messages)
            self.assertIn("legacy=allow nexus=unavailable", messages)
            self.provider.outage = False
            with self.sessions() as db, db.begin():
                db.delete(db.get(TenantMembership, ("tenant-one", "user-one")))
            with self.assertLogs("app.tenancy.governance", level="INFO") as denied:
                self.assertEqual(self.view().status_code, 403)
            self.assertIn("legacy=deny nexus=allow", " ".join(denied.output))
        self.assertEqual(self.view("/v2/tenant/providers").status_code, 200)
        self.assertEqual(self.view().json()["membership"]["role"], "admin")
        self.assertTrue(self.view().json()["nexus_consumer"])

    def test_missing_effective_context_or_invalid_mapping_denies_in_enforce(self):
        self.provide_grant()
        self.provider.hidden = True  # IS has one 404 for invisible/inactive/revoked/unentitled context.
        self.assertEqual(self.view().status_code, 403)
        self.provider.hidden = False
        with self.sessions() as db, db.begin():
            db.get(Tenant, "tenant-one").nexus_tenant_id = None
        self.assertEqual(self.view().status_code, 403)
        with self.sessions() as db, db.begin():
            db.get(Tenant, "tenant-one").status = "inactive"
        self.assertEqual(self.view().status_code, 404)

    def test_enforce_fails_closed_for_legacy_service_and_editor_delegation(self):
        from fastapi import HTTPException
        from app.editor import resolve_binding

        response = self.client.get(ORIGIN + "/v2/media/capabilities",
                                   headers={"Authorization": "Bearer synthetic"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "NEXUS_DELEGATION_UNAVAILABLE")
        with self.sessions() as db, self.assertRaises(HTTPException) as result:
            resolve_binding(db, None)
        self.assertEqual(result.exception.detail["code"], "NEXUS_DELEGATION_UNAVAILABLE")
