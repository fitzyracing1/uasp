"""Canonical JSON for hashing and signing.

UASP canonical form: UTF-8 JSON with keys sorted, no insignificant
whitespace, non-ASCII characters kept as-is. This matches RFC 8785 (JCS)
for documents whose numbers are integers, which UASP seeds must be.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


class CanonicalError(ValueError):
    pass


def _check(value: Any, path: str = "$") -> None:
    if isinstance(value, float):
        raise CanonicalError(f"{path}: floating-point numbers are not allowed in canonical JSON")
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise CanonicalError(f"{path}: object keys must be strings")
            _check(v, f"{path}.{k}")
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _check(v, f"{path}[{i}]")
    elif value is not None and not isinstance(value, (str, int, bool)):
        raise CanonicalError(f"{path}: unsupported type {type(value).__name__}")


def canonical_bytes(obj: Any) -> bytes:
    _check(obj)
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
