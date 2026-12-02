"""ES256 keys and proofs shared by the Consumer backend and public key tooling."""

import base64
import hashlib
import json
import os
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import jwt


def base64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def hash_b64(raw: str) -> str:
    return base64url(hashlib.sha256(raw.encode("ascii")).digest())


def p256_key(key) -> ec.EllipticCurvePrivateKey:
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("Expected a P-256 private key")
    return key


def public_jwk(key) -> dict[str, str]:
    point = p256_key(key).public_key().public_numbers()
    return {"crv": "P-256", "kty": "EC",
            "x": base64url(point.x.to_bytes(32, "big")), "y": base64url(point.y.to_bytes(32, "big"))}


def thumbprint(jwk: dict[str, str]) -> str:
    members = {name: jwk[name] for name in ("crv", "kty", "x", "y")}
    return hash_b64(json.dumps(members, sort_keys=True, separators=(",", ":")))


def assertion_jwk(key) -> dict[str, str]:
    jwk = public_jwk(key)
    return {**jwk, "kid": f"ig-consumer-{thumbprint(jwk)}", "alg": "ES256", "use": "sig"}


def load_p256_pem(pem: str) -> ec.EllipticCurvePrivateKey:
    if not pem.startswith("-----BEGIN PRIVATE KEY-----\n"):
        raise ValueError("Expected a PKCS#8 PEM")
    return p256_key(serialization.load_pem_private_key(pem.encode("ascii"), password=None))


def configured_assertion_key() -> ec.EllipticCurvePrivateKey:
    return load_p256_pem(os.environ["IG_NEXUS_ASSERTION_PKCS8"])


def client_assertion(key, client_id: str, audience: str) -> str:
    now = int(time())
    claims = {"iss": client_id, "sub": client_id, "aud": audience, "iat": now,
              "exp": now + 60, "jti": str(uuid4())}
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": assertion_jwk(key)["kid"]})


def dpop_proof(key, method: str, url: str, nonce: str | None, *, access_token: str | None = None) -> str:
    target = urlsplit(url)
    claims = {"htm": method.upper(), "htu": target._replace(query="", fragment="").geturl(),
              "iat": int(time()), "jti": str(uuid4())}
    if nonce is not None:
        claims["nonce"] = nonce
    if access_token is not None:
        claims["ath"] = hash_b64(access_token)
    return jwt.encode(claims, key, algorithm="ES256",
                      headers={"typ": "dpop+jwt", "jwk": public_jwk(key)})
