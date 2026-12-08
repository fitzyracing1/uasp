"""Deny-by-default permissions, with explicit per-seed approval for high-risk ones."""
from __future__ import annotations

import re

# A permission is high-risk if any dot/underscore/hyphen-separated part is one of these.
# Reading is not risky by itself: `email.read` is low-risk, `email.send` and `email.reply` are high-risk.
HIGH_RISK_WORDS = frozenset({
    "send", "post", "write", "payment", "payments", "wallet", "wallets", "shell",
    "delete", "publish", "deploy", "admin", "exec", "reply", "forward", "compose",
})


class PermissionDenied(RuntimeError):
    pass


def is_high_risk(permission: str) -> bool:
    parts = re.split(r"[^a-z0-9]+", permission.lower())
    return any(p in HIGH_RISK_WORDS for p in parts)


def parse_approvals(items: list[str] | tuple[str, ...]) -> set[tuple[str, str]]:
    """Parse 'seed_id:permission' strings into (seed_id, permission) pairs."""
    out = set()
    for item in items:
        if ":" not in item:
            raise ValueError(f"approval must look like seed_id:permission, got {item!r}")
        sid, perm = item.split(":", 1)
        if not sid.strip() or not perm.strip():
            raise ValueError(f"approval must look like seed_id:permission, got {item!r}")
        out.add((sid.strip(), perm.strip()))
    return out


def check_permissions(
    seed_id: str,
    required: tuple[str, ...] | list[str],
    allowed: set[str] | frozenset[str],
    approved_high_risk: set[tuple[str, str]] | frozenset[tuple[str, str]] = frozenset(),
) -> list[str]:
    """Return the reasons this seed may not run (empty list = allowed).

    1. Every required permission must be in the host allowlist (deny by default).
    2. Every high-risk required permission also needs an explicit approval for THIS seed.
    """
    problems = []
    missing = sorted(set(required) - set(allowed))
    if missing:
        problems.append("not in the host allowlist: " + ", ".join(missing))
    unapproved = sorted(
        p for p in set(required) if is_high_risk(p) and (seed_id, p) not in approved_high_risk
    )
    if unapproved:
        problems.append(
            "high-risk permission needs explicit approval for this seed "
            f"(--approve-high-risk {seed_id}:<permission>): " + ", ".join(unapproved)
        )
    return problems
