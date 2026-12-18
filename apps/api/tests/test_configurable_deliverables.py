"""L547: a task may have any number and kind of deliverables, each with a role and a label."""
from __future__ import annotations

import pytest
import yaml

from app.repositories.runtime import source_pack_repository
from app.services.data_pack_validation import DataPackValidationError, validate_data_pack
from test_authored_manifest_generation import _authored_content, _load_script, _write_manifest


def _three_deliverable_family(problem):
    """Task 1: a plan document and two emails, each with its own role and label (L547). Task 2: the plan only."""
    from helpers import create_two_attempt_candidate_workspace_family
    from app.schemas.task_families import TaskFamilyFlowConfig

    family = create_two_attempt_candidate_workspace_family()
    first = source_pack_repository.get_pack(family.flow_config.attempts[0].source_pack_id)
    note = next(material for material in first.materials if material.metadata.get('deliverable') == 'stakeholder_note')
    first.materials.append(note.model_copy(deep=True, update={
        'id': 'leader_note_draft', 'metadata': {**note.metadata, 'deliverable': 'leader_note', 'id': 'leader_note_draft',
                                                'path': 'outputs/leader_note.md'}}))
    source_pack_repository.save_pack(first)
    second = source_pack_repository.get_pack(family.flow_config.attempts[1].source_pack_id)
    for material in second.materials:
        if material.metadata.get('deliverable') == ('action_plan' if problem == 'no_primary' else 'stakeholder_note'):
            material.metadata['candidate_visible'] = False
    source_pack_repository.save_pack(second)
    roles = {'action_plan': 'primary', 'stakeholder_note': 'welcome_email', 'leader_note': 'leader_note'}
    if problem == 'two_primaries':
        roles['leader_note'] = 'primary'
    flow = family.flow_config.model_dump(mode='json')
    flow['attempts'] = [{**attempt, 'company': 'Example'} for attempt in flow['attempts']]
    family.flow_config = TaskFamilyFlowConfig.model_validate({
        **flow, 'deliverable_roles': roles})
    return family


@pytest.mark.parametrize('problem', [None, 'no_primary', 'two_primaries'])
def test_a_task_may_have_any_number_of_deliverables_with_one_primary(client, problem):
    family = _three_deliverable_family(problem)
    if problem is None:
        assert len(validate_data_pack(family, tenant_id='tenant_a')) == 2
    else:
        expected = {'no_primary': 'attempt_2:primary_count:0', 'two_primaries': 'attempt_1:primary_count:2'}[problem]
        with pytest.raises(DataPackValidationError, match=f'^flow_config_deliverable_roles_mismatch:{expected}$'):
            validate_data_pack(family, tenant_id='tenant_a')


ROLE_ID = " (a role id matches ^[a-z][a-z0-9_]*$)"
# Each roles map with its refusal detail after flow_config_deliverable_roles_invalid:, or None when valid.
ROLE_CASES = [
    ({'plan': 'primary', 'welcome': 'welcome_email', 'note': 'leader_note'}, None),
    ({'plan': 'primary'}, None),
    ({'plan': 'primary', 'update_to_dana': 'email', 'update_to_yusuf': 'email'}, None),
    ({'plan': 'plan', 'note': 'email'}, 'primary_missing'),
    ({'plan': 'primary', 'note': 'primary_source'}, 'primary_source:note'),
    ({'plan': 'primary', 'note': 'Leader note'}, 'role_id:note:Leader note' + ROLE_ID),
    ({'plan': 'primary', ' ': 'email'}, 'slot_blank'),
]


def test_publication_checks_labels_of_a_steps_family_without_a_persona(client):
    """A steps_v1 family with no persona and a package binding: duplicate labels refuse at publication."""
    from bound_family import STUDY1_BINDING
    from app.schemas.task_families import TaskFamilyFlowConfig

    family = _three_deliverable_family(None)
    flow = family.flow_config.model_dump(mode='json')
    family.flow_config = TaskFamilyFlowConfig.model_validate({
        **flow, 'scoring_protocol': 'steps_v1', 'scoring_binding': dict(STUDY1_BINDING),
        'deliverable_labels': {'action_plan': 'plan', 'stakeholder_note': 'email', 'leader_note': 'email'},
        'primary_source_label': 'request email'})
    assert family.flow_config.assistant_persona is None
    with pytest.raises(DataPackValidationError, match='^feedback_label_repeated:attempt_1:email$'):
        validate_data_pack(family, tenant_id='tenant_a', catalog_quotes=True)


@pytest.mark.parametrize(('roles', 'detail'), ROLE_CASES)
def test_flow_config_roles_are_any_ids_with_a_primary(roles, detail):
    from app.schemas.task_families import TaskFamilyFlowConfig

    if detail is None:
        assert TaskFamilyFlowConfig.model_validate({'deliverable_roles': roles}).deliverable_roles == roles
    else:
        with pytest.raises(ValueError) as caught:
            TaskFamilyFlowConfig.model_validate({'deliverable_roles': roles})
        assert f'flow_config_deliverable_roles_invalid:{detail}' in str(caught.value)


@pytest.mark.parametrize(('roles', 'detail'), [
    ({'decision_memo': 'primary', 'update': 'email'}, None),
    ({'decision_memo': 'primary', 'update': 'unknown'}, None),
    ({'decision_memo': 'primary'}, None),
    ({'decision_memo': 'primary', 'update': 'primary'}, None),
    ({'': 'primary', 'update': 'email'}, 'slot_blank'),
    ({'decision_memo': 'memo', 'update': 'email'}, 'primary_missing'),
    ({'decision_memo': 'primary', 'update': 'primary_source'}, 'primary_source:update'),
])
def test_authored_deliverable_roles_validate_at_manifest_and_api(client, admin_headers, tmp_path, roles, detail):
    from app.schemas.intake import IntakeDraftTaskFamilyRequest

    module = _load_script('mint_variant')
    path = _write_manifest(tmp_path, generation_mode='authored', authored_content=_authored_content())
    manifest = yaml.safe_load(path.read_text())
    manifest['flow_config']['deliverable_roles'] = roles
    path.write_text(yaml.safe_dump(manifest))
    payload = module.build_draft_payload(manifest)
    # Any role ids with a primary (L547); one primary per task is the data-pack check.
    if detail is None:
        assert module.load_manifest(path)['flow_config']['deliverable_roles'] == roles
        assert IntakeDraftTaskFamilyRequest.model_validate(payload).model_dump()['flow_config']['deliverable_roles'] == roles
    else:
        for check in (lambda: module.load_manifest(path), lambda: IntakeDraftTaskFamilyRequest.model_validate(payload)):
            with pytest.raises(ValueError) as caught:
                check()
            assert f'flow_config_deliverable_roles_invalid:{detail}' in str(caught.value)
    intake = client.post('/v1/business-context/packs', headers=admin_headers, json=module.build_intake_payload(manifest))
    assert intake.status_code == 201, intake.text
    response = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, 'Idempotency-Key': 'deliverable-roles-validation'}, json=payload,
    )
    assert response.status_code == (202 if detail is None else 422), response.text


ACME_FLOW = dict(
    deliverable_roles=dict(onboarding_plan="primary", welcome_email="welcome_email", leader_note="leader_note"),
    deliverable_labels=dict(onboarding_plan="onboarding plan", welcome_email="welcome email",
                            leader_note="note to the leader"),
    primary_source_label="leader request")
ACME_LABELS = dict(primary_label="onboarding plan", welcome_email_label="welcome email",
                  leader_note_label="note to the leader", primary_source_label="leader request")
RD_LABELS = dict(primary_label="plan", email_label="email", primary_source_label="request email")


def _snapshot(flow, slots):
    materials = [dict(metadata=dict(candidate_visible=True, deliverable=slot)) for slot in slots]
    materials.append(dict(metadata=dict(candidate_visible=False, deliverable="leader_note")))
    return dict(flow_config=flow, pack=dict(materials=materials))


def test_labels_keep_one_per_role_in_the_recovery_day_order():
    from app.services.feedback_labels import feedback_labels_from_flow_config, feedback_labels_from_snapshot

    flow = {**ACME_FLOW, "deliverable_roles": {"welcome_email": "welcome_email", **ACME_FLOW["deliverable_roles"]}}
    labels = feedback_labels_from_flow_config(flow, flow["deliverable_roles"])
    assert list(labels.items()) == list(ACME_LABELS.items())
    # A session's labels name its own task's deliverables only.
    task2 = feedback_labels_from_snapshot(_snapshot(ACME_FLOW, ["onboarding_plan", "welcome_email"]))
    assert task2 == dict(primary_label="onboarding plan", welcome_email_label="welcome email",
                         primary_source_label="leader request")
    single = feedback_labels_from_snapshot(_snapshot(ACME_FLOW, ["onboarding_plan"]))
    assert list(single) == ["primary_label", "primary_source_label"]


@pytest.mark.parametrize(("labels", "expected"), [
    (ACME_LABELS, ("your onboarding plan, your welcome email or your note to the leader",
                  "onboarding plan, welcome email and note to the leader",
                  '"the AI", "your onboarding plan", "your welcome email" and "your note to the leader"')),
    (RD_LABELS, ("your plan or your email", "plan and email", '"the AI", "your plan" and "your email"')),
    (dict(primary_label="plan", primary_source_label="request email"),
     ("your plan", "plan", '"the AI" and "your plan"')),
])
def test_label_lists_name_every_deliverable(labels, expected):
    from aiw_scoring.cards_b_prompts import render_labels
    from app.services.feedback_labels import render_feedback_labels

    text = "{deliverables_or}|{deliverables_and}|{quoted_names}|{primary_source_label}"
    assert render_feedback_labels(text, labels) == "|".join((*expected, labels["primary_source_label"]))
    assert render_labels(text, labels) == render_feedback_labels(text, labels)


def test_chat_final_review_example_counts_the_deliverables():
    from app.services.feedback_labels import render_feedback_labels
    from app.services.steps_chat import STEPS_CHAT_PROMPT

    def needs(labels):
        return next(line for line in render_feedback_labels(STEPS_CHAT_PROMPT, labels).split("\n")
                    if line.startswith("final_review, right")).rsplit("This move needs ", 1)[1]

    assert needs(ACME_LABELS) == 'all final documents read again before you submit."'
    assert needs(RD_LABELS) == 'both final documents read again before you submit."'


# sha256 of the pre-L547 Recovery Day renders: the card system text, the chat system text, the
# tip check and repair texts, and the three response schemas (sort_keys JSON).
# card_system carries rule A (owner picks, 11 Nov): one rules line and two examples lines.
# chat_system carries the steps line on card steps (D6, fix round 4): the "Move:" line of the steps chat prompt.
RD_RENDER_SHA256 = {
    "card_system": "8bcaf39661761332469a9631c582a802d5b3aed0e64639acd150132195220524",
    "chat_system": "ec9aa5225f96e7e6108e680fee6cadb8646dc59b498bf70a49c8525478a4d5e8",
    "tip_check": "7da5aa025205d2ddd4010a23bb6f0e44c4df708714ed8eb99d0974c9fc1e99d0",
    "tip_repair": "375d389d8f1a093b7e88b46d160b979bdf19561f43ff3af42bdaa53528054b05",
    "chat_schema": "8ade580bfeda07c41918d6c1db0890541fbb43f60c2d43b90e296e669a0ed3e2",
    "tip_schema": "600a5f87451d97c4a668253d807f9f712cd311d14136ff407ce6885958b0faa0",
    "check_schema": "5e73e776abadbb49357d08d13f20ba6b28ff0a1e1a8923decdd34e483cb0225d",
}


def test_recovery_day_renders_stay_byte_identical():
    import hashlib
    import json

    from aiw_scoring.cards_b_prompts import load_card_prompts, render_labels
    from app.services.feedback_assistant import (TIP_CHECK_PROMPT, TIP_REPAIR_PROMPT, TipBatch, TipChecks,
                                                 feedback_response_schema)
    from app.services.feedback_chat import ChatReply
    from app.services.feedback_labels import render_feedback_labels
    from app.services.feedback_prose import WRITING_STANDARD
    from app.services.steps_chat import STEPS_CHAT_PROMPT

    prompts = load_card_prompts()
    bundle = {"feedback_labels": RD_LABELS, "moves": [{"move_id": "dil_6"}], "plan_items": []}
    renders = {
        "card_system": render_labels("\n".join((
            "## Rules", prompts.rules, WRITING_STANDARD, "## Definitions", prompts.definitions,
            "## Examples", prompts.examples, "## Output", prompts.output)), RD_LABELS),
        "chat_system": render_feedback_labels(STEPS_CHAT_PROMPT, RD_LABELS),
        "tip_check": render_feedback_labels(TIP_CHECK_PROMPT, RD_LABELS),
        "tip_repair": render_feedback_labels(TIP_REPAIR_PROMPT, RD_LABELS),
        **{name: json.dumps(feedback_response_schema(model, bundle), sort_keys=True)
           for name, model in (("chat_schema", ChatReply), ("tip_schema", TipBatch), ("check_schema", TipChecks))},
    }
    assert {name: hashlib.sha256(text.encode()).hexdigest() for name, text in renders.items()} == RD_RENDER_SHA256


def test_cards_evidence_names_each_final_file_by_its_role():
    from types import SimpleNamespace

    from app.services.steps_scoring import cards_evidence

    finals = [dict(deliverable_key=slot, revision_id=f"rev-{slot}") for slot in ACME_FLOW["deliverable_roles"]]
    records = SimpleNamespace(artifacts=[], artifact_revisions=[], events=[
        dict(event_type="session_submitted", payload=dict(workspace_deliverables=finals))])
    instrument = dict(task_prompt="Build the onboarding program.",
                      **_snapshot(ACME_FLOW, list(ACME_FLOW["deliverable_roles"])))
    evidence = cards_evidence(instrument, records, dict(sources=[]))
    assert evidence["feedback_labels"] == ACME_LABELS
    assert [row["role"] for row in evidence["final_files"]] == ["primary", "welcome_email", "leader_note"]



def test_each_task_labels_its_own_deliverables():
    """L547: task 1's main deliverable may be a plan and task 2's a pitch deck. No served text compares the
    two tasks under one label: the chat is Task 1 only, and cards and tips read the session's own task."""
    from app.services.feedback_labels import check_task_feedback_labels, feedback_labels_from_snapshot

    flow = dict(deliverable_roles=dict(plan="primary", deck="primary", note="note"),
                deliverable_labels=dict(plan="plan", deck="pitch deck", note="note"), primary_source_label="request")
    tasks = {"attempt_1": _snapshot(flow, ["plan", "note"])["pack"]["materials"],
             "attempt_2": _snapshot(flow, ["deck"])["pack"]["materials"]}
    check_task_feedback_labels(flow, tasks)
    assert feedback_labels_from_snapshot(dict(flow_config=flow, pack=dict(materials=tasks["attempt_2"]))) == dict(
        primary_label="pitch deck", primary_source_label="request")
    flow["deliverable_labels"]["note"] = "plan"
    with pytest.raises(ValueError, match="^feedback_label_repeated:attempt_1:plan$"):
        check_task_feedback_labels(flow, tasks)


def test_two_deliverables_of_one_task_may_not_share_a_label():
    from app.services.feedback_labels import check_task_feedback_labels

    flow = {**ACME_FLOW, "deliverable_labels": {**ACME_FLOW["deliverable_labels"], "welcome_email": "email",
                                                "leader_note": "email"}}
    tasks = {"attempt_1": _snapshot(flow, ["onboarding_plan", "welcome_email", "leader_note"])["pack"]["materials"]}
    with pytest.raises(ValueError, match="^feedback_label_repeated:attempt_1:email$"):
        check_task_feedback_labels(flow, tasks)


@pytest.mark.parametrize("key", ["Deck_label", "deck", "welcome-email_label", "_label"])
def test_label_keys_are_role_ids_with_the_label_suffix(key):
    from aiw_scoring.cards_b_prompts import CardsError, label_lists
    from app.services.feedback_labels import validated_feedback_labels

    labels = dict(primary_label="plan", **{key: "deck"}, primary_source_label="request")
    with pytest.raises(ValueError, match=f"^feedback_label_key_invalid:{key}$"):
        validated_feedback_labels(labels)
    with pytest.raises(CardsError, match=f"^cards_feedback_labels_invalid:{key}$"):
        label_lists(labels)
