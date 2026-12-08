"""uasp.lock: pins each installed seed's sha256, version and signer."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

LOCK_FILENAME = "uasp.lock"


class LockError(RuntimeError):
    pass


@dataclass(frozen=True)
class LockEntry:
    seed_id: str
    version: str
    sha256: str
    signer: str  # fingerprint, or "unsigned"
    source: str = ""


class Lockfile:
    def __init__(self, entries: dict[str, LockEntry] | None = None, path: Path | None = None) -> None:
        self.entries: dict[str, LockEntry] = dict(entries or {})
        self.path = path

    def get(self, seed_id: str) -> LockEntry | None:
        return self.entries.get(seed_id)

    def pin(self, entry: LockEntry) -> None:
        self.entries[entry.seed_id] = entry

    def remove(self, seed_id: str) -> None:
        self.entries.pop(seed_id, None)

    def to_document(self) -> dict:
        return {
            "lockfile_version": 1,
            "seeds": {sid: {k: v for k, v in asdict(e).items() if k != "seed_id"}
                      for sid, e in sorted(self.entries.items())},
        }

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path or self.path or LOCK_FILENAME)
        target.write_text(json.dumps(self.to_document(), indent=2) + "\n", encoding="utf-8")
        self.path = target
        return target


def load_lockfile(path: str | Path, *, required: bool = False) -> Lockfile:
    p = Path(path)
    if not p.exists():
        if required:
            raise LockError(f"lockfile not found: {p}")
        return Lockfile(path=p)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LockError(f"{p}: invalid JSON: {exc.msg}") from exc
    if doc.get("lockfile_version") != 1 or not isinstance(doc.get("seeds"), dict):
        raise LockError(f"{p}: not a uasp lockfile (expected lockfile_version 1 and a 'seeds' object)")
    entries = {}
    for sid, e in doc["seeds"].items():
        try:
            entries[sid] = LockEntry(sid, e["version"], e["sha256"], e["signer"], e.get("source", ""))
        except (KeyError, TypeError) as exc:
            raise LockError(f"{p}: lock entry for {sid!r} is missing version, sha256 or signer") from exc
    return Lockfile(entries, p)


def check_lock(lock: Lockfile, seed_id: str, sha256: str, version: str, signer: str) -> tuple[bool, str]:
    """Compare a seed against its lock entry."""
    entry = lock.get(seed_id)
    if entry is None:
        return False, f"'{seed_id}' is not pinned in the lockfile"
    problems = []
    if entry.sha256 != sha256:
        problems.append(f"sha256 mismatch (locked {entry.sha256[:12]}…, found {sha256[:12]}…): seed was modified or swapped")
    if entry.version != version:
        problems.append(f"version mismatch (locked {entry.version}, found {version})")
    if entry.signer != signer:
        problems.append(f"signer mismatch (locked {entry.signer}, found {signer})")
    return (not problems), "; ".join(problems) if problems else "matches lock"
