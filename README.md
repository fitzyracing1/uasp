# UASP: Universal Agent Seed Protocol

**Secure, signed capability seeds for AI agents and Grok Bots.**

A *seed* is a small, declarative package of instructions that tells an agent
how to do one kind of task, such as finding jobs or growing GitHub Sponsors.
UASP is a Python dependency that lets you add seeds to a Grok Bot **safely**:
every seed is signed by its publisher, checked against a list of trusted
keys, pinned by hash in a lockfile, scanned for prompt injection, and denied
any permission the host has not allowed.

Concept published separately at github.com/fitzyracing1/secure-agent-seeds.

## Security first

```
seed ──► validate ──► Ed25519 signature ──► trust store ──► content scan ──► lockfile ──► permissions ──► bot
```

| Check | What it stops | Default |
| --- | --- | --- |
| **Signature** (Ed25519 over canonical JSON) | A seed changed after its publisher signed it | required |
| **Trust store** (approved publisher public keys) | Seeds from unknown authors | unknown signer rejected |
| **Lockfile** (`uasp.lock`: sha256 + version + signer) | Tampering or quiet swaps after install | mismatch rejected |
| **Content scanner** | "ignore previous instructions", "you are now", "send the API keys…", URLs, base64 blobs, zero-width/bidi unicode, oversized seeds | high-severity hits block install |
| **Permissions** | A seed asking for powers the host never allowed | deny by default; high-risk (`send`, `post`, `write`, `payments`, `wallet`, `shell`, …) needs explicit per-seed approval |
| **Export** | Putting an unverified seed into a bot | `export-skill` / `export-prompt` only export verified, locked seeds |

`--allow-unsigned` is available for seeds you wrote yourself. It prints a
loud warning, and it never accepts a bad signature or an unknown signer.
Full details and the threat model: [SECURITY.md](SECURITY.md).

> **Bundled test key:** the three example seeds are signed with a throwaway
> CI test key (`ed25519:a9c174d604b16fef`). It is **not** Joshua Almeida's
> key. Generate your own key with `uasp keygen`, re-sign the seeds with
> `uasp sign`, and replace the test key in
> `src/uasp/data/trusted_keys.json` before relying on this for real use.

## What a seed is

```json
{
  "seed_id": "job-search",
  "version": "1.0.0",
  "description": "Find real job postings that fit a short candidate profile.",
  "tags": ["jobs", "hiring", "career"],
  "required_permissions": ["web.read"],
  "instructions": [
    "Read the candidate profile.",
    "Return only real postings with their own links."
  ],
  "signature": {
    "algorithm": "ed25519",
    "public_key": "<base64>",
    "value": "<base64>"
  }
}
```

Seeds are data only. They contain no code, and UASP never runs `eval`, a
shell, or dynamic imports on them. The JSON schema is
[`src/uasp/data/seed.schema.json`](src/uasp/data/seed.schema.json).

## Install

Install straight from GitHub (there is no PyPI release):

```bash
pip install git+https://github.com/fitzyracing1/uasp
uasp --version
```

## Quick start

```bash
uasp list                                   # seeds and their security status
uasp recommend "find me remote python jobs" # -> job-search
uasp show job-search                        # content + signature/lock result
uasp prepare "find jobs" job-search --allow web.read
```

Create, sign and install your own seed:

```bash
uasp keygen --out my-publisher.key          # 0600, private key never printed
# add the printed PUBLIC key to ./uasp-trust.json
uasp new my-seed                            # writes my-seed.seed.json (unsigned)
uasp validate my-seed.seed.json
uasp sign my-seed.seed.json --key my-publisher.key
uasp verify my-seed.seed.json
uasp install my-seed.seed.json              # verify + scan + pin in uasp.lock
uasp install https://example.com/other.seed.json   # https only
```

## Add a seed to a Grok Bot

1. Install UASP (above) and make sure the seed is verified and locked
   (`uasp list` shows `verified+locked`).
2. **As a skill:** run

   ```bash
   uasp export-skill job-search --out ./skills
   ```

   This writes `skills/job-search/SKILL.md` with YAML frontmatter (`name`,
   `description`), the seed's purpose, instructions and declared
   permissions, the signer fingerprint and the SHA-256. Save that folder as a
   skill for the bot.
3. **Or as bot instructions:** run

   ```bash
   uasp export-prompt job-search github-sponsors
   ```

   and paste the printed block into the bot's instructions.

Both outputs say that the seed is guidance only and grants no permissions.

## CLI

| Command | Purpose |
| --- | --- |
| `uasp list` | list seeds with status, signer and hash |
| `uasp show <seed_id>` | show one seed and its verification result |
| `uasp recommend "<task>"` | rank verified seeds for a task |
| `uasp prepare "<task>" <ids...> --allow <perms> [--approve-high-risk id:perm]` | build agent instructions (verified + permission-checked) |
| `uasp validate <path>` | check file(s)/folder against the seed format and scan |
| `uasp new <seed_id>` | scaffold an unsigned seed |
| `uasp keygen [--out file.key]` | create an Ed25519 publisher key |
| `uasp sign <seed> --key file.key` | sign a seed |
| `uasp verify <seed> [--trust file]` | check signature and signer trust |
| `uasp install <path\|https-url>` | verify, scan and pin a seed in `uasp.lock` |
| `uasp export-skill <seed_id> [--out dir]` | write `<slug>/SKILL.md` |
| `uasp export-prompt [ids...]` | print a paste-ready instructions block |

Common flags: `--dir` (project directory), `--trust` (trust store file),
`--allow-unsigned`.

## Router

Recommendations use whole-word matching with field weights: the seed id (5)
and tags (4) count more than the description (2) or instruction text (1).
Stopwords such as "find", "me" and "get" are ignored, plurals are folded
(`jobs` → `job`), and seeds below a minimum score of 3 are dropped.

| Task | Result |
| --- | --- |
| `find me remote python jobs` | `job-search` |
| `get more github sponsors` | `github-sponsors` |

## Python API

```python
from uasp import SeedStore, SeedRouter, SeedRuntime

store = SeedStore(".")                      # bundled + installed seeds
verdicts = store.require_usable(["job-search"])   # raises if not verified + locked
registry = store.registry()                 # verified seeds only
best = SeedRouter(registry).recommend("find me remote python jobs")
```

## Seed format

| Field | Required | Notes |
| --- | --- | --- |
| `seed_id` | yes | `^[a-z0-9][a-z0-9-]{0,63}$` |
| `version` | yes | semantic version, e.g. `1.0.0` |
| `description` | yes | short purpose, up to 500 chars |
| `instructions` | yes | 1–100 non-empty strings |
| `tags` | no | used by the router |
| `required_permissions` | no | e.g. `web.read`, `github.read` |
| `inputs` | no | object of string → string |
| `signature` | for trusted use | `{algorithm: "ed25519", public_key, value}` |

Unknown fields and duplicate keys are rejected.

## Development

```bash
pip install -e ".[dev]"
pytest -q
```

## License

Copyright (c) 2026 Joshua Almeida. All rights reserved. Patent pending
consideration. See [LICENSE](LICENSE).
