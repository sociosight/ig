import base64
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
import unittest
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import jwt

from app.ops.nexus_consumer_keys import generate, public_registration, read_registration


AUDIENCE = "https://auth.example.test/api/auth/oauth2/token"
CLIENT = "ig-test-client"
PASSWORD = b"test fixture passphrase"


def verify(assertion, jwks, audience=AUDIENCE):
    signing_key = jwt.PyJWKSet.from_dict(jwks)[jwt.get_unverified_header(assertion)["kid"]]
    return jwt.decode(assertion, signing_key.key, algorithms=["ES256"], audience=audience,
                      issuer=CLIENT, subject=CLIENT,
                      options={"require": ["iss", "sub", "aud", "iat", "exp", "jti"]})


def sign(key, kid, audience=AUDIENCE):
    now = int(time())
    return jwt.encode({"iss": CLIENT, "sub": CLIENT, "aud": audience, "iat": now, "exp": now + 60,
                       "jti": str(uuid4())}, key, algorithm="ES256", headers={"kid": kid})


class ConsumerKeyTests(unittest.TestCase):
    def setUp(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.jwks = public_registration(self.key)["jwks"]
        self.kid = self.jwks["keys"][0]["kid"]

    def test_public_jwk_structure_thumbprint_and_es256_verification(self):
        (public,) = self.jwks["keys"]
        self.assertEqual(set(public), {"kty", "crv", "x", "y", "alg", "kid", "use"})
        self.assertEqual((public["kty"], public["crv"], public["alg"], public["use"]),
                         ("EC", "P-256", "ES256", "sig"))
        for field in ("x", "y"):
            self.assertRegex(public[field], r"^[A-Za-z0-9_-]{43}$")
            self.assertEqual(len(base64.urlsafe_b64decode(public[field] + "=")), 32)
        canonical = f'{{"crv":"P-256","kty":"EC","x":"{public["x"]}","y":"{public["y"]}"}}'
        thumbprint = base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).decode().rstrip("=")
        self.assertEqual(public_registration(self.key)["rfc7638_sha256"], thumbprint)
        self.assertEqual(self.kid, f"ig-consumer-{thumbprint}")
        first, second = (verify(sign(self.key, self.kid), self.jwks) for _ in range(2))
        self.assertNotEqual(first["jti"], second["jti"])
        with self.assertRaises(ValueError):
            public_registration(ec.generate_private_key(ec.SECP384R1()))

    def test_wrong_key_and_wrong_audience_rejected(self):
        unrelated_key = ec.generate_private_key(ec.SECP256R1())
        with self.assertRaises(jwt.InvalidSignatureError):
            verify(sign(unrelated_key, self.kid), self.jwks)
        with self.assertRaises(jwt.InvalidAudienceError):
            verify(sign(self.key, self.kid, "https://auth.example.test/api/nexus/v1"), self.jwks)

    def test_rotation_with_overlap_then_removal(self):
        replacement = ec.generate_private_key(ec.SECP256R1())
        replacement_jwks = public_registration(replacement)["jwks"]
        replacement_kid = replacement_jwks["keys"][0]["kid"]
        self.assertNotEqual(replacement_kid, self.kid)
        both = {"keys": self.jwks["keys"] + replacement_jwks["keys"]}
        old_assertion = sign(self.key, self.kid)
        new_assertion = sign(replacement, replacement_kid)
        self.assertEqual(verify(old_assertion, both)["sub"], CLIENT)
        self.assertEqual(verify(new_assertion, both)["sub"], CLIENT)
        with self.assertRaises(KeyError):
            verify(old_assertion, replacement_jwks)
        self.assertEqual(verify(new_assertion, replacement_jwks)["sub"], CLIENT)

    def test_encrypted_custody_and_stable_readback(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "assertion.pem"
            registration = generate(path, PASSWORD)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertTrue(path.read_bytes().startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----"))
            with self.assertRaises(TypeError):
                serialization.load_pem_private_key(path.read_bytes(), password=None)
            self.assertEqual(read_registration(path, PASSWORD), registration)
            with self.assertRaises(FileExistsError):
                generate(path, PASSWORD)
            self.assertEqual(read_registration(path, PASSWORD), registration)
            symlink = Path(directory) / "symlink.pem"
            symlink.symlink_to(path)
            with self.assertRaises(OSError):
                read_registration(symlink, PASSWORD)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                read_registration(path, PASSWORD)

    def test_generation_refuses_repository_paths(self):
        with TemporaryDirectory() as directory:
            git_dir = Path(directory) / ".git"
            git_dir.mkdir()
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
            with self.assertRaises(ValueError):
                generate(Path(directory) / "assertion.pem", PASSWORD)
