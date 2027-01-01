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
    from app.services.steps_chat_prompt import STEPS_CHAT_PROMPT

    def needs(labels):
        return next(line for line in render_feedback_labels(STEPS_CHAT_PROMPT, labels).split("\n")
                    if line.startswith("final_review, right")).rsplit("This move needs ", 1)[1]

    assert needs(ACME_LABELS) == 'all final documents read again before you submit."'
    assert needs(RD_LABELS) == 'both final documents read again before you submit."'


# Recovery Day renders and request text for the served cards, chat and tip checks.
# card_system carries rule A (owner picks, 11 Nov): one rules line and two examples lines.
# card_system and chat_system carry the disclosure wording (owner pick A, 30 Dec).
RD_RENDER_SHA256 = {
    "card_system": "47256ef7d36ff24fb831b6a32bb670e9193916f949ed1a4013d940673c100de6",
    "chat_system": "3819fcc14211f23e66c2b79d580e27cbb305d08b5c9c8734dbe69e856b91c3da",
    "tip_check": "2c500c5bc123aa815345a4bec20867c824733ae0021c06b96c10bb285071ca4b",
    "new_content_check": "f7a7c91550312a5e12a65a66ffc00741a7bf1f4a41abe1bd8f7666e0b33b7e6d",
    "tip_repair": "7b387e5dbb08edc6305beacd97f5e385b6d2057713312fdb76d8b6394e9c8a82",
    "chat_request": "afd50b2d978525c188f5c50538eaf102322a6dbf08b0a8da2b41f32caf3c4bc6",
    "tip_check_request": "3a7f91efbf1cef51a7a1277c9900b4486fd8f2bd0e2a87da87c1e189e6a67667",
    "tip_repair_request": "931fb9aa112b0c721f7b5aa314eb60369373d6f46f1eebfe919818e641160146",
    "card_rewrite_request": "e7409ea27a2212b2d06fcab7424f3e8de7a45f57058688dfcbcbbb454e697e89",
    "chat_schema": "fef578b622c2c2abc82c3dcf96be414fdc0a51756c5492880e054a34360090a2",
    "tip_schema": "61b89476147b9f732dca842fdf3f044b6c6b35665e5a99d4f4ad2db05786d36c",
    "check_schema": "a9f5b46a143e0570f10e416b25e8cfbef3ec5f47f6e3b3bf151fae72078e8048",
}


def test_recovery_day_renders_stay_byte_identical():
    import hashlib
    import json

    from aiw_scoring.cards_b_prompts import load_card_prompts, render_labels
    from app.services.feedback_assistant import (
        TIP_CHECK_REQUEST, TIP_REPAIR_REQUEST, Tip, TipBatch, TipChecks, feedback_response_schema,
    )
    from app.services.feedback_prompts import STEPS_CHAT_VERSION, STEPS_TIP_REPAIR_PROMPT, steps_tip_check_prompt
    from app.services.feedback_chat import CHAT_REQUEST, ChatReply
    from app.services.feedback_labels import render_feedback_labels
    from app.services.feedback_prose import WRITING_STANDARD
    from app.services.steps_chat_prompt import chat_system_message
    from app.services.steps_scoring import CARD_REWRITE_REQUEST

    prompts = load_card_prompts(any_time=False)
    bundle = {"version": STEPS_CHAT_VERSION, "feedback_labels": RD_LABELS, "moves": [{"move_id": "dil_6"}]}

    def tip_check(move_id):
        rules = steps_tip_check_prompt([Tip.model_construct(move_id=move_id)], any_time=False)
        return render_feedback_labels(rules, RD_LABELS)

    renders = {
        "card_system": render_labels("\n".join((
            "## Rules", prompts.rules, WRITING_STANDARD, "## Definitions", prompts.definitions,
            "## Examples", prompts.examples, "## Output", prompts.output)), RD_LABELS),
        "chat_system": chat_system_message(bundle),
        "tip_check": tip_check("dil_6"),
        "new_content_check": tip_check("des_3"),
        "tip_repair": render_feedback_labels(STEPS_TIP_REPAIR_PROMPT, RD_LABELS),
        "chat_request": CHAT_REQUEST,
        "tip_check_request": TIP_CHECK_REQUEST,
        "tip_repair_request": TIP_REPAIR_REQUEST,
        "card_rewrite_request": CARD_REWRITE_REQUEST,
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



@pytest.mark.parametrize("sender", ["[You]", "  [You]  &lt;team@example.test&gt;"])
def test_feedback_marks_only_the_system_sender_on_each_email_revision(sender):
    from types import SimpleNamespace

    from app.services import steps_chat
    from app.services.steps_scoring import cards_evidence
    from steps_chat_bundle import steps_chat_bundle

    def revision(slot, number, name):
        body = '<p data-id="p1">From: [You]</p>'
        profile = "document" if name is None else "email"
        if profile == "email":
            body = (f'<header data-email><p data-field="from" data-id="from">{name}</p>'
                    '<p data-field="to" data-id="to">Team</p><p data-field="subject" data-id="subject">Plan</p>'
                    f'</header><section data-body>{body}</section>')
        content = (f'<!DOCTYPE html><html lang="en" data-doc-version="1" data-profile="{profile}">'
                   f'<head><meta charset="utf-8"><title>Plan</title></head><body><main data-doc>{body}</main></body></html>')
        return dict(artifact_id=slot, revision_id=f"{slot}-{number}", created_by_actor="candidate",
                    created_at=f"2026-12-01T00:0{number}:00Z", content=content, metadata={"content_mode": "output_html_v1"})

    revisions = [revision("onboarding_plan", 1, None), revision("welcome_email", 1, "Sam"),
                 revision("leader_note", 1, sender), revision("welcome_email", 2, sender),
                 revision("leader_note", 2, "Alex")]
    finals = [dict(deliverable_key=row["artifact_id"], revision_id=row["revision_id"])
              for row in (revisions[0], revisions[3], revisions[4])]
    records = SimpleNamespace(artifacts=[], artifact_revisions=revisions, events=[
        dict(event_type="session_submitted", payload=dict(workspace_deliverables=finals))])
    instrument = dict(task_prompt="Build the onboarding program.",
                      **_snapshot(ACME_FLOW, list(ACME_FLOW["deliverable_roles"])))
    files = cards_evidence(instrument, records, dict(sources=[]))["final_files"]
    submitted = steps_chat._final_files(files, revisions)
    history = steps_chat._revisions(records, [], [], submitted)
    bundle = dict(steps_chat_bundle(), final_files=submitted, revisions=history)
    expected = [None, ["from"], None]
    assert [row.get("system_set_fields") for row in files] == expected
    for reader in ("chat", "tips"):
        data = steps_chat.feedback_reader_input(bundle, reader=reader)
        assert [row.get("system_set_fields") for row in data["final_files"]] == expected
        assert data["final_files"][1]["text"].startswith("From: ")
        assert {row["revision_id"] for row in data["revisions"] if row.get("system_set_fields") == ["from"]} == {
            "leader_note-1", "welcome_email-2"}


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


@pytest.mark.parametrize("key", ["Deck_label", "deck", "welcome-email_label", "_label"])
def test_label_keys_are_role_ids_with_the_label_suffix(key):
    from aiw_scoring.cards_b_prompts import CardsError, label_lists
    from app.services.feedback_labels import validated_feedback_labels

    labels = dict(primary_label="plan", **{key: "deck"}, primary_source_label="request")
    with pytest.raises(ValueError, match=f"^feedback_label_key_invalid:{key}$"):
        validated_feedback_labels(labels)
    with pytest.raises(CardsError, match=f"^cards_feedback_labels_invalid:{key}$"):
        label_lists(labels)
