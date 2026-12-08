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
| `uasp recommend "<task>" [--router keyword\|hierarchical\|legacy\|embed] [--scores]` | rank verified seeds for a task; `--scores` shows margin and confidence |
| `uasp shortlist "<task>" [--k 5] [--prompt]` | stage one of two-stage routing: top-K candidates, or the fenced prompt for a picker to answer |
| `uasp recommend "<task>" --two-stage (--answer TEXT \| --picker-model M)` | shortlist, then a picker chooses; invalid answers fall back to top-1 |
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

`SeedRouter` is dependency-free and deterministic. For each task it:

1. drops stopwords ("what", "why", "how", "find", "me", ...), numbers and one-letter words, and folds word forms
   (`jobs`/`job`, `tweeted`/`tweet`, `shipping`/`ship`);
2. matches the remaining words against each seed's id (weight 5), tags and `triggers` (4), `category` and
   description (2) and, weakly, instruction text (1), counting only the best field per word;
3. scales each match by how rare the word is across the library (a word found in one seed counts up to twice as much as
   a word found in most seeds), so common words stop deciding results;
4. lets a word also match its small built-in synonyms at 80% weight (`job` ~ `career`, `bug` ~ `error`);
5. adds a bonus when the task closely paraphrases one of a seed's `triggers`;
6. breaks ties by the number of matched words and the more specific seed (less vocabulary), never by the alphabet
   first, and reports the **margin** over the next seed;
7. drops seeds scoring under `min_score` (default 3).

```python
router = SeedRouter(registry)                        # or SeedRouter(registry, hierarchical=True)
result = router.route("my build is failing")
result.top, result.margin, result.confident, result.ambiguous   # ambiguous lists close calls
router.recommend("my build is failing", limit=3)     # just the seeds
```

`hierarchical=True` first picks the best `category` (seeds that declare one) and then ranks seeds inside it. It is off
by default because on the benchmark it did not beat flat routing.

`uasp.legacy.LegacyRouter` keeps the 0.2 router unchanged for comparison.

### Optional embedding backend

```bash
pip install "uasp[embed]"        # adds sentence-transformers (all-MiniLM-L6-v2, ~90 MB model)
uasp recommend "what should I pack for iceland" --router embed
```

```python
from uasp.embed import EmbeddingRouter, SentenceTransformerEmbedder
router = EmbeddingRouter(registry, SentenceTransformerEmbedder())   # cosine similarity blended with the keyword score
```

Any object with `embed(texts) -> vectors` works as an embedder. The core package never imports the embedding
libraries. Benchmarks against a 49-seed library are in
[fitzyracing1/uasp-seeds](https://github.com/fitzyracing1/uasp-seeds) (`results/WALL.md`).

## Two-stage routing: shortlist, then a picker chooses

Keyword and embedding routers are good at finding the right seed *near the top* and weaker at ranking it first
(on paraphrased requests the right seed is often in the top 3 to 5 but not first). Two-stage routing uses that:

1. **Stage one**: the existing router (keyword, or embeddings if installed) returns the top K candidates (default 5).
   A shortlist has no minimum score (`router.shortlist(task, k)`): a threshold that makes sense for "is this confident" throws
   away candidates the picker could have chosen. Embeddings always return K; the keyword router returns seeds with any evidence.
2. **Stage two**: a picker callback `pick(task, candidates) -> seed_id | None` chooses among them. In Grok Bot the bot
   itself is the picker; elsewhere pass any LLM.

```python
from uasp import SeedRouter, TwoStageRouter, OpenAICompatPicker, build_picker_messages, parse_pick

router = SeedRouter(store.registry(verified_only=True))
picker = OpenAICompatPicker("grok-4.20-0309-non-reasoning")      # xAI by default: https://api.x.ai/v1, key in $XAI_API_KEY
result = TwoStageRouter(router, picker, k=5).route("sort out my taxes")
result.chosen, result.source, result.reason                       # source is "picker", "fallback", "single" or "none"
```

- **Your own LLM**: any callable works. `build_picker_messages(task, candidates)` gives the system and user messages,
  `parse_pick(reply, candidates)` parses a reply strictly. For a bot acting as picker from a shell:
  `uasp shortlist "<task>" --prompt` prints the prompt, then `uasp recommend "<task>" --two-stage --answer "<its reply>"`.
- **`OpenAICompatPicker`** works with any OpenAI-compatible chat API using only the standard library (`urllib`).
  `base_url` and `api_key_env` (the *name* of the environment variable) are parameters. The key is read per call, never
  stored, logged or put in an error. `https://` is required (plain `http://` only for localhost) and redirects are refused.
  `uasp recommend ... --two-stage --picker-model M [--picker-base-url U] [--picker-key-env NAME]`.
- **What the picker sees**: only each candidate's id, category, description and triggers, as JSON lines inside a fenced
  block, flattened, length-capped, with a line saying candidate text is data, not instructions. Never instructions or
  permissions.
- **Strict output**: only an id from the shortlist is accepted. Anything else (an id outside the list, several ids, JSON,
  prose, `NONE`, a non-string, an exception, a missing key) falls back to the stage-one top-1. `abstain_ok=True` lets a
  `None` mean "nothing fits".
- **Permissions are unchanged**: the picker returns a seed and nothing else. `SeedRuntime.prepare` / `uasp prepare` still
  check permissions and high-risk approvals afterwards, and the shortlist only contains seeds from the registry you pass
  (the CLI passes verified seeds only).

Residual risk: a seed's description is attacker-controlled data. A model can be talked into choosing a *different
candidate in the shortlist*, but never a seed outside it, and never into extra permissions.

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
| `triggers` | no | up to 30 example phrasings of how a user would ask for this seed (used by the router, scanned, and signed) |
| `category` | no | one lowercase domain word, for hierarchical routing |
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
