"""uasp command-line interface."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .export import render_prompt, write_skill
from .loader import (
    LoadedSeed,
    SeedValidationError,
    iter_seed_files,
    parse_seed_bytes,
    validate_document,
)
from .permissions import parse_approvals
from .registry import SeedRegistry
from .legacy import LegacyRouter
from .router import DEFAULT_MIN_SCORE, SeedRouter
from .runtime import PermissionError as SeedPermissionError, SeedRuntime
from .scanner import scan_document
from .secure import SecurityError, SeedStore, loaded_from_bytes, signer_of
from .signing import (
    SigningError,
    dump_document,
    fingerprint,
    generate_private_key,
    load_private_key,
    sign_document,
    verify_signature,
)
from .trust import TrustError, load_trust_store

UNSIGNED_WARNING = (
    "!!! WARNING: --allow-unsigned is set. Unsigned seeds have no known publisher and may have been\n"
    "!!! written or modified by anyone. Only use them if you wrote them yourself and trust the source."
)


def _store(args) -> SeedStore:
    if getattr(args, "allow_unsigned", False):
        print(UNSIGNED_WARNING, file=sys.stderr)
    return SeedStore(args.dir, trust_path=args.trust, allow_unsigned=getattr(args, "allow_unsigned", False))


def _status(v) -> str:
    if v.ok:
        return "UNSIGNED (allowed)" if v.signer == "unsigned" else "verified+locked"
    return "BLOCKED"


def cmd_list(args) -> int:
    store = _store(args)
    for sid in store.ids():
        v = store.verdict(sid)
        s = v.loaded.seed
        perms = ", ".join(s.required_permissions) or "none"
        print(f"{sid} v{s.version} [{_status(v)}] signer={v.signer} sha256={v.loaded.sha256[:12]} "
              f"perms={perms}: {s.description}")
    return 0


def cmd_show(args) -> int:
    store = _store(args)
    try:
        v = store.verdict(args.seed_id)
    except KeyError:
        print(f"unknown seed: {args.seed_id}", file=sys.stderr)
        return 1
    s = v.loaded.seed
    print(f"{s.seed_id} v{s.version}")
    print(f"status: {_status(v)}")
    for p in v.problems():
        print(f"  - {p}")
    print(f"signer: {v.signer}")
    print(f"sha256: {v.loaded.sha256}")
    print(f"source: {v.loaded.source}")
    print(f"purpose: {s.description}")
    print("tags: " + (", ".join(s.tags) or "none"))
    if s.category:
        print(f"category: {s.category}")
    if s.triggers:
        print("triggers: " + "; ".join(s.triggers))
    print("required permissions: " + (", ".join(s.required_permissions) or "none"))
    print("instructions:")
    for i, line in enumerate(s.instructions, 1):
        print(f"  {i}. {line}")
    if v.findings:
        print("scanner findings:")
        for f in v.findings:
            print(f"  {f}")
    return 0 if v.ok else 2


from .twostage import (DEFAULT_BASE_URL, DEFAULT_K, DEFAULT_KEY_ENV, OpenAICompatPicker,  # noqa: E402
                       TwoStageRouter, build_picker_prompt, parse_pick)


def _make_router(name: str, registry, min_score: float):
    if name == "legacy":
        return LegacyRouter(registry, min_score=int(min_score))
    if name == "hierarchical":
        return SeedRouter(registry, min_score=min_score, hierarchical=True)
    if name == "embed":
        from .embed import EmbeddingRouter, SentenceTransformerEmbedder

        return EmbeddingRouter(registry, SentenceTransformerEmbedder())
    return SeedRouter(registry, min_score=min_score)


def _two_stage_picker(args):
    if args.answer is not None:
        answer = args.answer
        return lambda task, cands: parse_pick(answer, cands)
    if args.picker_model:
        return OpenAICompatPicker(args.picker_model, base_url=args.picker_base_url, api_key_env=args.picker_key_env)
    return None


def cmd_shortlist(args) -> int:
    store = _store(args)
    try:
        router = _make_router(args.router, store.registry(verified_only=True), args.min_score)
    except ImportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    cands = TwoStageRouter(router, lambda t, c: None, k=args.k).shortlist(args.task)
    if not cands:
        print("no seed matched")
        return 0
    if args.prompt:
        print(build_picker_prompt(args.task, [c.seed for c in cands]))
        return 0
    for c in cands:
        print(f"{c.seed.seed_id}  [{c.seed.category or '-'}]")
    return 0


def cmd_recommend_two_stage(args, router) -> int:
    picker = _two_stage_picker(args)
    if picker is None:
        print("error: --two-stage needs --answer TEXT (the picker's reply) or --picker-model MODEL", file=sys.stderr)
        return 2
    result = TwoStageRouter(router, picker, k=args.k).route(args.task)
    if not result.seeds:
        print("no seed matched")
        return 0
    for seed in result.seeds[: args.limit]:
        print(seed.seed_id)
    note = f"picked by: {result.source}" + (f" ({result.reason})" if result.reason else "")
    print(note, file=sys.stderr)
    return 0


def cmd_recommend(args) -> int:
    store = _store(args)
    try:
        router = _make_router(args.router, store.registry(verified_only=True), args.min_score)
    except ImportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.two_stage:
        return cmd_recommend_two_stage(args, router)
    if hasattr(router, "route"):
        result = router.route(args.task)
        ranked = list(result.ranked)[: args.limit]
        if not ranked:
            print("no seed matched")
            return 0
        for s in ranked:
            extra = ""
            if args.scores:
                extra = f"  (score {s.score:g}; margin {s.margin:g}" + (f"; matched: {', '.join(s.matched)}" if s.matched else "") + ")"
            print(f"{s.seed.seed_id}{extra}")
        if args.scores:
            print(f"confident: {'yes' if result.confident else 'no'}" + (f"; close call between: {', '.join(result.ambiguous)}" if result.ambiguous else "")
                  + (f"; category: {result.category}" if result.category else ""))
        return 0
    scored = [s for s in router.score(args.task) if s.score >= args.min_score][: args.limit]
    if not scored:
        print("no seed matched")
        return 0
    for s in scored:
        extra = f"  (score {s.score}; matched: {', '.join(s.matched)})" if args.scores else ""
        print(f"{s.seed.seed_id}{extra}")
    return 0


def cmd_prepare(args) -> int:
    store = _store(args)
    ids = [x for part in args.seed_ids for x in part.split(",") if x]
    verdicts = store.require_usable(ids)
    reg = SeedRegistry()
    for v in verdicts:
        reg.register(v.loaded.seed)
    allowed = {p for part in (args.allow or []) for p in part.split(",") if p}
    approvals = parse_approvals(args.approve_high_risk or [])
    runtime = SeedRuntime(reg, allowed_permissions=allowed, approved_high_risk=approvals)
    inv = runtime.prepare(agent_id=args.agent, task=args.task, seed_ids=ids)
    print(inv.system_instructions)
    print()
    for v in verdicts:
        print(f"[provenance] {v.seed_id} v{v.loaded.seed.version} signer={v.signer} sha256={v.loaded.sha256}")
    return 0


def _load_for_check(path: str) -> LoadedSeed:
    p = Path(path)
    return loaded_from_bytes(p.read_bytes(), str(p))


def cmd_validate(args) -> int:
    try:
        files = iter_seed_files([args.path])
    except SeedValidationError as exc:
        print(f"INVALID {exc}", file=sys.stderr)
        return 1
    if not files:
        print(f"no .seed.json files found in {args.path}", file=sys.stderr)
        return 1
    bad = 0
    for f in files:
        try:
            doc = parse_seed_bytes(f.read_bytes(), str(f))
        except SeedValidationError as exc:
            bad += 1
            print(f"INVALID {exc}")
            continue
        errors = validate_document(doc)
        if errors:
            bad += 1
            print(f"INVALID {f}")
            for e in errors:
                print(f"  - {e}")
            continue
        findings = scan_document(doc)
        sig_ok, sig_reason, signer = signer_of(LoadedSeed(None, doc, str(f)))  # type: ignore[arg-type]
        print(f"VALID {f} (signer={signer if sig_ok else sig_reason})")
        for fi in findings:
            print(f"  scan {fi}")
    return 1 if bad else 0


SCAFFOLD = {
    "seed_id": "",
    "version": "1.0.0",
    "description": "",
    "tags": [],
    "triggers": ["TODO: a phrase a user might say when they need this"],
    "required_permissions": [],
    "instructions": [
        "Describe the first step.",
        "Describe the expected result.",
        "Never post, send, or change anything outside this chat without the owner's explicit OK.",
    ],
}


def cmd_new(args) -> int:
    sid = args.seed_id
    out = Path(args.out) if args.out else Path(f"{sid}.seed.json")
    if out.exists():
        print(f"refusing to overwrite {out}", file=sys.stderr)
        return 1
    doc = dict(SCAFFOLD)
    doc["seed_id"] = sid
    doc["description"] = args.description or f"TODO: what the {sid} seed helps an agent do."
    errors = validate_document(doc)
    if errors:
        print("cannot create seed: " + "; ".join(errors), file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dump_document(doc), encoding="utf-8")
    print(f"created {out} (unsigned). Next: uasp sign {out} --key <your.key>, then uasp install {out}")
    return 0


def cmd_keygen(args) -> int:
    path, pub = generate_private_key(args.out)
    print(f"private key written to {path} (mode 0600). Keep it secret; never commit it.")
    print(f"public key:  {pub}")
    print(f"fingerprint: {fingerprint(pub)}")
    print("Add the PUBLIC key to a trust store (uasp-trust.json) on machines that should accept your seeds.")
    return 0


def cmd_sign(args) -> int:
    key = load_private_key(args.key)
    p = Path(args.seed)
    doc = parse_seed_bytes(p.read_bytes(), str(p))
    errors = validate_document({k: v for k, v in doc.items() if k != "signature"})
    if errors:
        print(f"cannot sign invalid seed {p}: " + "; ".join(errors), file=sys.stderr)
        return 1
    signed = sign_document(doc, key, str(p))
    out = Path(args.out) if args.out else p
    out.write_text(dump_document(signed), encoding="utf-8")
    pub = signed["signature"]["public_key"]
    print(f"signed {out} with {fingerprint(pub)}")
    return 0


def cmd_verify(args) -> int:
    loaded = _load_for_check(args.seed)
    ok, reason = verify_signature(loaded)
    _, _, signer = signer_of(loaded)
    trust = load_trust_store(args.trust) if args.trust else SeedStore(args.dir, include_bundled=False).trust
    trusted = ok and trust.is_trusted(loaded.signature.get("public_key") if loaded.signature else None)
    print(f"signature: {'VALID' if ok else 'INVALID'} ({reason})")
    print(f"signer: {signer}")
    print(f"trusted: {'yes' if trusted else 'no'}")
    if ok and trusted:
        return 0
    if loaded.signature is None and args.allow_unsigned:
        print(UNSIGNED_WARNING, file=sys.stderr)
        return 0
    return 2


def cmd_install(args) -> int:
    store = _store(args)
    v = store.install(args.source)
    print(f"installed {v.seed_id} v{v.loaded.seed.version}")
    print(f"  signer: {v.signer}")
    print(f"  sha256: {v.loaded.sha256}")
    print(f"  pinned in: {store.lock_path}")
    for f in v.findings:
        print(f"  scan {f}")
    return 0


def cmd_export_skill(args) -> int:
    store = _store(args)
    (v,) = store.require_usable([args.seed_id])
    path = write_skill(v, args.out)
    print(f"wrote {path} (signer {v.signer}, sha256 {v.loaded.sha256[:12]}…)")
    return 0


def cmd_export_prompt(args) -> int:
    store = _store(args)
    ids = args.seed_ids or store.ids()
    verdicts = store.require_usable(ids)
    print(render_prompt(verdicts))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="uasp", description="Secure, signed capability seeds for AI agents and Grok Bots.")
    parser.add_argument("--version", action="version", version=f"uasp {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", default=".", help="project directory holding uasp.lock, uasp-trust.json and .uasp/seeds (default: .)")
    common.add_argument("--trust", help="trust store file to use instead of the bundled + project trust stores")
    common.add_argument("--allow-unsigned", action="store_true", help="DANGEROUS: accept unsigned seeds (prints a warning)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list", parents=[common], help="list seeds and their security status")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", parents=[common], help="show one seed and its verification result")
    p.add_argument("seed_id")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("recommend", parents=[common], help="recommend verified seeds for a task")
    p.add_argument("task")
    p.add_argument("--limit", type=int, default=3)
    p.add_argument("--min-score", type=float, default=DEFAULT_MIN_SCORE)
    p.add_argument("--router", choices=["keyword", "hierarchical", "legacy", "embed"], default="keyword",
                   help="keyword (default), hierarchical (category first), legacy (pre-0.3), embed (needs uasp[embed])")
    p.add_argument("--scores", action="store_true", help="show scores, margins, matched words and confidence")
    p.add_argument("--two-stage", action="store_true", help="shortlist K seeds, then let a picker choose (see --answer, --picker-model)")
    p.add_argument("--k", type=int, default=DEFAULT_K, help="shortlist size for --two-stage (default 5)")
    p.add_argument("--answer", help="the picker's reply (for a bot acting as picker); strictly validated against the shortlist")
    p.add_argument("--picker-model", help="call an OpenAI-compatible API with this model as the picker")
    p.add_argument("--picker-base-url", default=DEFAULT_BASE_URL)
    p.add_argument("--picker-key-env", default=DEFAULT_KEY_ENV, help="NAME of the environment variable holding the API key")
    p.set_defaults(func=cmd_recommend)

    p = sub.add_parser("shortlist", parents=[common], help="stage one only: list the top-K candidates, or print the picker prompt")
    p.add_argument("task")
    p.add_argument("--k", type=int, default=DEFAULT_K)
    p.add_argument("--min-score", type=float, default=DEFAULT_MIN_SCORE)
    p.add_argument("--router", choices=["keyword", "hierarchical", "legacy", "embed"], default="keyword")
    p.add_argument("--prompt", action="store_true", help="print the fenced prompt for the picker (the bot, or an LLM) to answer")
    p.set_defaults(func=cmd_shortlist)

    p = sub.add_parser("prepare", parents=[common], help="build agent instructions from verified seeds")
    p.add_argument("task")
    p.add_argument("seed_ids", nargs="+")
    p.add_argument("--allow", action="append", help="host-allowed permissions (comma-separated, repeatable)")
    p.add_argument("--approve-high-risk", action="append", help="explicit per-seed approval, seed_id:permission")
    p.add_argument("--agent", default="grok-bot")
    p.set_defaults(func=cmd_prepare)

    p = sub.add_parser("validate", help="check seed file(s) against the seed format and run the scanner")
    p.add_argument("path")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("new", help="scaffold a new unsigned seed file")
    p.add_argument("seed_id")
    p.add_argument("--out")
    p.add_argument("--description")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("keygen", help="create an Ed25519 publisher key (0600, never printed)")
    p.add_argument("--out", default="uasp-publisher.key")
    p.set_defaults(func=cmd_keygen)

    p = sub.add_parser("sign", help="sign a seed file with a publisher key")
    p.add_argument("seed")
    p.add_argument("--key", required=True)
    p.add_argument("--out", help="write signed seed here (default: overwrite the input)")
    p.set_defaults(func=cmd_sign)

    p = sub.add_parser("verify", parents=[common], help="verify a seed's signature and signer trust")
    p.add_argument("seed")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("install", parents=[common], help="verify, scan and pin a seed (local path or https URL)")
    p.add_argument("source")
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("export-skill", parents=[common], help="write <slug>/SKILL.md for a verified, locked seed")
    p.add_argument("seed_id")
    p.add_argument("--out", default=".", help="directory to create the skill folder in")
    p.set_defaults(func=cmd_export_skill)

    p = sub.add_parser("export-prompt", parents=[common], help="print a paste-ready instructions block for verified, locked seeds")
    p.add_argument("seed_ids", nargs="*")
    p.set_defaults(func=cmd_export_prompt)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (SecurityError, SigningError, TrustError, SeedValidationError, SeedPermissionError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
