"""L321: only fixed participant feedback text sets the copy version."""

import ast
import hashlib
import json
from pathlib import Path
import shutil
import sys

import pytest

from app.services.feedback_assistant import FEEDBACK_COPY_VERSION


ROOT = Path(__file__).resolve().parents[3]
# Append new pairs when fixed copy changes. Never replace a published version's hash.
# Python-only baseline; the frontend owns a separate hash for the same version.
FEEDBACK_COPY_SOURCE_SHA256 = {
    "v0.1.13": "5885d2fcba0f4d529495a721a2320a4c370698b923baa2f4086b2f23ca624bba",
    "v0.1.15": "5885d2fcba0f4d529495a721a2320a4c370698b923baa2f4086b2f23ca624bba",
    # The moves and legacy scorers retired with their writer copy (shadow labels, classifier and prompt notes,
    # task-neutral coaching, the action codebook).
    "v0.1.16": "fdf2f8f73c206193b56a411405fca71088e368e5ff180ec0cfffbeaa242eb104",
    "v0.1.17": "06642ebc71b267122561509c82c0a299b6bccf08b4dc0664d5a028b55d63c6c2",
    "v0.1.18": "06642ebc71b267122561509c82c0a299b6bccf08b4dc0664d5a028b55d63c6c2",
    "v0.1.19": "06642ebc71b267122561509c82c0a299b6bccf08b4dc0664d5a028b55d63c6c2",
}

# Constant values only: no dictionary keys, constructor metadata, or prompt text.
# Known limit: copy passed as a call argument or held in an unnamed local constant is not read.
PYTHON_COPY_SOURCES = {
    "feedback_chat.py": {"SUGGESTION_CHIPS", "SINGLE_FIRST_PROMPT", "SCOPE_SENTENCE", "LABEL_FLAG_ACK", "FACT_FLAG_ACK"},
    "fluency_framework.py": {"FLUENCY_DIMENSIONS", "ADAPTIVE_FLEXIBILITY_DEFINITIONS"},
}


def _text_literals(node):
    """Read text expressions, not conditions, keys, lookups, or formatting logic."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.JoinedStr):
        return [item.value for item in node.values if isinstance(item, ast.Constant)]
    if isinstance(node, ast.IfExp):
        return _text_literals(node.body) + _text_literals(node.orelse)
    if isinstance(node, ast.Dict):
        return [text for value in node.values for text in _text_literals(value)]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [text for value in node.elts for text in _text_literals(value)]
    if isinstance(node, (ast.BinOp, ast.BoolOp)):
        return [text for value in ast.iter_child_nodes(node) for text in _text_literals(value)]
    if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
        return _text_literals(node.elt)
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            if node.func.id in {"FluencyDimension", "dict"}:
                return [text for item in node.keywords if item.arg != "key" for text in _text_literals(item.value)]
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"format", "join"}:
            return _text_literals(node.func.value)
    return []


def _copy_source_fingerprint():
    texts = []
    for relative, constants in PYTHON_COPY_SOURCES.items():
        found = set()
        for node in ast.parse((ROOT / "apps/api/app/services" / relative).read_text()).body:
            name = getattr(node, "name", None)
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                target = node.targets[0] if isinstance(node, ast.Assign) else node.target
                name = target.id if isinstance(target, ast.Name) else None
            if name in constants:
                texts.extend(_text_literals(node.value))
                found.add(name)
        assert constants <= found, f"Missing guarded copy source in {relative}"
    return hashlib.sha256(json.dumps(sorted(text for text in texts if text.strip()), ensure_ascii=False).encode()).hexdigest()


def test_feedback_copy_sources_match_version(monkeypatch):
    # The backend CI job has no Node toolchain.
    monkeypatch.setenv("PATH", "")
    assert _copy_source_fingerprint() == FEEDBACK_COPY_SOURCE_SHA256.get(FEEDBACK_COPY_VERSION), (
        "Fixed feedback copy changed. Change FEEDBACK_COPY_VERSION and add a new version/hash pair "
        "to test_feedback_copy_version.py in the same commit. Never change an existing version's hash."
    )


@pytest.mark.parametrize(("path", "before", "after", "changes_copy"), [
    ("apps/api/app/services/fluency_framework.py", 'key="delegation"', 'key="delegate"', False),
    ("apps/api/app/services/feedback_chat.py", '"I can only discuss', '"I can discuss only', True),
])
def test_fingerprint_scope(tmp_path, monkeypatch, path, before, after, changes_copy):
    original = ROOT
    paths = [f"apps/api/app/services/{name}" for name in PYTHON_COPY_SOURCES]
    for relative in set(paths):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original / relative, target)
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    baseline = _copy_source_fingerprint()
    target = tmp_path / path
    source = target.read_text()
    assert before in source
    target.write_text(source.replace(before, after, 1))
    assert (_copy_source_fingerprint() != baseline) is changes_copy
