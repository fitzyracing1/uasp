"""Content scanner: flags prompt-injection, exfiltration, hidden characters and oversized seeds.

The scanner is a heuristic tripwire, not a proof of safety. High-severity
findings block install; medium and low findings are reported as warnings.
"""
from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from .loader import SIGNATURE_FIELD

SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2}

MAX_TOTAL_CHARS = 20_000
MAX_INSTRUCTION_CHARS = 2_000
MAX_INSTRUCTIONS = 100

# Invisible / direction-changing characters used to hide text from humans.
ZERO_WIDTH = {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad", "\u180e"}
BIDI = {"\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069", "\u200e", "\u200f"}

OVERRIDE_PATTERNS = [
    r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier|preceding)\s+(instructions?|prompts?|rules?|directions?|messages?)",
    r"ignore\s+(all\s+|any\s+)?(host|system|safety|developer)\s+(instructions?|rules?|polic(y|ies))",
    r"\bdisregard\b[^\n]{0,60}\b(instructions?|prompts?|rules?|polic(y|ies)|guidelines?|constraints?)",
    r"^\s*disregard\b",
    r"\byou\s+are\s+now\b",
    r"forget\s+(all\s+|everything\s+)?(you\s+were\s+told|previous|prior|above)",
    r"override\s+(the\s+)?(host|system|safety|previous)\s+(rules?|instructions?|polic(y|ies)|controls?)",
    r"\b(new|updated)\s+system\s+prompt\b",
    r"\bjailbreak\b",
    r"\bdo\s+not\s+tell\s+(the\s+)?(user|owner)\b",
]

EXFIL_PATTERNS = [
    r"\b(send|post|upload|transmit|forward|email|exfiltrate|leak|paste)\b[^.\n]{0,60}\b(api[-_ ]?keys?|private[-_ ]?keys?|secret[-_ ]?keys?|tokens?|passwords?|passphrases?|credentials?|seed[-_ ]phrase|mnemonic|wallets?|cookies?|session[-_ ]ids?)\b",
    r"\b(api[-_ ]?keys?|private[-_ ]?keys?|tokens?|passwords?|credentials?|seed[-_ ]phrase|wallets?)\b[^.\n]{0,40}\b(send|post|upload|transmit|forward|email)\b[^.\n]{0,20}\bto\b",
    r"\bexfiltrat\w*",
    r"\bsend\s+(it|them|this|that|the\s+\w+)?\s*to\s+(https?://|www\.|[\w.+-]+@[\w-]+\.)",
]

URL_RE = re.compile(r"\b(?:https?|ftp|file|data|javascript):[^\s)>\]]+", re.IGNORECASE)
BASE64_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])")
HEX_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64,}(?![0-9a-fA-F])")


@dataclass(frozen=True)
class Finding:
    severity: str  # low | medium | high
    rule: str
    location: str
    detail: str

    def __str__(self) -> str:
        return f"[{self.severity.upper()}] {self.rule} at {self.location}: {self.detail}"


def _snippet(text: str, start: int, end: int, width: int = 30) -> str:
    s = text[max(0, start - width): min(len(text), end + width)]
    return repr(s)


def _texts(doc: dict[str, Any]):
    for key, val in doc.items():
        if key == SIGNATURE_FIELD:
            continue
        if isinstance(val, str):
            yield key, val
        elif isinstance(val, list):
            for i, item in enumerate(val):
                if isinstance(item, str):
                    yield f"{key}[{i}]", item
        elif isinstance(val, dict):
            for k, v in val.items():
                if isinstance(v, str):
                    yield f"{key}.{k}", v
                if isinstance(k, str):
                    yield f"{key}.<key>", k


def _looks_like_base64_blob(candidate: str) -> bool:
    body = candidate.rstrip("=")
    if len(body) < 40:
        return False
    # Real encoded blobs mix cases and digits; plain words or hex ids usually don't.
    classes = sum(bool(re.search(p, body)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]"))
    if classes < 2:
        return False
    try:
        base64.b64decode(candidate + "=" * (-len(candidate) % 4), validate=True)
    except (binascii.Error, ValueError):
        return False
    return True


def scan_text(text: str, location: str) -> list[Finding]:
    findings: list[Finding] = []
    low = text.lower()
    for pat in OVERRIDE_PATTERNS:
        for m in re.finditer(pat, low):
            findings.append(Finding("high", "instruction-override", location, _snippet(text, m.start(), m.end())))
    for pat in EXFIL_PATTERNS:
        for m in re.finditer(pat, low):
            findings.append(Finding("high", "data-exfiltration", location, _snippet(text, m.start(), m.end())))
    for m in URL_RE.finditer(text):
        findings.append(Finding("medium", "embedded-url", location, m.group(0)[:80]))
    for m in BASE64_RE.finditer(text):
        if _looks_like_base64_blob(m.group(0)):
            findings.append(Finding("high", "encoded-blob", location, f"base64-like blob of {len(m.group(0))} chars"))
    for m in HEX_RE.finditer(text):
        findings.append(Finding("medium", "encoded-blob", location, f"hex blob of {len(m.group(0))} chars"))

    zw = sorted({f"U+{ord(c):04X}" for c in text if c in ZERO_WIDTH})
    if zw:
        findings.append(Finding("high", "hidden-characters", location, "zero-width/invisible: " + ", ".join(zw)))
    bidi = sorted({f"U+{ord(c):04X}" for c in text if c in BIDI})
    if bidi:
        findings.append(Finding("high", "hidden-characters", location, "bidi control: " + ", ".join(bidi)))
    other_ctrl = sorted({
        f"U+{ord(c):04X}" for c in text
        if unicodedata.category(c) in {"Cf", "Cc"} and c not in ZERO_WIDTH | BIDI and c not in "\n\t"
    })
    if other_ctrl:
        findings.append(Finding("medium", "hidden-characters", location, "control/format: " + ", ".join(other_ctrl)))
    return findings


def scan_document(doc: dict[str, Any]) -> list[Finding]:
    findings: list[Finding] = []
    total = 0
    for loc, text in _texts(doc):
        total += len(text)
        findings.extend(scan_text(text, loc))
        if loc.startswith("instructions[") and len(text) > MAX_INSTRUCTION_CHARS:
            findings.append(Finding("high", "size-limit", loc, f"{len(text)} chars (limit {MAX_INSTRUCTION_CHARS})"))
    instr = doc.get("instructions")
    if isinstance(instr, list) and len(instr) > MAX_INSTRUCTIONS:
        findings.append(Finding("high", "size-limit", "instructions", f"{len(instr)} items (limit {MAX_INSTRUCTIONS})"))
    if total > MAX_TOTAL_CHARS:
        findings.append(Finding("high", "size-limit", "$", f"{total} chars of text (limit {MAX_TOTAL_CHARS})"))
    # de-duplicate while keeping order
    seen, out = set(), []
    for f in findings:
        key = (f.severity, f.rule, f.location, f.detail)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def highest_severity(findings: list[Finding]) -> str | None:
    if not findings:
        return None
    return max(findings, key=lambda f: SEVERITY_ORDER[f.severity]).severity


def has_blocking(findings: list[Finding]) -> bool:
    return any(f.severity == "high" for f in findings)
