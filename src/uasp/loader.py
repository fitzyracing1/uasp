"""Load and validate seeds from .seed.json files and folders."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Iterable

from .canonical import canonical_bytes, sha256_hex
from .models import Seed

SEED_SUFFIX = ".seed.json"
SIGNATURE_FIELD = "signature"
MAX_SEED_BYTES = 64 * 1024

SEED_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
PERMISSION_RE = re.compile(r"^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*$")

SEED_FIELDS = {
    "seed_id", "version", "description", "instructions", "tags",
    "required_permissions", "inputs", "triggers", "category",
}
TOP_LEVEL_FIELDS = SEED_FIELDS | {SIGNATURE_FIELD}


class SeedValidationError(ValueError):
    """A seed file is unreadable or does not match the seed format."""

    def __init__(self, source: str, errors: list[str]) -> None:
        self.source = source
        self.errors = errors
        super().__init__(f"{source}: " + "; ".join(errors))


@dataclass(frozen=True)
class LoadedSeed:
    """A validated seed plus its raw document (signature included) and origin."""

    seed: Seed
    document: dict[str, Any]
    source: str

    @property
    def signature(self) -> dict[str, Any] | None:
        sig = self.document.get(SIGNATURE_FIELD)
        return sig if isinstance(sig, dict) else None

    @property
    def content(self) -> dict[str, Any]:
        """The seed content that is hashed and signed (everything but the signature)."""
        return {k: v for k, v in self.document.items() if k != SIGNATURE_FIELD}

    @property
    def canonical(self) -> bytes:
        return canonical_bytes(self.content)

    @property
    def sha256(self) -> str:
        return sha256_hex(self.canonical)


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SeedValidationError("<json>", [f"duplicate key {k!r}"])
        out[k] = v
    return out


def parse_seed_bytes(data: bytes, source: str = "<bytes>") -> dict[str, Any]:
    if len(data) > MAX_SEED_BYTES:
        raise SeedValidationError(
            source, [f"file is {len(data)} bytes; the limit is {MAX_SEED_BYTES} bytes"]
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SeedValidationError(source, [f"not valid UTF-8: {exc}"]) from exc
    try:
        doc = json.loads(text, object_pairs_hook=_no_duplicates)
    except SeedValidationError as exc:
        raise SeedValidationError(source, exc.errors) from exc
    except json.JSONDecodeError as exc:
        raise SeedValidationError(source, [f"invalid JSON: {exc.msg} (line {exc.lineno})"]) from exc
    if not isinstance(doc, dict):
        raise SeedValidationError(source, ["top level must be a JSON object"])
    return doc


def _str_list(doc: dict, key: str, errors: list[str], *, max_items: int, max_len: int) -> None:
    val = doc.get(key)
    if val is None:
        return
    if not isinstance(val, list):
        errors.append(f"{key} must be a list of strings")
        return
    if len(val) > max_items:
        errors.append(f"{key} has {len(val)} items; the limit is {max_items}")
    for i, item in enumerate(val):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{key}[{i}] must be a non-empty string")
        elif len(item) > max_len:
            errors.append(f"{key}[{i}] is {len(item)} characters; the limit is {max_len}")


def validate_document(doc: dict[str, Any]) -> list[str]:
    """Return a list of human-readable problems (empty if the seed is valid)."""
    errors: list[str] = []
    unknown = sorted(set(doc) - TOP_LEVEL_FIELDS)
    if unknown:
        errors.append("unknown field(s): " + ", ".join(unknown))

    for key in ("seed_id", "version", "description"):
        val = doc.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{key} is required and must be a non-empty string")
    sid = doc.get("seed_id")
    if isinstance(sid, str) and sid.strip() and not SEED_ID_RE.match(sid):
        errors.append("seed_id must match ^[a-z0-9][a-z0-9-]{0,63}$ (lowercase, digits, hyphens)")
    ver = doc.get("version")
    if isinstance(ver, str) and ver.strip() and not VERSION_RE.match(ver):
        errors.append("version must be semantic, e.g. 1.0.0")
    desc = doc.get("description")
    if isinstance(desc, str) and len(desc) > 500:
        errors.append("description is longer than 500 characters")

    instr = doc.get("instructions")
    if not isinstance(instr, list) or not instr:
        errors.append("instructions is required and must be a non-empty list of strings")
    else:
        _str_list(doc, "instructions", errors, max_items=100, max_len=2000)
    _str_list(doc, "tags", errors, max_items=50, max_len=64)
    _str_list(doc, "triggers", errors, max_items=30, max_len=200)
    cat = doc.get("category")
    if cat is not None and (not isinstance(cat, str) or not SEED_ID_RE.match(cat)):
        errors.append("category must match ^[a-z0-9][a-z0-9-]{0,63}$ (lowercase, digits, hyphens)")
    _str_list(doc, "required_permissions", errors, max_items=50, max_len=64)
    for p in doc.get("required_permissions") or []:
        if isinstance(p, str) and not PERMISSION_RE.match(p):
            errors.append(f"required_permissions: {p!r} is not a valid permission name")

    inputs = doc.get("inputs")
    if inputs is not None:
        if not isinstance(inputs, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in inputs.items()
        ):
            errors.append("inputs must be an object mapping strings to strings")

    sig = doc.get(SIGNATURE_FIELD)
    if sig is not None:
        if not isinstance(sig, dict):
            errors.append("signature must be an object")
        else:
            allowed = {"algorithm", "public_key", "value"}
            extra = sorted(set(sig) - allowed)
            if extra:
                errors.append("signature has unknown field(s): " + ", ".join(extra))
            if sig.get("algorithm") != "ed25519":
                errors.append("signature.algorithm must be 'ed25519'")
            for k in ("public_key", "value"):
                if not isinstance(sig.get(k), str) or not sig.get(k):
                    errors.append(f"signature.{k} is required and must be a base64 string")
    return errors


def seed_from_document(doc: dict[str, Any], source: str = "<dict>") -> Seed:
    errors = validate_document(doc)
    if errors:
        raise SeedValidationError(source, errors)
    return Seed(
        seed_id=doc["seed_id"],
        version=doc["version"],
        description=doc["description"],
        instructions=list(doc["instructions"]),
        tags=list(doc.get("tags", [])),
        required_permissions=list(doc.get("required_permissions", [])),
        inputs=dict(doc.get("inputs", {})),
        triggers=list(doc.get("triggers", [])),
        category=doc.get("category", ""),
    )


def load_seed_file(path: str | Path) -> LoadedSeed:
    p = Path(path)
    if not p.is_file():
        raise SeedValidationError(str(p), ["file not found"])
    doc = parse_seed_bytes(p.read_bytes(), str(p))
    return LoadedSeed(seed_from_document(doc, str(p)), doc, str(p))


def iter_seed_files(paths: Iterable[str | Path]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            files.extend(sorted(p.rglob(f"*{SEED_SUFFIX}")))
        elif p.is_file():
            files.append(p)
        else:
            raise SeedValidationError(str(p), ["path not found"])
    return files


def load_seeds(paths: Iterable[str | Path]) -> list[LoadedSeed]:
    """Load every .seed.json under the given files/folders. Fails on the first bad file."""
    return [load_seed_file(p) for p in iter_seed_files(paths)]


def bundled_seed_dir():
    return resources.files("uasp").joinpath("data", "seeds")


def load_bundled_seeds() -> list[LoadedSeed]:
    out = []
    root = bundled_seed_dir()
    for entry in sorted(root.iterdir(), key=lambda e: e.name):
        if entry.name.endswith(SEED_SUFFIX):
            doc = parse_seed_bytes(entry.read_bytes(), f"bundled:{entry.name}")
            out.append(LoadedSeed(seed_from_document(doc, f"bundled:{entry.name}"), doc, f"bundled:{entry.name}"))
    return out
