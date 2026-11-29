"""The saved-run leaf checks copied from the private research repository (L525),
on synthetic files only.

The pinned_bytes and safe_refusal_code cases come from test_equivalence_inputs,
test_equivalence_panel_inputs and test_equivalence_outcomes in the private research
repository. These cases omit the lab modules those tests also drive.
"""

import hashlib
import json

import pytest
from rerun_fixture import SOURCE, build

from aiw_scoring.saved_inputs import (
    ReplayError,
    hash_value,
    identifier,
    pinned_bytes,
    pinned_json,
    run_facts,
    safe_path,
    safe_refusal_code,
)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def test_identifier_and_hash_value_accept_only_their_shapes():
    assert identifier("run-b.r1_x") == "run-b.r1_x"
    for value in ("", ".", "..", "-lead", "a/b", "a b", 7, None):
        with pytest.raises(ValueError, match="^reference_invalid_identifier$"):
            identifier(value)
    assert hash_value("a" * 64) == "a" * 64
    for value in ("a" * 63, "A" * 64, "g" * 64, 0):
        with pytest.raises(ValueError, match="^reference_invalid_hash$"):
            hash_value(value)


def test_safe_path_refuses_locked_env_and_symlinked_parents(tmp_path):
    plain = tmp_path / "plain" / "file.json"
    assert safe_path(plain) == plain
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    for path in (tmp_path / "Locked" / "a", tmp_path / ".env.local" / "a", tmp_path / "link" / "a"):
        with pytest.raises(ReplayError, match="^replay_unsafe_path$"):
            safe_path(path)


def test_pinned_bytes_checks_the_hash_and_the_receipt_sidecar(tmp_path):
    path = tmp_path / "stage-a.json"
    raw = b'{"synthetic": true}\n'
    path.write_bytes(raw)
    (tmp_path / "stage-a.json.sha256").write_text(f"{sha(raw)}  stage-a.json\n")
    assert pinned_bytes(path, sha(raw), receipt=True) == raw
    assert pinned_json(path, sha(raw)) == {"synthetic": True}
    with pytest.raises(ReplayError, match="^replay_hash_mismatch$"):
        pinned_bytes(path, sha(raw + b" "))
    (tmp_path / "stage-a.json.sha256").write_text(f"{sha(raw)}  other.json\n")
    with pytest.raises(ReplayError, match="^replay_receipt_mismatch$"):
        pinned_bytes(path, sha(raw), receipt=True)


def test_run_facts_reads_pinned_sheets_and_checks_tasks_and_effective_facts(tmp_path):
    root, _ = build(tmp_path)
    pins = json.loads((root / SOURCE / "config.json").read_bytes())["sha256"]
    facts = run_facts(root, dict(facts_sha256=pins))
    assert set(facts) == {1, 2}
    bad_task = {**pins, "facts": {**pins["facts"], "3": pins["facts"]["1"]}}
    with pytest.raises(ReplayError, match="^replay_task_invalid$"):
        run_facts(root, dict(facts_sha256=bad_task))
    bad_effective = {**pins, "effective_facts": {**pins["effective_facts"], "1": "0" * 64}}
    with pytest.raises(ReplayError, match="^replay_effective_facts_mismatch$"):
        run_facts(root, dict(facts_sha256=bad_effective))


def test_safe_refusal_code_keeps_codes_and_hashes_text():
    code = "reference_manifest_hash_mismatch"
    assert safe_refusal_code(code) == code
    hashed = safe_refusal_code("private alpha", "KeyError")
    assert len(hashed) == 64 and "private" not in hashed
    assert hashed != safe_refusal_code("private alpha", "ValueError")
    assert hashed != safe_refusal_code("private beta", "KeyError")
