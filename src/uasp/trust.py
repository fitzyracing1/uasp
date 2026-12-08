"""Trust store: the approved publisher public keys for seeds."""
from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from .signing import fingerprint

TRUST_FILENAME = "uasp-trust.json"


class TrustError(ValueError):
    pass


@dataclass(frozen=True)
class TrustedKey:
    public_key: str
    name: str = ""
    note: str = ""

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.public_key)


class TrustStore:
    def __init__(self, keys: list[TrustedKey] | None = None, source: str = "") -> None:
        self._keys = {k.public_key: k for k in (keys or [])}
        self.source = source

    def __len__(self) -> int:
        return len(self._keys)

    def keys(self) -> tuple[TrustedKey, ...]:
        return tuple(self._keys.values())

    def is_trusted(self, public_key_b64: str | None) -> bool:
        return public_key_b64 is not None and public_key_b64 in self._keys

    def get(self, public_key_b64: str) -> TrustedKey | None:
        return self._keys.get(public_key_b64)

    def to_document(self) -> dict:
        return {
            "version": 1,
            "keys": [
                {"public_key": k.public_key, "fingerprint": k.fingerprint, "name": k.name, "note": k.note}
                for k in self._keys.values()
            ],
        }


def trust_store_from_document(doc: dict, source: str = "<dict>") -> TrustStore:
    if not isinstance(doc, dict) or not isinstance(doc.get("keys"), list):
        raise TrustError(f"{source}: trust store must be an object with a 'keys' list")
    keys = []
    for i, item in enumerate(doc["keys"]):
        if not isinstance(item, dict) or not isinstance(item.get("public_key"), str):
            raise TrustError(f"{source}: keys[{i}] must be an object with a 'public_key'")
        keys.append(TrustedKey(item["public_key"], str(item.get("name", "")), str(item.get("note", ""))))
    return TrustStore(keys, source)


def load_trust_store(path: str | Path) -> TrustStore:
    p = Path(path)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TrustError(f"trust store not found: {p}") from exc
    except json.JSONDecodeError as exc:
        raise TrustError(f"{p}: invalid JSON: {exc.msg}") from exc
    return trust_store_from_document(doc, str(p))


def bundled_trust_store() -> TrustStore:
    raw = resources.files("uasp").joinpath("data", "trusted_keys.json").read_text(encoding="utf-8")
    return trust_store_from_document(json.loads(raw), "bundled:trusted_keys.json")
