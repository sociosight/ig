"""Prepare public registration material for an IG OAuth Consumer assertion key."""

import argparse
import base64
from contextlib import contextmanager
from getpass import getpass, GetPassWarning
import hashlib
import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from time import time
from uuid import uuid4
import warnings

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import jwt


def _base64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def public_registration(key: ec.EllipticCurvePrivateKey) -> dict:
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("Expected a P-256 client assertion key")
    coordinates = key.public_key().public_numbers()
    public_jwk = {
        "crv": "P-256",
        "kty": "EC",
        "x": _base64url(coordinates.x.to_bytes(32, "big")),
        "y": _base64url(coordinates.y.to_bytes(32, "big")),
    }
    canonical = json.dumps(public_jwk, sort_keys=True, separators=(",", ":")).encode("ascii")
    thumbprint = _base64url(hashlib.sha256(canonical).digest())
    public_jwk.update(kid=f"ig-consumer-{thumbprint}", alg="ES256", use="sig")

    # Round trip through the exported public JWK using an isolated assertion.
    audience = "https://issuer.invalid/api/auth/oauth2/token"
    client_id = "ig-key-check"
    now = int(time())
    assertion = jwt.encode(
        {"iss": client_id, "sub": client_id, "aud": audience, "iat": now,
         "exp": now + 60, "jti": str(uuid4())},
        key, algorithm="ES256", headers={"kid": public_jwk["kid"]},
    )
    jwt.decode(assertion, jwt.PyJWK.from_dict(public_jwk).key, algorithms=["ES256"],
               audience=audience, issuer=client_id, subject=client_id)
    return {"jwks": {"keys": [public_jwk]}, "rfc7638_sha256": thumbprint}


def _private_key_path(path: Path) -> Path:
    directory = path.parent.resolve(strict=True)
    info = directory.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("Use a persistent, user-owned 0700 private directory")
    git_markers = (parent / ".git" for parent in (directory, *directory.parents))
    if any(marker.is_file() or (marker / "HEAD").is_file() for marker in git_markers):
        raise ValueError("Store the assertion key outside Git working trees")
    return directory / path.name


@contextmanager
def _private_key_reader(path: Path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as private_file:
        info = os.fstat(private_file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError("Use a user-owned 0600 regular key file")
        yield private_file


def generate(path: Path, password: bytes) -> dict:
    path = _private_key_path(path)
    with NamedTemporaryFile(dir=path.parent) as private_file:
        key = ec.generate_private_key(ec.SECP256R1())
        registration = public_registration(key)
        private_file.write(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(password),
        ))
        private_file.flush()
        os.fsync(private_file.fileno())
        os.link(private_file.name, path)  # Publish atomically and refuse overwrites.
    return registration


def read_registration(path: Path, password: bytes) -> dict:
    with _private_key_reader(_private_key_path(path)) as private_file:
        key = serialization.load_pem_private_key(private_file.read(), password=password)
    return public_registration(key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "inspect"))
    parser.add_argument("private_key", type=Path, help="Encrypted PKCS#8 path in a private directory")
    args = parser.parse_args()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            password = getpass("Assertion key passphrase: ").encode("utf-8")
            if not password:
                parser.error("A passphrase is required")
            if args.action == "generate" and getpass("Confirm passphrase: ").encode("utf-8") != password:
                parser.error("Passphrases differ")
        prepare = generate if args.action == "generate" else read_registration
        registration = prepare(args.private_key, password)
    except FileExistsError:
        parser.exit(1, "Key already exists. Use inspect to read its public registration.\n")
    except (OSError, ValueError, TypeError, jwt.PyJWTError, GetPassWarning, EOFError):
        parser.exit(1, "Key preparation failed. Check the private path, file permissions, and passphrase.\n")
    print(json.dumps(registration, indent=2))


if __name__ == "__main__":
    main()
