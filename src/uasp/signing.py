"""Ed25519 signing and verification of seeds."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .loader import SIGNATURE_FIELD, LoadedSeed

ALGORITHM = "ed25519"
# Domain separation: a seed signature can never be replayed as some other kind of signature.
DOMAIN = b"uasp-seed-v1\x00"


class SigningError(RuntimeError):
    pass


def _b64e(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _b64d(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"), validate=True)


def public_key_bytes(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)


def fingerprint(public_key_b64: str) -> str:
    """Short, stable id for a public key: 'ed25519:' + first 16 hex of sha256(raw key)."""
    return "ed25519:" + hashlib.sha256(_b64d(public_key_b64)).hexdigest()[:16]


def generate_private_key(path: str | Path) -> tuple[Path, str]:
    """Create a new Ed25519 private key file with 0600 permissions.

    Refuses to overwrite an existing file. Returns (path, public_key_b64).
    The private key is never returned as text and never printed.
    """
    p = Path(path)
    if p.exists():
        raise SigningError(f"refusing to overwrite existing key file: {p}")
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    os.chmod(p, 0o600)
    return p, _b64e(public_key_bytes(key.public_key()))


def load_private_key(path: str | Path) -> Ed25519PrivateKey:
    p = Path(path)
    mode = p.stat().st_mode & 0o777
    if mode & 0o077:
        raise SigningError(
            f"private key {p} is readable by others (mode {mode:o}); run: chmod 600 {p}"
        )
    key = ser.load_pem_private_key(p.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SigningError(f"{p} is not an Ed25519 private key")
    return key


def signing_payload(loaded: LoadedSeed) -> bytes:
    return DOMAIN + loaded.canonical


def sign_document(doc: dict[str, Any], key: Ed25519PrivateKey, source: str = "<dict>") -> dict[str, Any]:
    """Return a copy of the seed document with a fresh signature (old signature replaced)."""
    content = {k: v for k, v in doc.items() if k != SIGNATURE_FIELD}
    loaded = LoadedSeed(seed=None, document=content, source=source)  # type: ignore[arg-type]
    sig = key.sign(signing_payload(loaded))
    out = dict(content)
    out[SIGNATURE_FIELD] = {
        "algorithm": ALGORITHM,
        "public_key": _b64e(public_key_bytes(key.public_key())),
        "value": _b64e(sig),
    }
    return out


def dump_document(doc: dict[str, Any]) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def verify_signature(loaded: LoadedSeed) -> tuple[bool, str]:
    """Check the embedded signature over the canonical content.

    Returns (ok, reason). Does NOT check whether the signer is trusted.
    """
    sig = loaded.signature
    if sig is None:
        return False, "unsigned"
    if sig.get("algorithm") != ALGORITHM:
        return False, f"unsupported signature algorithm {sig.get('algorithm')!r}"
    try:
        pub_raw = _b64d(sig["public_key"])
        sig_raw = _b64d(sig["value"])
        pub = Ed25519PublicKey.from_public_bytes(pub_raw)
        pub.verify(sig_raw, signing_payload(loaded))
    except (InvalidSignature, KeyError, ValueError, TypeError):
        return False, "invalid signature (seed was changed after signing, or the signature is corrupt)"
    return True, "signature valid"


def signer_public_key(loaded: LoadedSeed) -> str | None:
    sig = loaded.signature
    return sig.get("public_key") if sig else None
