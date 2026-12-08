import json
import zipfile
from pathlib import Path

import pytest

from conftest import base_seed, signed, write_seed
from uasp.cli import main
from uasp.loader import SeedValidationError, load_seed_file, load_seeds, validate_document
from uasp.router import SeedRouter
from uasp.secure import SeedStore


def run(capsys, *argv):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


# ---------------- loader ----------------
def test_loader_reads_file_and_folder(tmp_path):
    write_seed(tmp_path / "seeds" / "a.seed.json", base_seed("a"))
    write_seed(tmp_path / "seeds" / "nested" / "b.seed.json", base_seed("b"))
    (tmp_path / "seeds" / "notes.txt").write_text("ignored")
    one = load_seed_file(tmp_path / "seeds" / "a.seed.json")
    assert one.seed.seed_id == "a"
    many = load_seeds([tmp_path / "seeds"])
    assert [m.seed.seed_id for m in many] == ["a", "b"]


def test_loader_reports_clear_errors(tmp_path):
    bad = tmp_path / "bad.seed.json"
    bad.write_text('{"seed_id": "Bad ID", "version": "one", "instructions": []}')
    with pytest.raises(SeedValidationError) as exc:
        load_seed_file(bad)
    msg = str(exc.value)
    assert "seed_id must match" in msg and "version must be semantic" in msg
    assert "description is required" in msg and "instructions is required" in msg


def test_loader_rejects_duplicate_keys_and_unknown_fields(tmp_path):
    dup = tmp_path / "dup.seed.json"
    dup.write_text('{"seed_id": "a", "seed_id": "b"}')
    with pytest.raises(SeedValidationError, match="duplicate key"):
        load_seed_file(dup)
    assert any("unknown field" in e for e in validate_document({**base_seed(), "exec": "rm -rf /"}))


def test_schema_file_is_valid_json_and_matches_fields():
    from importlib import resources
    schema = json.loads(resources.files("uasp").joinpath("data", "seed.schema.json").read_text())
    assert schema["required"] == ["seed_id", "version", "description", "instructions"]
    assert "signature" in schema["properties"]


# ---------------- CLI ----------------
def test_cli_list_show_bundled(capsys, tmp_path):
    code, out, _ = run(capsys, "list", "--dir", str(tmp_path))
    assert code == 0
    assert "job-search" in out and "verified+locked" in out
    code, out, _ = run(capsys, "show", "github-sponsors", "--dir", str(tmp_path))
    assert code == 0 and "signer: ed25519:" in out


def test_cli_new_validate_sign_verify(capsys, tmp_path, publisher):
    key_path = tmp_path / "keys" / "publisher.key"
    seed = tmp_path / "mine.seed.json"
    code, _, _ = run(capsys, "new", "my-seed", "--out", str(seed))
    assert code == 0
    code, out, _ = run(capsys, "validate", str(seed))
    assert code == 0 and "VALID" in out and "unsigned" in out
    code, out, _ = run(capsys, "sign", str(seed), "--key", str(key_path))
    assert code == 0 and "signed" in out
    code, out, _ = run(capsys, "verify", str(seed), "--trust", str(_trust(tmp_path, publisher)))
    assert code == 0 and "trusted: yes" in out


def _trust(tmp_path, publisher):
    _, pub = publisher
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"version": 1, "keys": [{"public_key": pub}]}))
    return p


def test_cli_validate_invalid(capsys, tmp_path):
    bad = tmp_path / "bad.seed.json"
    bad.write_text("{not json")
    code, out, _ = run(capsys, "validate", str(bad))
    assert code == 1 and "invalid JSON" in out


def test_cli_install_then_prepare(capsys, tmp_path, project, publisher):
    key, _ = publisher
    trust = _trust(tmp_path, publisher)
    src = write_seed(tmp_path / "helper.seed.json", signed(base_seed("helper", perms=["web.read"]), key))
    code, out, _ = run(capsys, "install", str(src), "--dir", str(project), "--trust", str(trust))
    assert code == 0 and "pinned in" in out
    code, out, err = run(capsys, "prepare", "help me", "helper", "--dir", str(project), "--trust", str(trust))
    assert code == 2 and "not in the host allowlist" in err
    code, out, _ = run(capsys, "prepare", "help me", "helper", "--allow", "web.read",
                       "--dir", str(project), "--trust", str(trust))
    assert code == 0 and "SEED helper v1.0.0" in out and "[provenance] helper" in out


def test_cli_export_refuses_unverified(capsys, tmp_path, project, publisher):
    key, _ = publisher
    trust = _trust(tmp_path, publisher)
    src = write_seed(tmp_path / "helper.seed.json", signed(base_seed("helper"), key))
    run(capsys, "install", str(src), "--dir", str(project), "--trust", str(trust))
    installed = project / ".uasp" / "seeds" / "helper.seed.json"
    doc = json.loads(installed.read_text())
    doc["description"] = "changed"
    installed.write_text(json.dumps(doc))
    code, _, err = run(capsys, "export-skill", "helper", "--dir", str(project), "--trust", str(trust))
    assert code == 2 and "failed verification" in err
    code, _, err = run(capsys, "export-prompt", "helper", "--dir", str(project), "--trust", str(trust))
    assert code == 2


# ---------------- export ----------------
def test_export_skill_output(capsys, tmp_path):
    out_dir = tmp_path / "skills"
    code, out, _ = run(capsys, "export-skill", "job-search", "--out", str(out_dir), "--dir", str(tmp_path))
    assert code == 0
    text = (out_dir / "job-search" / "SKILL.md").read_text()
    assert text.startswith("---\nname: job-search\ndescription: ")
    assert "\n---\n" in text[4:]
    assert "## Purpose" in text and "## Instructions" in text
    assert "guidance only" in text and "grants no permissions" in text
    assert "Signer: `ed25519:" in text and "SHA-256" in text
    store = SeedStore(tmp_path)
    assert store.verdict("job-search").loaded.sha256 in text


def test_export_prompt_output(capsys, tmp_path):
    code, out, _ = run(capsys, "export-prompt", "github-sponsors", "--dir", str(tmp_path))
    assert code == 0
    assert "SEED github-sponsors v1.0.0" in out
    assert "guidance only" in out
    assert "Signer: ed25519:" in out and "SHA-256: " in out


# ---------------- router ----------------
@pytest.mark.parametrize("task,expected", [
    ("find me remote python jobs", ["job-search"]),
    ("get more github sponsors", ["github-sponsors"]),
])
def test_router_ranking_bundled(tmp_path, task, expected):
    router = SeedRouter(SeedStore(tmp_path).registry())
    assert [s.seed_id for s in router.recommend(task)] == expected


def test_router_whole_word_matching(tmp_path):
    from uasp.models import Seed
    from uasp.registry import SeedRegistry
    reg = SeedRegistry()
    reg.register(Seed("media", "1.0.0", "mediocre stuff", ["nothing"], tags=["media"]))
    # 'me' must not match inside 'media'/'mediocre'.
    assert SeedRouter(reg, min_score=1).recommend("me") == ()
    assert [s.seed_id for s in SeedRouter(reg).recommend("media")] == ["media"]


def test_router_min_score_filters_instruction_only_hits():
    from uasp.models import Seed
    from uasp.registry import SeedRegistry
    reg = SeedRegistry()
    reg.register(Seed("alpha", "1.0.0", "alpha", ["mentions banana once"], tags=["alpha"]))
    assert SeedRouter(reg).recommend("banana") == ()
    assert [s.seed_id for s in SeedRouter(reg, min_score=1).recommend("banana")] == ["alpha"]


# ---------------- packaging ----------------
def test_bundled_data_present_in_built_wheel(tmp_path):
    import subprocess, sys
    root = Path(__file__).resolve().parents[1]
    res = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(tmp_path), str(root)],
                         capture_output=True, text=True)
    if res.returncode != 0:
        pytest.skip("pip wheel unavailable: " + res.stderr[-200:])
    wheel = next(tmp_path.glob("uasp-*.whl"))
    names = zipfile.ZipFile(wheel).namelist()
    for needed in ["uasp/data/seeds/job-search.seed.json", "uasp/data/uasp.lock",
                   "uasp/data/trusted_keys.json", "uasp/data/seed.schema.json"]:
        assert needed in names, needed
