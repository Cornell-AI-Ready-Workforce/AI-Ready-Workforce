# These copies come from equivalence_inputs, equivalence_stages and reference_manifest_io
# in the private research repository. They keep lab modules out of the platform (L525).

import hashlib
import json
import re
from pathlib import Path

from aiw_scoring.rubric import read_json
from aiw_scoring.step_prompts_v6 import study1_facts

HASH = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value) or value in (".", ".."):
        raise ValueError("reference_invalid_identifier")
    return value


def hash_value(value):
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise ValueError("reference_invalid_hash")
    return value


class ReplayError(ValueError):
    """A fixed error code; never include participant content or local paths."""


def safe_path(path):
    path = Path(path)
    if any(
        part.casefold() == "locked" or part.casefold().startswith(".env") for part in path.parts
    ) or any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ReplayError("replay_unsafe_path")
    return path


def pinned_bytes(path, expected, *, receipt=False):
    raw = safe_path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != hash_value(expected):
        raise ReplayError("replay_hash_mismatch")
    if receipt:
        sidecar = safe_path(Path(path).with_suffix(Path(path).suffix + ".sha256"))
        if sidecar.read_text().split() != [expected, Path(path).name]:
            raise ReplayError("replay_receipt_mismatch")
    return raw


def pinned_json(path, expected, *, receipt=False):
    return read_json(pinned_bytes(path, expected, receipt=receipt))


def run_facts(root, row):
    pins = row["facts_sha256"]
    pinned_bytes(Path(root) / "index.csv", pins["index"])
    result = {}
    for task, sha in pins["facts"].items():
        if task not in ("1", "2"):
            raise ReplayError("replay_task_invalid")
        facts = pinned_json(Path(root) / "facts" / f"facts-sheet-v1-task{task}.json", sha)
        value = study1_facts(facts)
        effective = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        if effective != pins["effective_facts"][task]:
            raise ReplayError("replay_effective_facts_mismatch")
        result[int(task)] = value
    return result


def safe_refusal_code(value, kind=""):
    text = str(value)
    if re.fullmatch(r"[a-z0-9_]{1,64}", text):
        return text
    return hashlib.sha256(f"{kind}\0{text}".encode()).hexdigest()
