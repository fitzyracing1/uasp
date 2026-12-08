"""Export verified, locked seeds as Grok Bot skill folders or paste-ready instructions."""
from __future__ import annotations

import re
from pathlib import Path

from .permissions import is_high_risk
from .secure import Verdict

GUIDANCE_NOTE = (
    "This seed is guidance only. It grants no permissions, tools, or authority. "
    "The host application's policies and tool permissions always take priority, "
    "and anything that posts, sends, writes, pays, or applies still needs the owner's explicit OK."
)


def slugify(seed_id: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", seed_id.lower()).strip("-")
    return slug or "seed"


def _yaml_str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _provenance(v: Verdict) -> list[str]:
    return [
        "## Provenance",
        "",
        f"- Seed: `{v.seed_id}` v{v.loaded.seed.version}",
        f"- Signer: `{v.signer}`",
        f"- SHA-256 (canonical seed content): `{v.loaded.sha256}`",
        f"- Source: `{v.loaded.source}`",
        "",
    ]


def _permissions(v: Verdict) -> list[str]:
    perms = list(v.loaded.seed.required_permissions)
    lines = ["## Permissions declared by this seed", ""]
    if not perms:
        lines.append("- none")
    for p in perms:
        tag = " (HIGH-RISK: needs explicit per-seed approval)" if is_high_risk(p) else ""
        lines.append(f"- `{p}`{tag}")
    lines += ["", "Declared permissions are requests, not grants.", ""]
    return lines


def render_skill(v: Verdict) -> str:
    seed = v.loaded.seed
    use = (" Use when the user says things like: " + "; ".join(seed.triggers) + ".") if seed.triggers else " Use when the task matches this seed."
    desc = f"Seed '{seed.seed_id}' v{seed.version}: {seed.description}{use}"
    lines = [
        "---",
        f"name: {slugify(seed.seed_id)}",
        f"description: {_yaml_str(desc)}",
        "---",
        "",
        f"# Seed: {seed.seed_id}",
        "",
        f"> {GUIDANCE_NOTE}",
        "",
        "## Purpose",
        "",
        seed.description,
        "",
    ]
    if seed.triggers:
        lines += ["## When to use", ""] + [f"- {t}" for t in seed.triggers] + [""]
    lines += ["## Instructions", ""]
    lines += [f"{i}. {line}" for i, line in enumerate(seed.instructions, 1)]
    lines.append("")
    lines += _permissions(v)
    lines += _provenance(v)
    return "\n".join(lines)


def write_skill(v: Verdict, out_dir: str | Path = ".") -> Path:
    folder = Path(out_dir) / slugify(v.seed_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "SKILL.md"
    path.write_text(render_skill(v), encoding="utf-8")
    return path


def render_prompt(verdicts: list[Verdict]) -> str:
    lines = [
        "=== UASP SEEDS (paste into the bot's instructions) ===",
        GUIDANCE_NOTE,
        "",
    ]
    for v in verdicts:
        seed = v.loaded.seed
        lines.append(f"--- SEED {seed.seed_id} v{seed.version} ---")
        lines.append(f"Purpose: {seed.description}")
        if seed.triggers:
            lines.append("Use when the user says things like: " + "; ".join(seed.triggers))
        lines += [f"- {line}" for line in seed.instructions]
        perms = ", ".join(
            p + (" [high-risk]" if is_high_risk(p) else "") for p in seed.required_permissions
        ) or "none"
        lines.append(f"Declared permissions (requests, not grants): {perms}")
        lines.append(f"Signer: {v.signer}")
        lines.append(f"SHA-256: {v.loaded.sha256}")
        lines.append("")
    lines.append("=== END UASP SEEDS ===")
    return "\n".join(lines)
