import pytest

from helpers import create_two_attempt_candidate_workspace_family

from app.schemas.task_families import TaskFamilyFlowConfig
from app.services.instrument_snapshot import build_instrument_snapshot


@pytest.mark.parametrize('label,protocol', [
    pytest.param('primary_label', 'generic_v3', id='primary_label-generic_v3'),
    pytest.param('email_label', 'generic_v3', id='email_label-generic_v3'),
    pytest.param('primary_source_label', 'generic_v3', id='primary_source_label-generic_v3'),
])
def test_family_requires_feedback_labels_before_freeze(client, protocol, label):
    from app.services.instrument_snapshot import InstrumentSnapshotError
    family = create_two_attempt_candidate_workspace_family()
    config = family.flow_config.model_dump(mode="json")
    config.update(deliverable_roles={"action_plan": "primary", "stakeholder_note": "email"},
                  deliverable_labels={"action_plan": "plan", "stakeholder_note": "email"},
                  primary_source_label="request email")
    if protocol == "generic_v3":
        config["assistant_persona"] = protocol
        for attempt in config["attempts"]:
            attempt["company"] = "Example"
    else:
        config["scoring_protocol"] = protocol
    if label == "primary_source_label":
        config.pop(label)
    else:
        config["deliverable_labels"].pop("action_plan" if label == "primary_label" else "stakeholder_note")
    family.flow_config = TaskFamilyFlowConfig.model_validate(config)
    with pytest.raises(InstrumentSnapshotError, match=f"feedback_label_required:{label}"):
        build_instrument_snapshot(family, tenant_id="tenant_a")


def test_assistant_persona_is_frozen_from_family(client):
    family = create_two_attempt_candidate_workspace_family()
    family.flow_config = TaskFamilyFlowConfig.model_validate(
        {
            **family.flow_config.model_dump(mode="json"),
            "assistant_persona": "generic_v3",
            "deliverable_roles": {"action_plan": "primary", "stakeholder_note": "email"},
            "deliverable_labels": {"action_plan": "plan", "stakeholder_note": "email"},
            "primary_source_label": "request email",
            "attempts": [
                {**attempt.model_dump(mode="json"), "company": company}
                for attempt, company in zip(family.flow_config.attempts, ["Meridian Home Supply Co.", "Tessellate"])
            ],
        }
    )
    snapshot = build_instrument_snapshot(family, tenant_id="tenant_a")
    assert snapshot["snapshot_version"] == "1.1"
    assert snapshot["assistant_persona"] == "generic_v3"
    second = build_instrument_snapshot(family, tenant_id="tenant_a", attempt_key="attempt_2")
    assert snapshot["attempt"]["company"] == "Meridian Home Supply Co."
    assert second["attempt"]["company"] == "Tessellate"
    family.flow_config.attempts[0].company = "Changed authoring company"
    assert snapshot["attempt"]["company"] == "Meridian Home Supply Co."
    family.flow_config.assistant_persona = None
    assert snapshot["assistant_persona"] == "generic_v3"
    assert snapshot["flow_config"]["assistant_persona"] == "generic_v3"
    family.flow_config.deliverable_labels["action_plan"] = "Changed authoring label"
    family.flow_config.primary_source_label = "Changed source label"
    assert snapshot["flow_config"]["deliverable_labels"]["action_plan"] == "plan"
    assert snapshot["flow_config"]["primary_source_label"] == "request email"
    assert build_instrument_snapshot(family, tenant_id="tenant_a")["assistant_persona"] == "legacy"


@pytest.mark.parametrize("missing_company", [None, "   "])
@pytest.mark.parametrize("attempt_index", [0, 1])
def test_v3_requires_company_for_every_attempt(missing_company, attempt_index):
    attempts = [
        {
            "key": "attempt_1",
            "pack_variant": "baseline",
            "rubric_behavior": "baseline",
            "company": "Meridian Home Supply Co.",
        },
        {"key": "attempt_2", "pack_variant": "near_transfer", "rubric_behavior": "baseline", "company": "Tessellate"},
    ]
    attempts[attempt_index]["company"] = missing_company
    with pytest.raises(ValueError, match=f"generic_v3_company_required:attempt_{attempt_index + 1}"):
        TaskFamilyFlowConfig.model_validate(
            {"assistant_persona": "generic_v3", "attempt_mode": "two_attempt", "attempts": attempts}
        )
    # Existing families need no company.
    TaskFamilyFlowConfig.model_validate({"attempt_mode": "two_attempt", "attempts": attempts})
