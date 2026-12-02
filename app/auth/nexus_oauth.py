"""Dedicated IS resource-only authorization code client."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import re
from time import monotonic
from urllib.parse import urlencode

from cryptography.fernet import Fernet, MultiFernet
import jwt
import requests

from app.auth.nexus_crypto import client_assertion, configured_assertion_key, dpop_proof, hash_b64, public_jwk, thumbprint
from app.tenancy.nexus import ConsumerProfile, NexusDenied, NexusUnavailable, canonical_uuid

OPERATION = "ig:tenant.access"
SCOPES = ("nexus:tenants:read", "nexus:membership:self", "nexus:entitlements:read", "nexus:access:evaluate")
CALLBACK_PATH = "/v2/auth/nexus/callback"
AUTHORIZE_PATH = "/v2/auth/nexus/authorize"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"


@dataclass(frozen=True)
class NexusConfiguration:
    profile: ConsumerProfile
    tenant_id: str

    @property
    def callback(self) -> str:
        return self.profile.origin + CALLBACK_PATH

    @property
    def binding(self) -> str:
        p = self.profile
        return hash_b64(json.dumps([p.issuer, p.resource, p.application_id, p.client_id, p.environment,
                                    self.callback, self.tenant_id], ensure_ascii=True))


def configuration() -> NexusConfiguration:
    try:
        profile = ConsumerProfile(
            issuer=os.environ["IG_NEXUS_ISSUER"], application_id=os.environ["IG_NEXUS_APPLICATION_ID"],
            client_id=os.environ["IG_NEXUS_CLIENT_ID"], environment=os.environ["IG_NEXUS_ENVIRONMENT"],
            origin=os.environ["IG_NEXUS_BFF_ORIGIN"], operations=frozenset({OPERATION}),
        )
        tenant = os.environ["IG_NEXUS_CANONICAL_TENANT_ID"]
        if not canonical_uuid(tenant):
            raise ValueError
        if profile.environment == "production" and (
            os.getenv("VERCEL_ENV") in {"preview", "development"}
            or profile.issuer != "https://auth.castleworld.app/api/auth" or profile.origin != "https://ig-rust.vercel.app"
        ):
            raise ValueError
        return NexusConfiguration(profile, tenant)
    except (KeyError, ValueError):
        raise NexusUnavailable("Nexus Consumer configuration unavailable") from None


def custody_cipher() -> MultiFernet:
    try:
        return MultiFernet([Fernet(value.strip().encode("ascii"))
                            for value in os.environ["IG_NEXUS_SESSION_ENCRYPTION_KEYS"].split(",")])
    except (KeyError, ValueError):
        raise NexusUnavailable("Nexus Consumer custody unavailable") from None


def assertion_key():
    try:
        return configured_assertion_key()
    except (KeyError, TypeError, ValueError):
        raise NexusUnavailable("Nexus Consumer signer unavailable") from None


def authorization_url(config: NexusConfiguration, *, state: str, verifier: str, sender_key) -> str:
    return config.profile.issuer + "/oauth2/authorize?" + urlencode({
        "response_type": "code", "client_id": config.profile.client_id, "redirect_uri": config.callback,
        "scope": " ".join(SCOPES), "resource": config.profile.resource, "state": state,
        "code_challenge": hash_b64(verifier), "code_challenge_method": "S256",
        "dpop_jkt": thumbprint(public_jwk(sender_key)),
    })


def _json_response(response, deadline) -> dict:
    body = bytearray()
    for chunk in response.iter_content(4096):
        body.extend(chunk)
        if len(body) > 32768 or monotonic() >= deadline:
            raise ValueError
    value = json.loads(body)
    if not isinstance(value, dict):
        raise ValueError
    return value


def exchange_code(config: NexusConfiguration, *, code: str, verifier: str, subject: str,
                  sender_key) -> tuple[str, datetime]:
    endpoint = config.profile.issuer + "/oauth2/token"
    key = assertion_key()
    nonce = None
    deadline = monotonic() + 15
    try:
        with requests.Session() as http:
            http.trust_env = False
            for _ in range(2):
                form = {"grant_type": "authorization_code", "client_id": config.profile.client_id,
                        "code": code, "redirect_uri": config.callback, "code_verifier": verifier,
                        "resource": config.profile.resource, "client_assertion_type": ASSERTION_TYPE,
                        "client_assertion": client_assertion(key, config.profile.client_id, endpoint)}
                headers = {"DPoP": dpop_proof(sender_key, "POST", endpoint, nonce), "Accept": "application/json"}
                with http.post(endpoint, data=form, headers=headers, timeout=(2, 5), allow_redirects=False,
                               stream=True) as response:
                    status = response.status_code
                    if status not in (200, 400, 401, 403):
                        raise NexusUnavailable("Nexus token endpoint unavailable")
                    value = _json_response(response, deadline)
                    challenge = response.headers.get("DPoP-Nonce", "")
                    if (nonce is None and status in (400, 401) and value.get("error") == "use_dpop_nonce"
                            and re.fullmatch(r"[!-~]{1,512}", challenge)):
                        nonce = challenge
                        continue
                    if status != 200:
                        raise NexusDenied("Nexus authorization was rejected")
                    break
            token = value.get("access_token")
            token_type = value.get("token_type")
            if (not isinstance(token, str) or len(token) > 16384
                    or not isinstance(token_type, str) or token_type.lower() != "dpop" or "refresh_token" in value):
                raise NexusDenied("Unexpected Nexus credential")
            with http.get(config.profile.issuer + "/jwks", timeout=(2, 5), allow_redirects=False,
                          stream=True, headers={"Accept": "application/json"}) as response:
                if response.status_code != 200:
                    raise NexusUnavailable("Nexus issuer keys unavailable")
                jwks = _json_response(response, deadline)
    except (requests.RequestException, ValueError, RecursionError):
        raise NexusUnavailable("Nexus OAuth exchange unavailable") from None
    return token, _verify_token(config, token, jwks, subject, sender_key)


def _verify_token(config, token, jwks, subject, sender_key):
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if header.get("typ") != "at+jwt" or header.get("alg") != "EdDSA" or not isinstance(kid, str) or not kid:
            raise ValueError
        (public_key,) = [jwk for jwk in jwks["keys"] if jwk["kid"] == kid]
        if public_key.get("kty") != "OKP" or public_key.get("crv") != "Ed25519" or "d" in public_key:
            raise ValueError
        claims = jwt.decode(token, jwt.PyJWK.from_dict(public_key, algorithm="EdDSA").key,
                            algorithms=["EdDSA"], issuer=config.profile.issuer, audience=config.profile.resource,
                            subject=subject, options={"strict_aud": True, "require": [
                                "iss", "sub", "aud", "iat", "exp", "jti", "sid", "client_id", "scope", "cnf",
                            ]})
        scopes = claims["scope"].split(" ")
        if (claims["client_id"] != config.profile.client_id
                or claims["cnf"] != {"jkt": thumbprint(public_jwk(sender_key))}
                or len(scopes) != len(SCOPES) or set(scopes) != set(SCOPES)
                or type(claims["exp"]) is not int or type(claims["iat"]) is not int
                or not 0 < claims["exp"] - claims["iat"] <= 300
                or not all(isinstance(claims[k], str) and 0 < len(claims[k]) <= 2048 for k in ("jti", "sid"))
                or "act" in claims or "urn:nexus:authorization:v1" in claims):
            raise ValueError
        return datetime.fromtimestamp(claims["exp"], tz=timezone.utc)
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        raise NexusDenied("Nexus token does not match authorization") from None
