"""Repin a scenario binding to synthetic facts sheets in a temporary tree."""

import hashlib
import json

from rubric_fixture import copy_references, repin

from aiw_scoring.engine_score import effective_facts
from aiw_scoring.rubric import SCHEMAS

STUDY1_BINDING = SCHEMAS / "study1-binding.json"


def write_binding(root, sheets, *, overlay=None, edit=None, **changes):
    """study1-binding.json with its facts pins repinned to ``sheets`` (task -> facts).

    ``overlay`` repins the overlay document; ``changes`` replace top-level keys after
    the effective hashes are set, then ``edit`` changes the document in place. Writes
    root/binding.json and returns its path.
    """
    document = json.loads(STUDY1_BINDING.read_bytes())
    copy_references(document, root)
    if overlay is not None:
        repin(root, document["overlay"], json.dumps(overlay).encode())
    fields = json.loads((root / document["overlay"]["file"]).read_bytes())
    for row in document["facts"]:
        facts = sheets[row["task"]]
        repin(root, row["approved"], json.dumps(facts).encode())
        effective = json.dumps(effective_facts(facts, fields), sort_keys=True).encode()
        row["effective_sha256"] = hashlib.sha256(effective).hexdigest()
    document.update(changes)
    if edit is not None:
        edit(document)
    path = root / "binding.json"
    path.write_text(json.dumps(document))
    return path
