from time import time
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
import jwt
from sqlalchemy import select

from tests.test_media_job_contracts import MediaJobTestCase
from app.auth.is_oidc import create_pkce_challenge, get_oidc_discovery
from app.auth.session import get_session_by_token, is_session_active
from app.db.models import TenantMembership, TenantSettings, UserIdentity


class IsOidcLoginTests(MediaJobTestCase):
    def test_existing_code_pkce_login_binds_issuer_and_subject_and_creates_ig_session(self):
        self.exercise_login(legacy=True)

    def test_consumer_mode_keeps_human_oidc_and_does_not_depend_on_local_admission(self):
        self.enterContext(patch.dict("os.environ", {
            "NEXUS_TENANCY_MODE": "consumer",
            "IG_NEXUS_ISSUER": "https://is.example.test/api/auth",
            "IG_NEXUS_ENVIRONMENT": "staging", "IG_NEXUS_BFF_ORIGIN": "https://testserver",
            "IG_NEXUS_CLIENT_ID": "fixture-consumer",
            "IG_NEXUS_APPLICATION_ID": "12345678-1234-4234-8234-123456789012",
            "IG_NEXUS_CANONICAL_TENANT_ID": "22345678-1234-4234-8234-123456789012",
        }))
        self.exercise_login(legacy=False)

    def exercise_login(self, *, legacy):
        origin = "https://testserver"
        callback = f"{origin}/v2/auth/is/callback"
        issuer = "https://is.example.test/api/auth"
        discovery = {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/oauth2/authorize",
            "token_endpoint": f"{issuer}/oauth2/token",
            "userinfo_endpoint": f"{issuer}/oauth2/userinfo",
            "jwks_uri": f"{issuer}/jwks",
            "id_token_signing_alg_values_supported": ["ES256"],
        }
        discovery_url = f"{issuer}/.well-known/openid-configuration"
        profile = {"sub": "fixture-subject", "email": "oidc-fixture@example.test"}
        env = {"IS_OIDC_REDIRECT_URI": callback, "IS_OIDC_CLIENT_ID": "legacy-ig",
               "IS_OIDC_CLIENT_SECRET": "legacy-fixture-secret", "IS_OIDC_POST_LOGIN_REDIRECT": "/",
               "IS_OIDC_DISCOVERY_URL": discovery_url}
        self.enterContext(patch.dict("os.environ", env))
        get_oidc_discovery.cache_clear()
        self.addCleanup(get_oidc_discovery.cache_clear)
        provider_get = self.enterContext(patch("app.auth.is_oidc.requests.get", side_effect=lambda url, **_: Mock(
            json=Mock(return_value={discovery_url: discovery, discovery["userinfo_endpoint"]: profile}[url]))))
        with self.sessions() as db, db.begin():
            db.add(TenantSettings(tenant_id="tenant-one", allow_self_registration=legacy))

        login = self.client.get(f"{origin}/v2/auth/is/login", follow_redirects=False)
        self.assertEqual(login.status_code, 302)
        params = parse_qs(urlsplit(login.headers["location"]).query)
        verifier = self.client.cookies["ig_oidc_verifier"]
        self.assertEqual(params["redirect_uri"], [callback])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["code_challenge"], [create_pkce_challenge(verifier)])
        self.assertEqual(params["scope"], ["openid profile email"])

        key = ec.generate_private_key(ec.SECP256R1())
        now = int(time())
        id_token = jwt.encode({"iss": issuer, "sub": profile["sub"], "aud": "legacy-ig",
                               "nonce": params["nonce"][0], "iat": now, "exp": now + 60},
                              key, algorithm="ES256")
        post = self.enterContext(patch("app.auth.is_oidc.requests.post", return_value=Mock(
            json=Mock(return_value={"id_token": id_token, "access_token": "fixture-userinfo-token"}))))
        jwks = self.enterContext(patch("app.auth.is_oidc.PyJWKClient"))
        jwks.return_value.get_signing_key_from_jwt.return_value.key = key.public_key()

        bad = self.client.get(callback, params={"code": "fixture-code", "state": "wrong"})
        self.assertEqual(bad.status_code, 400)
        post.assert_not_called()
        response = self.client.get(callback, params={"code": "fixture-code", "state": params["state"][0]},
                                   follow_redirects=False)
        self.assertEqual(response.status_code, 302, response.text)
        post.assert_called_once_with(discovery["token_endpoint"], auth=("legacy-ig", "legacy-fixture-secret"),
                                     data={"grant_type": "authorization_code", "code": "fixture-code",
                                           "redirect_uri": callback, "code_verifier": verifier}, timeout=15)
        provider_get.assert_called_with(discovery["userinfo_endpoint"],
                                       headers={"Authorization": "Bearer fixture-userinfo-token"}, timeout=10)
        with self.sessions() as db:
            identity = db.scalar(select(UserIdentity).where(UserIdentity.issuer == issuer,
                                                            UserIdentity.subject == profile["sub"]))
            session = get_session_by_token(db, response.cookies["ig_session"])
            self.assertTrue(is_session_active(session))
            self.assertEqual(session.user_id, identity.user_id)
            self.assertEqual(session.oidc_identity_id, identity.identity_id)
            membership = db.get(TenantMembership, ("tenant-one", identity.user_id))
            self.assertEqual(membership is not None, legacy)
