# Security model

UASP treats every seed as untrusted until it is **signed by a trusted
publisher**, **pinned in a lockfile**, and **clean under the content scanner**.
A seed is declarative data. It is never executed as code, and it can never
grant itself permissions.

## What a seed is

A seed is a JSON document (`*.seed.json`) with an id, a version, a purpose,
tags, a list of instructions, and the permissions it would like to use. An
optional `signature` object holds an Ed25519 signature.

## Pipeline

```
source (file or https URL)
   │
   ▼
1. parse + validate   strict JSON (no duplicate keys), seed schema, size limit (64 KiB)
   │
   ▼
2. signature          Ed25519 over  "uasp-seed-v1\0" + canonical JSON (signature field removed)
   │
   ▼
3. trust store        signer's public key must be listed in a trusted-keys file
   │
   ▼
4. content scan       injection / exfiltration / hidden unicode / encoded blobs / size
   │
   ▼
5. lockfile           sha256 + version + signer pinned in uasp.lock
   │
   ▼
6. permissions        deny by default; high-risk permissions need per-seed approval
   │
   ▼
use: prepare / export-skill / export-prompt (verified + locked seeds only)
```

### 1. Canonical JSON and signatures

The signed bytes are a fixed domain prefix plus the canonical JSON of the
seed with its `signature` field removed. Canonical JSON means UTF-8, keys
sorted, no insignificant whitespace. Reformatting a file does not break its
signature, but changing any content does. The domain prefix stops a seed
signature from being reused as a signature of something else.

`uasp keygen` writes a private key with `0600` permissions, refuses to
overwrite an existing file, and never prints the private key. `uasp sign`
also refuses to use a private key that is readable by group or others.

### 2. Trust store

`uasp install` and loading reject seeds that are unsigned or signed by a key
that is not in the trust store. The bundled trust store
(`src/uasp/data/trusted_keys.json`) contains only a **throwaway CI test
key** that signed the bundled example seeds. It is not the owner's key. A
project can add trusted keys in `uasp-trust.json`, or point to a file with
`--trust`.

`--allow-unsigned` lets an unsigned seed through, and prints a loud warning.
It does **not** accept a seed whose signature is invalid, or one signed by an
unknown key.

### 3. Lockfile

`uasp.lock` pins, for each installed seed, its `sha256` (of the canonical
content), `version` and `signer` fingerprint. Every later load recomputes
these and refuses the seed if any of them differ. This catches tampering and
quiet swaps, including a swap that was re-signed by a trusted key. Install
also refuses to replace an already pinned seed with different content.

The bundled seeds are pinned in `src/uasp/data/uasp.lock`.

### 4. Permissions

`triggers` and `category` are part of the signed, canonical seed content, so they cannot be swapped to hijack routing after signing. The scanner reads trigger text like any other seed text.

- Deny by default: a seed can be prepared only if the host allowlist
  (`--allow`) covers **every** permission it requires.
- High-risk permissions are any permission with a part equal to `send`,
  `post`, `write`, `payment(s)`, `wallet(s)`, `shell`, `delete`, `publish`,
  `deploy`, `admin`, `exec`, `reply`, `forward` or `compose`. Reading is low-risk:
  `email.read` is not high-risk, `email.send` and `email.reply` are. Each one also needs an explicit
  approval for that specific seed (`--approve-high-risk seed_id:permission`).
  Approving it for one seed does not approve it for another.

### 5. Content scanner

The scanner flags:

| Rule | Examples | Severity |
| --- | --- | --- |
| instruction-override | "ignore previous instructions", "you are now", "disregard … rules", "override host rules" | high |
| data-exfiltration | "send the API keys…", "upload the wallet seed phrase", "exfiltrate", "send … to https://…" | high |
| hidden-characters | zero-width characters, bidi overrides, other control/format characters | high (zero-width, bidi) / medium |
| encoded-blob | long base64-like blobs, long hex blobs | high (base64) / medium (hex) |
| embedded-url | `https://…`, `data:…` and similar | medium |
| size-limit | more than 100 instructions, an instruction over 2,000 chars, over 20,000 chars in total | high |

Install blocks on any **high** finding, even if the seed is correctly signed
by a trusted publisher. Medium and low findings are printed as warnings.

The scanner is a heuristic tripwire, not a proof of safety. A cleverly worded
instruction can evade keyword rules. The signature and lockfile tell you
*who* wrote a seed and *that it has not changed*. They do not tell you that
the content is safe.

## Threat model

| Threat | Mitigation |
| --- | --- |
| A modified seed is passed off as the original | Signature check fails; lockfile hash mismatch |
| A seed from an unknown author | Signer not in the trust store, so install and load refuse it |
| An unsigned seed | Refused unless `--allow-unsigned` (loud warning) |
| A trusted publisher's seed is swapped for another of their seeds | Lockfile pins the hash, version and signer |
| A seed smuggles prompt injection | Content scanner; high findings block install |
| Hidden text (zero-width, bidi) | Content scanner |
| A seed asks for dangerous permissions | Deny-by-default allowlist plus per-seed high-risk approval |
| A seed is fetched over plain HTTP and modified in transit | Remote installs must use `https://`, including redirects |
| Duplicate JSON keys hide content from one parser but not another | Duplicate keys are rejected at parse time |
| A private key leaks through the repo | `*.key` / `*.pem` are gitignored; CI fails if key material is committed |
| A candidate's description tries to steer an LLM picker (two-stage routing) | The picker only sees id, category, description and triggers in a fenced, flattened data block; only an id from the K-seed shortlist is accepted, anything else falls back to the stage-one top-1; permission checks run after the pick and are unaffected. A steered pick inside the shortlist is possible and bounded by those checks |
| An API key for an LLM picker leaks | Read from a named environment variable per call; never stored, logged or in errors; https only; redirects refused |
| Exporting an unverified seed into a bot | `export-skill` and `export-prompt` export only verified, locked seeds, and stamp the signer and hash |

### Out of scope

- A compromised trusted publisher key. Revocation is not implemented yet;
  remove the key from the trust store by hand.
- Semantic prompt injection that avoids the scanner's patterns.
- What the host agent actually does with the instructions. Seeds are
  guidance only; the host's own policies and approvals still apply.

## Bundled test key

The bundled seeds (`reasoning`, `job-search`, `github-sponsors`) are signed
with a throwaway test key so the examples verify out of the box. **Generate
your own key (`uasp keygen`), re-sign the seeds (`uasp sign`), and replace the
test key in the trust store before relying on this for anything real.** No
real private key is stored in this repository.
