import json
import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

with patch.dict(os.environ, {"DATABASE_URL": "sqlite://"}):
    from app.auth.session import create_session, revoke_session
    from app.db.models import Tenant, TenantMembership, User, UserIdentity
    from app.tenancy.nexus import (
        ConsumerProfile, NexusDenied, NexusHTTP, NexusTenantAuthority, NexusUnavailable,
        SessionEvidence,
    )
    from app.tenancy.nexus_diagnostics import authorization_trace

PRIME = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
APP = "33333333-3333-4333-8333-333333333333"
OPERATION = "ig:tenant.access"
PROFILE = ConsumerProfile("https://auth.example.test/api/auth", APP, "ig-client", "staging",
                          "https://ig.example.test", frozenset({OPERATION}))
ACTOR = {"kind": "human", "issuer": PROFILE.issuer, "subject": "opaque-subject"}


class AuthorityTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        for model in (User, UserIdentity, Tenant, TenantMembership):
            model.__table__.create(engine)
        from app.db.models import UserSession
        UserSession.__table__.create(engine)
        self.db = self.enterContext(Session(engine))
        self.db.add_all([
            User(user_id="ig-user", email="identity@example.test"),
            UserIdentity(identity_id="is-id", user_id="ig-user", issuer=PROFILE.issuer, subject=ACTOR["subject"]),
            Tenant(tenant_id="old-prime", nexus_tenant_id=PRIME, slug="prime", name="Prime"),
            Tenant(tenant_id="old-other", nexus_tenant_id=OTHER, slug="other", name="Other"),
            TenantMembership(tenant_id="old-prime", user_id="ig-user", role="admin"),
        ])
        self.db.commit()
        self.session, self.token = create_session(self.db, user_id="ig-user")
        self.now = datetime.now(timezone.utc)
        self.store = Mock()
        self.store.get.return_value = SessionEvidence("is-id", self.now + timedelta(seconds=60), "fixture-token", Mock())
        self.transport = Mock()
        self.authority = NexusTenantAuthority(PROFILE, self.store, self.transport, lambda: self.now)

    def responses(self, **changes):
        self.transport.call.side_effect = [
            {"tenantId": PRIME, "actor": ACTOR, "membership": {"role": "member", "status": "active", "version": 2}},
            {"allowed": True, "code": "access_allowed", "actor": ACTOR, "tenantId": PRIME,
             "caller": {"clientId": PROFILE.client_id, "applicationId": APP, "environment": PROFILE.environment},
             "target": {"applicationId": APP, "operation": OPERATION}, "membershipVersion": 2,
             "decisionId": "44444444-4444-4444-8444-444444444444",
             "evaluatedAt": self.now.isoformat(), "validUntil": (self.now + timedelta(seconds=4)).isoformat(),
             **changes},
        ]

    def test_prime_uses_canonical_membership_and_stable_local_ownership(self):
        self.responses()
        decision = self.authority.authorize(self.db, self.token, "old-prime", OPERATION)
        self.assertEqual((decision.canonical_tenant_id, decision.local_tenant_id, decision.user_id, decision.role),
                         (PRIME, "old-prime", "ig-user", "member"))
        self.assertEqual(self.transport.call.call_args.args[3],
                         {"tenantId": PRIME, "applicationId": APP, "operation": OPERATION})
        with self.assertRaises(NexusDenied):
            decision.require_current(self.now + timedelta(seconds=4))

    def test_job_operations_are_outside_the_ig_consumer_grant(self):
        for operation in ("ig.job.read", "ig.job.execute"):
            with self.subTest(operation=operation), self.assertRaises(NexusDenied):
                self.authority.authorize(self.db, self.token, "old-prime", operation)
        self.transport.call.assert_not_called()

    def test_revocation_entitlement_suspension_and_mismatched_decision_deny(self):
        for changes in ({"allowed": False}, {"membershipVersion": 3}, {"tenantId": OTHER},
                        {"validUntil": self.now.isoformat()}, {"caller": {}},
                        {"target": {"applicationId": APP, "operation": "ig.job.read"}}):
            with self.subTest(changes=changes), self.assertRaises(NexusDenied):
                self.responses(**changes)
                self.authority.authorize(self.db, self.token, "old-prime", OPERATION)

    def test_valid_identity_without_membership_cannot_use_local_admin_role(self):
        self.transport.call.return_value = {}
        with self.assertRaises(NexusDenied):
            self.authority.authorize(self.db, self.token, "old-prime", OPERATION)
        self.transport.call.assert_called_once()

    def test_multiple_tenants_do_not_inherit_prime_decision(self):
        self.responses()
        with self.assertRaises(NexusDenied):
            self.authority.authorize(self.db, self.token, "old-other", OPERATION)
        self.assertEqual(self.transport.call.call_args.args[1], f"/tenants/{OTHER}/membership")

    def test_expired_evidence_and_unmapped_local_tenant_fail_without_network(self):
        original = self.store.get.return_value
        self.store.get.return_value = replace(original, expires_at=self.now)
        with self.assertRaises(NexusDenied):
            self.authority.authorize(self.db, self.token, "old-prime", OPERATION)
        self.store.get.return_value = original
        self.db.get(Tenant, "old-prime").nexus_tenant_id = None
        self.db.commit()
        with self.assertRaises(NexusDenied):
            self.authority.authorize(self.db, self.token, "old-prime", OPERATION)
        self.transport.call.assert_not_called()

    def test_worker_requires_current_session_and_decision(self):
        self.transport.call.side_effect = NexusUnavailable("fixture outage")
        with self.assertRaises(NexusUnavailable):
            self.authority.authorize_session(self.db, self.session.session_id, "old-prime", OPERATION)
        revoke_session(self.db, self.session)
        with self.assertRaises(NexusDenied):
            self.authority.authorize_session(self.db, self.session.session_id, "old-prime", OPERATION)

    def test_mapping_changed_during_decision_fails(self):
        self.responses()
        responses = self.transport.call.side_effect
        first, second = next(responses), next(responses)

        def call(method, *_):
            if method == "GET":
                return first
            self.db.get(Tenant, "old-prime").nexus_tenant_id = None
            self.db.commit()
            return second

        self.transport.call.side_effect = call
        with self.assertRaises(NexusDenied):
            self.authority.authorize(self.db, self.token, "old-prime", OPERATION)

    def test_decision_expiring_during_post_request_fences_is_logged(self):
        self.responses(validUntil=(self.now + timedelta(seconds=5)).isoformat())
        self.authority.clock = Mock(side_effect=[self.now, self.now, self.now + timedelta(seconds=5)])
        with (authorization_trace(None) as trace,
              self.assertLogs("app.tenancy.nexus_diagnostics", level="INFO") as captured):
            with self.assertRaises(NexusDenied):
                self.authority.authorize(self.db, self.token, "old-prime", OPERATION)
            trace.finish("deny")
        result = json.loads(captured.records[-1].getMessage().split(" ", 1)[1])
        self.assertEqual(result["reason_code"], "deadline_expired_during_fence")
        self.assertEqual(result["deadline_source"], "decision")
        self.assertEqual(result["remaining_ms"], 0)

    @patch("app.tenancy.nexus.requests.request")
    def test_http_nonce_retry_uses_pinned_audience_and_sanitizes_errors(self, request):
        first = Mock(status_code=401, headers={"DPoP-Nonce": "challenge"})
        second = Mock(status_code=503)
        request.side_effect = [self.enterContext(patch_response(first)), self.enterContext(patch_response(second))]
        evidence = self.store.get.return_value
        with self.assertRaises(NexusUnavailable):
            NexusHTTP(PROFILE).call("POST", "/access-decisions", evidence, {})
        url = "https://auth.example.test/api/nexus/v1/access-decisions"
        self.assertEqual(evidence.proof.call_args.args, ("POST", url, "challenge"))
        self.assertEqual(request.call_args.args, ("POST", url))
        self.assertFalse(request.call_args.kwargs["allow_redirects"])
        self.assertEqual(request.call_args.kwargs["headers"]["Origin"], PROFILE.origin)


def patch_response(response):
    from contextlib import nullcontext
    return nullcontext(nullcontext(response))
