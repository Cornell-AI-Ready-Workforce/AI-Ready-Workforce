"""Mutate in memory, then repin sections in isolated contract trees."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

from aiw_scoring.rubric import DEFAULT_RUBRIC

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "aiw_scoring"


def pin_file(pin):
    """The package file a rubric pin names. Pins keep the private research repository layout
    (L525): src/aiw_research/X is the package's X, and rating/X is the package's rating/X."""
    return PACKAGE / str(pin).removeprefix("src/aiw_research/")


def inline_document():
    document = json.loads(DEFAULT_RUBRIC.read_bytes())
    for field, value in document.items():
        if isinstance(value, dict) and "$include" in value:
            document[field] = json.loads(pin_file(value["$include"]["file"]).read_bytes())
    return document


def copy_references(document, destination, *, overwrite=True):
    """Copy only explicit package and approved-facts pins into a temporary tree."""

    def copy(value):
        if isinstance(value, dict):
            if {"file", "block", "sha256"} <= value.keys():
                target = destination / value["file"]
                target.parent.mkdir(parents=True, exist_ok=True)
                if overwrite or not target.exists():
                    target.write_bytes(pin_file(value["file"]).read_bytes())
            for child in value.values():
                copy(child)
        elif isinstance(value, list):
            for child in value:
                copy(child)

    copy(document)


def repin(root, reference, body):
    path = root / reference["file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    reference["sha256"] = hashlib.sha256(body).hexdigest()


def write_document(root, document):
    """Preserve the real section layout without overwriting edited dependencies."""
    layout = json.loads(DEFAULT_RUBRIC.read_bytes())
    copy_references(layout, root, overwrite=False)
    copy_references(inline_document(), root, overwrite=False)
    output = deepcopy(document)
    for field, value in layout.items():
        if isinstance(value, dict) and "$include" in value and field in output:
            section = output[field]
            if isinstance(section, dict) and "$include" in section:
                continue
            reference = deepcopy(value)
            body = (json.dumps(section, separators=(",", ":")) + "\n").encode()
            repin(root, reference["$include"], body)
            output[field] = reference
    path = root / "rubric.json"
    path.write_text(json.dumps(output, separators=(",", ":")) + "\n")
    return path
