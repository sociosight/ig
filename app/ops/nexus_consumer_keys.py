"""Prepare public registration material for an IG OAuth Consumer assertion key."""

import argparse
from contextlib import contextmanager
from getpass import getpass, GetPassWarning
import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
import warnings

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import jwt


from app.auth.nexus_crypto import assertion_jwk, client_assertion, configured_assertion_key, thumbprint


def public_registration(key: ec.EllipticCurvePrivateKey) -> dict:
    public_jwk = assertion_jwk(key)
    # Round trip through the exported JWK with an assertion local to this process.
    audience = "https://issuer.invalid/api/auth/oauth2/token"
    client_id = "ig-key-check"
    assertion = client_assertion(key, client_id, audience)
    jwt.decode(assertion, jwt.PyJWK.from_dict(public_jwk).key, algorithms=["ES256"],
               audience=audience, issuer=client_id, subject=client_id)
    return {"jwks": {"keys": [public_jwk]}, "rfc7638_sha256": thumbprint(public_jwk)}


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
    parser.add_argument("action", choices=("generate", "inspect", "configured"))
    parser.add_argument("private_key", type=Path, nargs="?", help="Encrypted PKCS#8 path in a private directory")
    args = parser.parse_args()
    if args.action == "configured":
        if args.private_key is not None:
            parser.error("configured reads the IG backend secret")
        try:
            print(json.dumps(public_registration(configured_assertion_key()), indent=2))
        except (KeyError, ValueError, TypeError, jwt.PyJWTError):
            parser.exit(1, "Configured IG assertion key is unavailable or invalid.\n")
        return
    if args.private_key is None:
        parser.error("generate and inspect require a private key path")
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
