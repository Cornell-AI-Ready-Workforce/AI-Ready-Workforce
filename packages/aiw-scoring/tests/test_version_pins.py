"""The draft 13 pins of the installed package and the score-version entry sha256."""

import hashlib
import json
from importlib.resources import files

import pytest

from aiw_scoring.version_pins import BINDING, RUBRIC, SHEETS, entry_sha256, version_pins

# A change to the rubric, its prompt files, the prompt generator, the binding, the tiers file
# or a facts sheet changes these values. Update them on purpose: imported score versions must
# name the deployed pins. binding_sha256 and facts_sha256 equal S7's binding resolution pins.
PINS = {
    "rubric_sha256": "36c96b8ce38f0a288d51dad6cb2dcb7b7728d00d7157fc30e3129018ce148bbb",
    "prompt_sha256": "167fdd59b70bc0f1c63742fa7cba1224e9245673bc91a26d98d10dd9af50882c",
    "levels_table_sha256": "aecef4ee0ad7637c8ce2b83f934be13872f254e73386fd48f24edff2d5c12899",
    "binding_sha256": "aa619117abd8b23878de32601abea37b4d4b1e3c56f7320030ae9463f57422c2",
    "tier_source_sha256": "e757c9f98343941ae14970d454a70aa5d7097543df974aa32e931d03f1737393",
    "facts_sha256": "88e0e064308ceb10677a6deec05a8d47706124e22eb5abd98370dd73efd48ce7",
}


def test_version_pins_are_the_shipped_draft13_values():
    package = files("aiw_scoring")
    pins = version_pins()
    assert pins == PINS
    rubric = package.joinpath(f"schemas/rubrics/{RUBRIC}").read_bytes()
    assert pins["rubric_sha256"] == hashlib.sha256(rubric).hexdigest()
    binding = package.joinpath("schemas/rubrics/" + BINDING.rsplit("/", 1)[1]).read_bytes()
    assert pins["binding_sha256"] == hashlib.sha256(binding).hexdigest()
    sheets = {
        f"task{task}": hashlib.sha256(package.joinpath(path).read_bytes()).hexdigest()
        for task, path in SHEETS.items()
    }
    canonical = json.dumps(sheets, sort_keys=True, separators=(",", ":")).encode()
    assert pins["facts_sha256"] == hashlib.sha256(canonical).hexdigest()


def test_entry_sha256_is_the_canonical_entry_without_its_own_key():
    entry = {"session_id": "s1", "task": 1, "dimensions": {"b": 2, "a": "é"}}
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    expected = hashlib.sha256(canonical.encode()).hexdigest()
    assert entry_sha256(entry) == expected
    assert entry_sha256({**entry, "entry_sha256": "0" * 64}) == expected
    assert entry_sha256(dict(reversed(list(entry.items())))) == expected
    assert entry_sha256({**entry, "task": 2}) != expected
    with pytest.raises(ValueError):
        entry_sha256({**entry, "task": float("nan")})
