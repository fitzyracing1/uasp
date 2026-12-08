"""The secure seed pipeline: signature -> trust store -> lockfile -> content scan -> permissions.

A seed only reaches an agent (prepare / export-skill / export-prompt) if it is
signed by a trusted publisher and pinned in the lockfile with a matching hash.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from .loader import (
    MAX_SEED_BYTES,
    LoadedSeed,
    SeedValidationError,
    load_seed_file,
    parse_seed_bytes,
    seed_from_document,
)
from .lockfile import LockEntry, Lockfile, check_lock, load_lockfile
from .permissions import check_permissions
from .registry import SeedRegistry
from .scanner import Finding, has_blocking, scan_document
from .signing import fingerprint, signer_public_key, verify_signature
from .trust import TrustStore, bundled_trust_store

UNSIGNED = "unsigned"


class SecurityError(RuntimeError):
    """A seed failed a security check (signature, trust, lock or scan)."""


@dataclass
class Verdict:
    loaded: LoadedSeed
    signature_ok: bool
    signature_reason: str
    trusted: bool
    signer: str
    locked: bool
    lock_reason: str
    findings: list[Finding] = field(default_factory=list)
    unsigned_allowed: bool = False

    @property
    def seed_id(self) -> str:
        return self.loaded.seed.seed_id

    @property
    def blocked_by_scan(self) -> bool:
        return has_blocking(self.findings)

    @property
    def authentic(self) -> bool:
        if self.signature_ok and self.trusted:
            return True
        return self.signer == UNSIGNED and self.unsigned_allowed

    @property
    def ok(self) -> bool:
        return self.authentic and self.locked and not self.blocked_by_scan

    def problems(self) -> list[str]:
        out = []
        if not self.signature_ok:
            out.append(self.signature_reason)
        elif not self.trusted:
            out.append(f"signer {self.signer} is not in the trust store")
        if not self.locked:
            out.append(self.lock_reason)
        if self.blocked_by_scan:
            out.extend(str(f) for f in self.findings if f.severity == "high")
        if not out and self.signer == UNSIGNED and self.unsigned_allowed:
            out.append("UNSIGNED seed accepted only because --allow-unsigned was given")
        return out


def signer_of(loaded: LoadedSeed) -> tuple[bool, str, str]:
    """(signature_ok, reason, signer fingerprint or 'unsigned')."""
    ok, reason = verify_signature(loaded)
    pub = signer_public_key(loaded)
    if ok and pub:
        return True, reason, fingerprint(pub)
    return ok, reason, UNSIGNED if loaded.signature is None else "invalid"


# ---------------------------------------------------------------- sources

def _check_https(url: str) -> None:
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme != "https":
        raise SecurityError(f"remote seeds must use https:// (got {scheme or 'no'} scheme): {url}")


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_source(source: str, *, timeout: float = 15.0) -> tuple[bytes, str]:
    """Read a seed from a local path or an https:// URL. Returns (bytes, source label)."""
    if "://" in source:
        _check_https(source)
        opener = urllib.request.build_opener(_HttpsOnlyRedirect)
        req = urllib.request.Request(source, headers={"User-Agent": "uasp"})
        try:
            with opener.open(req, timeout=timeout) as resp:
                _check_https(resp.geturl())
                data = resp.read(MAX_SEED_BYTES + 1)
        except urllib.error.URLError as exc:
            raise SecurityError(f"could not download {source}: {exc.reason}") from exc
        if len(data) > MAX_SEED_BYTES:
            raise SecurityError(f"{source}: seed is larger than {MAX_SEED_BYTES} bytes")
        return data, source
    p = Path(source)
    if not p.is_file():
        raise SecurityError(f"file not found: {source}")
    return p.read_bytes(), str(p)


def loaded_from_bytes(data: bytes, source: str) -> LoadedSeed:
    doc = parse_seed_bytes(data, source)
    return LoadedSeed(seed_from_document(doc, source), doc, source)


# ---------------------------------------------------------------- store

def bundled_lockfile() -> Lockfile:
    raw = resources.files("uasp").joinpath("data", "uasp.lock").read_text(encoding="utf-8")
    # parse via a temp-free path: reuse loader logic
    doc = json.loads(raw)
    entries = {
        sid: LockEntry(sid, e["version"], e["sha256"], e["signer"], e.get("source", ""))
        for sid, e in doc["seeds"].items()
    }
    return Lockfile(entries)


def bundled_seeds() -> list[LoadedSeed]:
    root = resources.files("uasp").joinpath("data", "seeds")
    out = []
    for entry in sorted(root.iterdir(), key=lambda e: e.name):
        if entry.name.endswith(".seed.json"):
            out.append(loaded_from_bytes(entry.read_bytes(), f"bundled:{entry.name}"))
    return out


class SeedStore:
    """Bundled seeds plus seeds installed into a project directory.

    Project layout (all optional, in the working directory or --dir):
      uasp.lock            lockfile for installed seeds
      uasp-trust.json      extra trusted publisher keys (added to the bundled trust store)
      .uasp/seeds/*.seed.json   installed seed files
    """

    def __init__(
        self,
        project_dir: str | Path = ".",
        *,
        trust_path: str | Path | None = None,
        allow_unsigned: bool = False,
        include_bundled: bool = True,
    ) -> None:
        self.project_dir = Path(project_dir)
        self.allow_unsigned = allow_unsigned
        self.installed_dir = self.project_dir / ".uasp" / "seeds"
        self.lock_path = self.project_dir / "uasp.lock"
        self._entries: dict[str, tuple[LoadedSeed, Lockfile]] = {}

        if trust_path is not None:
            from .trust import load_trust_store
            self.trust = load_trust_store(trust_path)
        else:
            base = bundled_trust_store()
            extra = self.project_dir / "uasp-trust.json"
            if extra.is_file():
                from .trust import load_trust_store
                base = TrustStore(list(base.keys()) + list(load_trust_store(extra).keys()), "bundled+project")
            self.trust = base

        if include_bundled:
            block = bundled_lockfile()
            for ls in bundled_seeds():
                self._entries[ls.seed.seed_id] = (ls, block)

        self.project_lock = load_lockfile(self.lock_path)
        if self.installed_dir.is_dir():
            for p in sorted(self.installed_dir.glob("*.seed.json")):
                ls = load_seed_file(p)
                self._entries[ls.seed.seed_id] = (ls, self.project_lock)

    # ---- lookup
    def ids(self) -> list[str]:
        return sorted(self._entries)

    def get(self, seed_id: str) -> LoadedSeed:
        try:
            return self._entries[seed_id][0]
        except KeyError as exc:
            raise KeyError(f"unknown seed: {seed_id}") from exc

    def verdict(self, seed_id: str) -> Verdict:
        loaded, lock = self._entries[seed_id]
        return self.evaluate(loaded, lock)

    def evaluate(self, loaded: LoadedSeed, lock: Lockfile | None = None) -> Verdict:
        lock = self.project_lock if lock is None else lock
        sig_ok, sig_reason, signer = signer_of(loaded)
        trusted = sig_ok and self.trust.is_trusted(signer_public_key(loaded))
        locked, lock_reason = check_lock(lock, loaded.seed.seed_id, loaded.sha256, loaded.seed.version, signer)
        return Verdict(
            loaded=loaded,
            signature_ok=sig_ok,
            signature_reason=sig_reason,
            trusted=trusted,
            signer=signer,
            locked=locked,
            lock_reason=lock_reason,
            findings=scan_document(loaded.document),
            unsigned_allowed=self.allow_unsigned,
        )

    def registry(self, *, verified_only: bool = True) -> SeedRegistry:
        reg = SeedRegistry()
        for sid in self.ids():
            v = self.verdict(sid)
            if verified_only and not v.ok:
                continue
            reg.register(v.loaded.seed)
        return reg

    # ---- install
    def install(self, source: str) -> Verdict:
        data, label = fetch_source(source)
        loaded = loaded_from_bytes(data, label)
        v = self.evaluate(loaded, self.project_lock)
        problems = []
        if not v.signature_ok:
            problems.append(v.signature_reason)
        elif not v.trusted:
            problems.append(f"signer {v.signer} is not in the trust store")
        if loaded.signature is None and self.allow_unsigned:
            problems = [p for p in problems if p != "unsigned"]
        if v.blocked_by_scan:
            problems.extend(str(f) for f in v.findings if f.severity == "high")
        if problems:
            raise SecurityError(f"install refused for {label}:\n  - " + "\n  - ".join(problems))

        sid = loaded.seed.seed_id
        existing = self.project_lock.get(sid)
        if existing is not None and (existing.sha256 != loaded.sha256 or existing.signer != v.signer):
            raise SecurityError(
                f"install refused for {label}: '{sid}' is already pinned with a different hash or signer "
                f"(locked {existing.sha256[:12]}…/{existing.signer}, new {loaded.sha256[:12]}…/{v.signer}). "
                "Remove the lock entry first if this change is intended."
            )
        self.installed_dir.mkdir(parents=True, exist_ok=True)
        target = self.installed_dir / f"{sid}.seed.json"
        target.write_bytes(data)
        self.project_lock.pin(LockEntry(sid, loaded.seed.version, loaded.sha256, v.signer, label))
        self.project_lock.save(self.lock_path)
        stored = load_seed_file(target)
        self._entries[sid] = (stored, self.project_lock)
        return self.verdict(sid)

    # ---- use
    def require_usable(self, seed_ids: list[str]) -> list[Verdict]:
        verdicts = []
        problems = []
        for sid in seed_ids:
            if sid not in self._entries:
                problems.append(f"unknown seed: {sid}")
                continue
            v = self.verdict(sid)
            if not v.ok:
                problems.append(f"seed '{sid}' failed verification: " + "; ".join(v.problems()))
            verdicts.append(v)
        if problems:
            raise SecurityError("\n".join(problems))
        return verdicts
