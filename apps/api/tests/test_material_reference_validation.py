from __future__ import annotations

import re
from uuid import uuid4

import pytest

from app.schemas.cases import (
    CasePart,
    CaseSpec,
    Rubric,
    RubricDimension,
    TaskVariant,
)
from app.schemas.source_packs import (
    SourcePack,
    SourcePackMaterial,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.services.data_pack_validation import (
    DataPackValidationError,
    validate_data_pack,
)
from app.services.demo_fixtures import generate_from_fixture
from app.repositories.runtime import case_repository, source_pack_repository
from app.services.case_blueprints import compile_case_blueprint
from app.services.source_packs import persist_single_attempt_instrument_pack


@pytest.mark.parametrize('pack_problem', [None, 'unknown_slot', 'hidden_slot', 'missing_pack'])
def test_deliverable_roles_match_candidate_visible_slots(client, pack_problem):
    from app.schemas.task_families import TaskFamilyFlowConfig
    from app.services.instrument_snapshot import build_instrument_snapshot, InstrumentSnapshotError

    family = _family(prompt='Review queue.csv.', artifact_refs=[], include_source_pack=pack_problem != 'missing_pack')
    roles = {'decision_memo': 'primary', 'segment_plan': 'email'}
    if pack_problem == 'unknown_slot':
        roles = {'decision_memo': 'primary', 'missing_email': 'email'}
    if pack_problem == 'hidden_slot':
        pack = source_pack_repository.get_pack(family.flow_config.attempts[0].source_pack_id)
        pack.materials[-1].metadata['candidate_visible'] = False
        source_pack_repository.save_pack(pack)
    family.flow_config = TaskFamilyFlowConfig.model_validate({**family.flow_config.model_dump(), 'deliverable_roles': roles})
    # A hidden email slot leaves the task with its main deliverable only, which is valid (L547).
    if pack_problem in ('unknown_slot', 'missing_pack'):
        with pytest.raises(DataPackValidationError, match='flow_config_deliverable_roles_mismatch:attempt_1'):
            validate_data_pack(family, tenant_id='tenant_a')
        with pytest.raises(InstrumentSnapshotError, match='flow_config_deliverable_roles_mismatch:attempt_1'):
            build_instrument_snapshot(family, tenant_id='tenant_a')
    else:
        assert len(validate_data_pack(family, tenant_id='tenant_a')) == 1
        snapshot = build_instrument_snapshot(family, tenant_id='tenant_a')
        assert snapshot['flow_config']['deliverable_roles'] == roles
        family.flow_config.deliverable_roles['decision_memo'] = 'email'
        assert snapshot['flow_config']['deliverable_roles'] == roles


@pytest.mark.parametrize('problem', [None, 'unmapped_slot', 'two_email_slots', 'no_email_slot', 'label_differs_by_task'])
def test_one_role_may_cover_a_different_slot_per_attempt(client, problem):
    from helpers import create_two_attempt_candidate_workspace_family
    from app.schemas.task_families import TaskFamilyFlowConfig

    family = create_two_attempt_candidate_workspace_family()
    pack = source_pack_repository.get_pack(family.flow_config.attempts[1].source_pack_id)
    note = next(material for material in pack.materials if material.metadata.get('deliverable') == 'stakeholder_note')
    if problem == 'two_email_slots':
        pack.materials.append(note.model_copy(deep=True, update={'id': 'second_note'}))
    note.metadata['deliverable'] = 'unmapped_note' if problem == 'unmapped_slot' else 'sponsor_note'
    note.metadata['candidate_visible'] = problem != 'no_email_slot'
    source_pack_repository.save_pack(pack)
    flow = family.flow_config.model_dump(mode='json')
    flow['attempts'] = [{**attempt, 'company': 'Example'} for attempt in flow['attempts']]
    family.flow_config = TaskFamilyFlowConfig.model_validate({
        **flow, 'assistant_persona': 'generic_v3',
        'deliverable_roles': {'action_plan': 'primary', 'stakeholder_note': 'email', 'sponsor_note': 'email'},
        'deliverable_labels': {'action_plan': 'plan', 'stakeholder_note': 'email',
                               'sponsor_note': 'note' if problem == 'label_differs_by_task' else 'email'},
        'primary_source_label': 'request email'})
    # A task with only its main deliverable is valid, and tasks may label one role differently (L547).
    if problem in (None, 'no_email_slot', 'label_differs_by_task'):
        assert len(validate_data_pack(family, tenant_id='tenant_a')) == 2
    else:
        expected = {'unmapped_slot': 'flow_config_deliverable_roles_mismatch:attempt_2:unmapped:unmapped_note',
                    'two_email_slots': 'flow_config_deliverable_roles_mismatch:attempt_2:role_repeated:email'}[problem]
        with pytest.raises(DataPackValidationError, match=f'^{expected}$'):
            validate_data_pack(family, tenant_id='tenant_a')


def _family(
    *,
    prompt: str,
    artifact_refs: list[str],
    include_source_pack: bool = True,
) -> TaskFamily:
    source_pack = SourcePack(
        tenant_id="tenant_a",
        title="Attempt 1 pack",
        materials=[
            SourcePackMaterial(
                id="queue",
                title="attempt_1/inputs/queue.csv",
                content="priority,status\nhigh,open\n",
                metadata={
                    "candidate_visible": True,
                    "path": "attempt_1/inputs/queue.csv",
                    "artifact_type": "csv",
                    "deliverable": None,
                },
            ),
            SourcePackMaterial(
                id="decision_memo_template",
                title="attempt_1/templates/decision_memo_template.md",
                content="# Decision memo\n",
                metadata={
                    "candidate_visible": True,
                    "path": "attempt_1/templates/decision_memo_template.md",
                    "artifact_type": "md",
                    "deliverable": "decision_memo",
                    "deliverable_label": "Decision memo",
                    "ai_draft": True,
                },
            ),
            SourcePackMaterial(
                id="segment_plan_template",
                title="attempt_1/templates/segment_plan_template.csv",
                content="segment,action\n",
                metadata={
                    "candidate_visible": True,
                    "path": "attempt_1/templates/segment_plan_template.csv",
                    "artifact_type": "csv",
                    "deliverable": "segment_plan",
                    "deliverable_label": "Segment plan",
                    "ai_draft": True,
                },
            ),
        ],
        permissions={
            "allowed_for_generation": True,
            "source_pack_variant": "baseline",
        },
        status="approved",
        approved_by="curator_1",
    )
    if include_source_pack:
        source_pack_repository.save_pack(source_pack)
    case = CaseSpec(
        tenant_id="tenant_a",
        source_pack_id=source_pack.id if include_source_pack else None,
        title="Queue review",
        scenario="Review the supplied queue.",
        artifacts=[{"type": "csv", "name": "queue.csv"}],
        metrics=[],
        allowed_tools=["dashboard_workspace", "copilot"],
        parts=[
            CasePart(
                title="Decision memo",
                deliverable_type="decision_memo",
            )
        ],
        status="published",
    )
    case_repository.save_case(case)
    rubric = Rubric(
        dimensions=[
            RubricDimension(
                key="deliver",
                anchor="Produces a grounded decision memo.",
                weight=1.0,
                score_bands={"1": "weak", "5": "strong"},
            )
        ],
        version="1.0",
    )
    case_repository.save_rubric(rubric, owner_tenant_id=case.tenant_id)
    variant = TaskVariant(
        prompt=prompt,
        artifact_refs=artifact_refs,
        deliverables=compile_case_blueprint(case).deliverable_types,
    )
    family = TaskFamily(
        case_id=case.id,
        variants=[variant],
        rubric_id=rubric.id,
        status="approved",
        flow_config={
            "attempt_mode": "single_attempt",
            "allow_single_attempt": True,
            "attempts": [
                {
                    "key": "attempt_1",
                    "task_variant_id": str(variant.id),
                    "pack_variant": "baseline",
                    "source_pack_id": (
                        str(source_pack.id) if include_source_pack else None
                    ),
                    "rubric_behavior": "baseline",
                    "rubric_id": str(rubric.id),
                }
            ],
        },
        data_pack_contract_version="1.0",
    )
    case_repository.save_task_family(family)
    return family


@pytest.mark.parametrize(
    ("prompt", "artifact_refs"),
    [
        (
            "Read missing.csv, then submit decision_memo.md.",
            ["queue.csv"],
        ),
        (
            "Read queue.csv, then submit decision_memo.md.",
            ["missing.csv"],
        ),
    ],
)
def test_data_pack_rejects_unknown_variant_material_filename(
    client,
    prompt: str,
    artifact_refs: list[str],
) -> None:
    family = _family(prompt=prompt, artifact_refs=artifact_refs)
    variant_id = family.variants[0].id
    expected_error = (
        f"variant_prompt_material_not_found:attempt_1:{variant_id}:missing.csv"
    )
    if "missing.csv" in prompt:
        start = prompt.index("missing.csv")
        expected_error += f":{start}-{start + len('missing.csv')}"

    with pytest.raises(
        DataPackValidationError,
        match=re.escape(expected_error),
    ):
        validate_data_pack(family, tenant_id="tenant_a")


def test_data_pack_accepts_material_basenames_and_deliverable_filename_forms(
    client,
) -> None:
    family = _family(
        prompt="Read queue.csv, then submit decision_memo.md.",
        artifact_refs=["queue.csv"],
    )

    resolved = validate_data_pack(family, tenant_id="tenant_a")

    assert len(resolved) == 1
    assert resolved[0].variant.prompt.endswith("decision_memo.md.")


@pytest.mark.parametrize(
    "staff_only_reference",
    [
        "hidden_ground_truth.md",
        "reviewer_notes.md",
    ],
)
def test_data_pack_rejects_staff_only_material_filename_forms(
    client,
    staff_only_reference: str,
) -> None:
    prompt = f"Read {staff_only_reference}, then submit decision_memo.md."
    family = _family(prompt=prompt, artifact_refs=["queue.csv"])
    attempt = family.flow_config.attempts[0]
    assert attempt.source_pack_id is not None
    source_pack = source_pack_repository.get_pack(attempt.source_pack_id)
    assert source_pack is not None
    hidden_material = SourcePackMaterial(
        id="hidden_ground_truth",
        title="attempt_1/staff/hidden_ground_truth.md",
        content="Reviewer-only expected findings.",
        metadata={
            "candidate_visible": False,
            "visibility": "staff_only",
            "deliverable": "reviewer_notes",
        },
    )
    source_pack_repository.save_pack(
        source_pack.model_copy(
            update={"materials": [*source_pack.materials, hidden_material]}
        )
    )
    variant = family.variants[0]
    start = prompt.index(staff_only_reference)
    end = start + len(staff_only_reference)

    with pytest.raises(
        DataPackValidationError,
        match=re.escape(
            "variant_prompt_material_not_found:"
            f"attempt_1:{variant.id}:{staff_only_reference}:{start}-{end}"
        ),
    ):
        validate_data_pack(family, tenant_id="tenant_a")


def test_data_pack_rejects_bare_deliverable_id(
    client,
) -> None:
    family = _family(
        prompt="Read queue.csv, then submit decision_memo.",
        artifact_refs=["queue.csv"],
    )
    variant = family.variants[0]
    start = variant.prompt.index("decision_memo")
    end = start + len("decision_memo")

    with pytest.raises(
        DataPackValidationError,
        match=re.escape(
            "variant_prompt_bare_deliverable_id:"
            f"attempt_1:{variant.id}:decision_memo:{start}-{end}"
        ),
    ):
        validate_data_pack(family, tenant_id="tenant_a")


def test_data_pack_rejects_bare_material_metadata_deliverable_id(
    client,
) -> None:
    family = _family(
        prompt="Read queue.csv, then submit the segment_plan.",
        artifact_refs=["queue.csv"],
    )
    variant = family.variants[0]
    start = variant.prompt.index("segment_plan")
    end = start + len("segment_plan")

    with pytest.raises(
        DataPackValidationError,
        match=re.escape(
            "variant_prompt_bare_deliverable_id:"
            f"attempt_1:{variant.id}:segment_plan:{start}-{end}"
        ),
    ):
        validate_data_pack(family, tenant_id="tenant_a")


def test_data_pack_ignores_plain_word_deliverable_ids_in_prose(
    client,
) -> None:
    family = _family(
        prompt="Read queue.csv, then submit a recommendation.",
        artifact_refs=["queue.csv"],
    )
    variant = family.variants[0].model_copy(
        update={"deliverables": ["summary", "recommendation"]}
    )
    family = family.model_copy(update={"variants": [variant]})

    resolved = validate_data_pack(family, tenant_id="tenant_a")

    assert resolved[0].variant.id == variant.id


@pytest.mark.parametrize(
    "unknown_filename",
    [
        "MISSING.CSV",
        "missing.png",
        "missing.YAML",
    ],
)
def test_data_pack_catches_unknown_case_insensitive_and_extended_filename_references(
    client,
    unknown_filename: str,
) -> None:
    prompt = f"Read {unknown_filename}, then submit decision_memo.md."
    family = _family(
        prompt=prompt,
        artifact_refs=["queue.csv"],
    )
    variant_id = family.variants[0].id
    start = prompt.index(unknown_filename)
    end = start + len(unknown_filename)

    with pytest.raises(
        DataPackValidationError,
        match=re.escape(
            "variant_prompt_material_not_found:"
            f"attempt_1:{variant_id}:{unknown_filename}:{start}-{end}"
        ),
    ):
        validate_data_pack(family, tenant_id="tenant_a")


def test_data_pack_resolves_legitimate_material_references_case_insensitively(
    client,
) -> None:
    family = _family(
        prompt="Read QuEuE.CsV, then submit decision_memo.MD.",
        artifact_refs=["qUeUe.CsV"],
    )

    resolved = validate_data_pack(family, tenant_id="tenant_a")

    assert resolved[0].variant.prompt.startswith("Read QuEuE.CsV")


def test_data_pack_checks_every_variant_row_for_each_attempt(
    client,
) -> None:
    family = _family(
        prompt="Read queue.csv, then submit decision_memo.md.",
        artifact_refs=["queue.csv"],
    )
    invalid_variant = TaskVariant(
        prompt="Read missing.xml, then submit decision_memo.md.",
        artifact_refs=["queue.csv"],
        deliverables=family.variants[0].deliverables,
    )
    family = family.model_copy(
        update={"variants": [*family.variants, invalid_variant]}
    )

    with pytest.raises(
        DataPackValidationError,
        match=re.escape(
            "variant_prompt_material_not_found:"
            f"attempt_1:{invalid_variant.id}:missing.xml:5-16"
        ),
    ):
        validate_data_pack(family, tenant_id="tenant_a")


def test_data_pack_checks_unpinned_variant_rows_against_later_attempts(
    client,
) -> None:
    family = _family(
        prompt="Read queue.csv, then submit decision_memo.md.",
        artifact_refs=["queue.csv"],
    )
    first_attempt = family.flow_config.attempts[0]
    assert first_attempt.source_pack_id is not None
    first_pack = source_pack_repository.get_pack(first_attempt.source_pack_id)
    assert first_pack is not None
    attempt_one_only = SourcePackMaterial(
        id="attempt_one_only",
        title="attempt_1/inputs/attempt_one_only.xml",
        content="<queue>baseline</queue>",
        metadata={
            "candidate_visible": True,
            "path": "attempt_1/inputs/attempt_one_only.xml",
            "artifact_type": "xml",
            "deliverable": None,
        },
    )
    source_pack_repository.save_pack(
        first_pack.model_copy(
            update={"materials": [*first_pack.materials, attempt_one_only]}
        )
    )
    second_pack_materials = [
        material.model_copy(
            update={
                "content": (
                    "priority,status\nhigh,closed\n"
                    if material.id == "queue"
                    else material.content
                )
            }
        )
        for material in first_pack.materials
    ]
    second_pack = first_pack.model_copy(
        update={
            "id": uuid4(),
            "title": "Attempt 2 pack",
            "materials": second_pack_materials,
            "permissions": {
                **first_pack.permissions,
                "source_pack_variant": "near_transfer",
            },
        }
    )
    source_pack_repository.save_pack(second_pack)

    second_variant = family.variants[0].model_copy(update={"id": uuid4()})
    unpinned_variant = TaskVariant(
        prompt="Read attempt_one_only.xml, then submit decision_memo.md.",
        artifact_refs=["queue.csv"],
        deliverables=family.variants[0].deliverables,
    )
    second_attempt = first_attempt.model_copy(
        update={
            "key": "attempt_2",
            "task_variant_id": second_variant.id,
            "pack_variant": "near_transfer",
            "source_pack_id": second_pack.id,
            "rubric_behavior": "swapped",
        }
    )
    family = family.model_copy(
        update={
            "variants": [
                family.variants[0],
                second_variant,
                unpinned_variant,
            ],
            "flow_config": family.flow_config.model_copy(
                update={
                    "attempt_mode": "two_attempt",
                    "attempts": [first_attempt, second_attempt],
                }
            ),
        }
    )

    with pytest.raises(
        DataPackValidationError,
        match=re.escape(
            "variant_prompt_material_not_found:"
            f"attempt_2:{unpinned_variant.id}:attempt_one_only.xml:5-25"
        ),
    ):
        validate_data_pack(family, tenant_id="tenant_a")


def test_data_pack_accepts_case_dataset_without_a_source_pack(
    client,
) -> None:
    family = _family(
        prompt="Review queue.csv and submit a written response.",
        artifact_refs=["queue.csv"],
        include_source_pack=False,
    )

    resolved = validate_data_pack(family, tenant_id="tenant_a")

    assert len(resolved) == 1
    assert resolved[0].source_pack is None


def test_template_generated_instrument_allows_real_dataset_and_rejects_nonexistent_dataset(
    client,
) -> None:
    case = CaseSpec(
        tenant_id="tenant_a",
        title="SQL data quality triage",
        scenario="Resolve conflicting row counts before escalation.",
        simulator_template_id="tpl_assessment_quality",
        status="published",
    )
    generated = generate_from_fixture(
        case,
        template_id="tpl_assessment_quality",
        variant_count=5,
    )
    assert all(
        variant.artifact_refs == ["orders.csv"]
        for variant in generated.task_family.variants
    )
    dataset_variant = generated.task_family.variants[-1]
    family = generated.task_family
    family, _ = persist_single_attempt_instrument_pack(
        task_family=family,
        tenant_id="tenant_a",
        title=case.title,
        approved_by="system:test_fixture",
    )
    case_repository.save_case(case)
    case_repository.save_rubric(generated.rubric, owner_tenant_id=case.tenant_id)
    case_repository.save_task_family(family)

    resolved = validate_data_pack(family, tenant_id="tenant_a")

    assert len(resolved) == 1
    invalid_variant = dataset_variant.model_copy(
        update={"artifact_refs": ["nonexistent.csv"]}
    )
    invalid_family = family.model_copy(
        update={
            "variants": [
                *family.variants[:-1],
                invalid_variant,
            ]
        }
    )
    with pytest.raises(
        DataPackValidationError,
        match=re.escape(
            "variant_prompt_material_not_found:"
            f"attempt_1:{invalid_variant.id}:nonexistent.csv"
        ),
    ):
        validate_data_pack(invalid_family, tenant_id="tenant_a")
