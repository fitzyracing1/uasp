import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uasp.signing import generate_private_key, load_private_key, sign_document  # noqa: E402
from uasp.trust import TrustStore, TrustedKey  # noqa: E402


def base_seed(seed_id="demo", instructions=None, perms=None):
    return {
        "seed_id": seed_id,
        "version": "1.0.0",
        "description": f"Demo seed {seed_id} for tests.",
        "tags": ["demo", seed_id],
        "required_permissions": list(perms or []),
        "instructions": list(instructions or ["Do the demo task carefully."]),
    }


@pytest.fixture
def publisher(tmp_path):
    path, pub = generate_private_key(tmp_path / "keys" / "publisher.key")
    return load_private_key(path), pub


@pytest.fixture
def attacker(tmp_path):
    path, pub = generate_private_key(tmp_path / "keys" / "attacker.key")
    return load_private_key(path), pub


@pytest.fixture
def trust_file(tmp_path, publisher):
    _, pub = publisher
    p = tmp_path / "trust.json"
    p.write_text(json.dumps({"version": 1, "keys": [{"public_key": pub, "name": "test publisher"}]}))
    return p


@pytest.fixture
def project(tmp_path):
    d = tmp_path / "project"
    d.mkdir()
    return d


def write_seed(path: Path, doc: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n")
    return path


def signed(doc: dict, key) -> dict:
    return sign_document(doc, key)
