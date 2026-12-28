from __future__ import annotations


import pytest
from pydantic import ValidationError

from app.schemas.intake import BusinessContextPack, BusinessContextPackCreate, BusinessContextPackUpdate
from app.services.generator_intake import (
    _candidate_artifacts,
    _source_pack_materials,
)
from app.schemas import intake


VALID_MATERIAL_HINTS = [
    {
        "name": "queue_snapshot.csv",
        "hint": "Queue snapshot with priority and policy flags",
    },
    {
        "name": "refund_policy.md",
        "hint": "Refund policy with exception rules",
    },
]


def _pack(*, materials_hints: list[dict[str, str]]) -> BusinessContextPack:
    return BusinessContextPack(
        tenant_id="tenant_a",
        name="Support operations",
        role_focus="support_operations",
        role_context={"business_unit": "Customer Operations"},
        job_description="Review risky queues and prepare escalations.",
        core_task_description="Reconcile queue evidence against policy.",
        materials_hints=materials_hints,
    )


def test_material_hint_requires_a_non_empty_basename_with_extension_and_hint() -> None:
    material_hint = intake.MaterialHint.model_validate(
        {"name": "queue_snapshot.csv", "hint": " Queue evidence "}
    )

    assert material_hint.name == "queue_snapshot.csv"
    assert material_hint.hint == "Queue evidence"

    for invalid in (
        {"name": "", "hint": "Queue evidence"},
        {"name": "queue_snapshot", "hint": "Queue evidence"},
        {"name": "inputs/queue_snapshot.csv", "hint": "Queue evidence"},
        {"name": r"inputs\queue_snapshot.csv", "hint": "Queue evidence"},
        {"name": " queue_snapshot.csv ", "hint": "Queue evidence"},
        {"name": "queue snapshot.csv", "hint": "Queue evidence"},
        {"name": "queue_snapshot.csv", "hint": "   "},
    ):
        with pytest.raises(ValidationError):
            intake.MaterialHint.model_validate(invalid)


def test_all_business_context_contracts_use_material_hint_objects_only() -> None:
    valid_payloads = (
        (
            BusinessContextPackCreate,
            {
                "name": "Support operations",
                "role_focus": "support_operations",
                "role_context": {},
                "job_description": "Review support queues.",
                "core_task_description": "Reconcile queue evidence.",
                "materials_hints": VALID_MATERIAL_HINTS,
            },
        ),
        (
            BusinessContextPackUpdate,
            {"materials_hints": VALID_MATERIAL_HINTS},
        ),
        (
            BusinessContextPack,
            {
                "tenant_id": "tenant_a",
                "name": "Support operations",
                "role_focus": "support_operations",
                "job_description": "Review support queues.",
                "materials_hints": VALID_MATERIAL_HINTS,
            },
        ),
    )

    for model, payload in valid_payloads:
        parsed = model.model_validate(payload)
        assert [item.model_dump() for item in parsed.materials_hints] == VALID_MATERIAL_HINTS
        with pytest.raises(ValidationError):
            model.model_validate({**payload, "materials_hints": ["queue_snapshot.csv"]})


def test_intake_uses_declared_material_names_and_hints_without_fallback_naming() -> None:
    pack = _pack(materials_hints=VALID_MATERIAL_HINTS)

    assert _candidate_artifacts(pack) == [
        {
            "type": "csv",
            "name": "queue_snapshot.csv",
            "description": "Queue snapshot with priority and policy flags",
            "source": "ws6_employer_intake",
        },
        {
            "type": "md",
            "name": "refund_policy.md",
            "description": "Refund policy with exception rules",
            "source": "ws6_employer_intake",
        },
    ]
    declared_materials = {
        material.title: material for material in _source_pack_materials(pack)
    }
    assert declared_materials["queue_snapshot.csv"].content == (
        "Queue snapshot with priority and policy flags"
    )
    assert declared_materials["queue_snapshot.csv"].metadata["artifact_name"] == (
        "queue_snapshot.csv"
    )
    assert declared_materials["refund_policy.md"].content == (
        "Refund policy with exception rules"
    )

    assert _candidate_artifacts(_pack(materials_hints=[])) == []
