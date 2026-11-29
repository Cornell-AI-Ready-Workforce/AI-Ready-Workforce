"""The Delegation reply scan follows the two arms' package schema difference."""

import base64
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from test_d2_delegation import DelegationFake, d2, dr
from test_d2_delegation import delegation_plan as delegation_plan
from test_engine_packet import A1

from aiw_scoring import rubric_schemas
from aiw_scoring.library_selection import library_choice


def test_scan_counts_a_third_schema_removed_field(
    delegation_plan: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d2.run(delegation_plan, transport=DelegationFake(), max_workers=1)
    original = rubric_schemas.generate_schemas
    field = "del_synthetic_removed"

    def planted(rubric: Any, facts: dict) -> dict:
        schemas = deepcopy(original(rubric, facts))
        if not library_choice(rubric):
            properties = schemas["delegation"]["properties"]
            properties[field] = deepcopy(properties["del_reassigns"])
        return schemas

    monkeypatch.setattr(rubric_schemas, "generate_schemas", planted)
    path = delegation_plan / "calls" / A1 / "A/1/reply.json"
    saved = d2.read_json(path)
    envelope = json.loads(base64.b64decode(saved["reply"]["body"]))
    message = envelope["choices"][0]["message"]
    content = json.loads(message["content"])
    content[field] = []
    message["content"] = json.dumps(content)
    message["reasoning_content"] = json.dumps({field: []})
    saved["reply"]["body"] = base64.b64encode(json.dumps(envelope).encode()).decode()
    d2.write_json(path, saved)

    result = dr.report(delegation_plan)
    scan = next(row for row in result["scan"] if row["session_id"] == A1 and row["pass"] == "A")
    assert scan["content_removed_fields"] == 3
    assert scan["reasoning_removed_fields"] == 1
    assert scan["reasoning_explicit_references"] == 1
    assert d2.load_manifest(delegation_plan)["removed_fields"] == ["del_reassigns"]
