from __future__ import annotations

from uuid import uuid4

import pytest

from helpers import valid_publish_payload
from app.schemas.cases import (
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
from app.repositories.runtime import case_repository, source_pack_repository
from app.repositories.runtime import session_repository
from app.repositories.store import store
from bound_family import bound_flow_config, publish_bound
from family_unit import attach_unit


def _pack(tenant_id: str, *, variant: str, content: str) -> SourcePack:
    pack = SourcePack(
        tenant_id=tenant_id,
        title=f"{variant} source pack",
        materials=[
            SourcePackMaterial(
                id=f"{variant}_brief",
                title=f"{variant}.md",
                content=content,
                metadata={
                    "candidate_visible": True,
                    "path": f"{variant}.md",
                    "artifact_type": "md",
                },
            )
        ],
        permissions={
            "allowed_for_generation": True,
            "source_pack_variant": variant,
        },
        retention_ttl_days=90,
        status="approved",
        approved_by="curator_1",
    )
    source_pack_repository.save_pack(pack)
    return pack


def _rubric(anchor: str, tenant_id: str = "tenant_a") -> Rubric:
    rubric = Rubric(
        dimensions=[
            RubricDimension(
                key="deliver",
                anchor=anchor,
                weight=1.0,
                score_bands={"1": "weak", "3": "adequate", "5": "strong"},
            )
        ],
        version="1.0",
    )
    case_repository.save_rubric(rubric, owner_tenant_id=tenant_id)
    return rubric


def _two_attempt_family(
    tenant_id: str = "tenant_a",
    *,
    assessment_template_id: str | None = None,
) -> tuple[TaskFamily, SourcePack, SourcePack]:
    attempt_1_pack = _pack(tenant_id, variant="baseline", content="Frozen baseline material")
    attempt_2_pack = _pack(tenant_id, variant="near_transfer", content="Frozen near-transfer material")
    case = CaseSpec(
        tenant_id=tenant_id,
        source_pack_id=attempt_1_pack.id,
        title="Frozen task",
        scenario="Complete the task from the supplied materials.",
        artifacts=[],
        metrics=[],
        allowed_tools=["copilot"],
        status="published",
        version="1.0",
    )
    case_repository.save_case(case)
    attempt_1 = TaskVariant(
        prompt="Attempt 1 prompt",
        difficulty_level="attempt_1",
        deliverables=["memo"],
    )
    attempt_2 = TaskVariant(
        prompt="Attempt 2 prompt",
        difficulty_level="attempt_2",
        deliverables=["memo"],
    )
    baseline_rubric = _rubric("Baseline rubric anchor", tenant_id)
    swapped_rubric = _rubric("Swapped rubric anchor", tenant_id)
    family = TaskFamily(
        case_id=case.id,
        variants=[attempt_1, attempt_2],
        rubric_id=baseline_rubric.id,
        status="approved",
        version=1,
        generation_diagnostics={
            "diversity_passed": True,
            "rubric_leakage_detected": False,
            "grounding_coverage_score": 1.0,
            **(
                {"template_id": assessment_template_id}
                if assessment_template_id is not None
                else {}
            ),
        },
        # A retired protocol cannot launch (L541), so the family is on steps_v1.
        flow_config=bound_flow_config({
            "attempt_mode": "two_attempt",
            "allow_single_attempt": True,
            "attempts": [
                {
                    "key": "attempt_1",
                    "task_variant_id": str(attempt_1.id),
                    "pack_variant": "baseline",
                    "source_pack_id": str(attempt_1_pack.id),
                    "rubric_behavior": "baseline",
                    "rubric_id": str(baseline_rubric.id),
                },
                {
                    "key": "attempt_2",
                    "task_variant_id": str(attempt_2.id),
                    "pack_variant": "near_transfer",
                    "source_pack_id": str(attempt_2_pack.id),
                    "rubric_behavior": "swapped",
                    "rubric_id": str(swapped_rubric.id),
                },
            ],
        }),
        data_pack_contract_version="1.0",
    )
    case_repository.save_task_family(family)
    return family, attempt_1_pack, attempt_2_pack


def test_two_attempt_snapshots_pin_attempt_pack_and_rubric_behavior(client) -> None:
    from app.services.instrument_snapshot import build_instrument_snapshot

    family, _, _ = _two_attempt_family()

    attempt_1 = build_instrument_snapshot(
        family,
        tenant_id="tenant_a",
        attempt_key="attempt_1",
    )
    attempt_2 = build_instrument_snapshot(
        family,
        tenant_id="tenant_a",
        attempt_key="attempt_2",
    )

    assert attempt_1["attempt"] == {
        "key": "attempt_1",
        "index": 1,
        "pack_variant": "baseline",
        "rubric_behavior": "baseline",
    }
    assert attempt_1["variant"]["id"] == str(family.variants[0].id)
    assert attempt_1["variant"]["prompt"] == "Attempt 1 prompt"
    assert attempt_1["rubric"]["dimensions"][0]["anchor"] == "Baseline rubric anchor"

    assert attempt_2["attempt"] == {
        "key": "attempt_2",
        "index": 2,
        "pack_variant": "near_transfer",
        "rubric_behavior": "swapped",
    }
    assert attempt_2["variant"]["id"] == str(family.variants[1].id)
    assert attempt_2["variant"]["prompt"] == "Attempt 2 prompt"
    assert attempt_2["rubric"]["dimensions"][0]["anchor"] == "Swapped rubric anchor"
    assert attempt_1["pack"]["materials"] != attempt_2["pack"]["materials"]
    assert "content_hash" not in attempt_1["pack"]
    assert "content_hash" not in attempt_2["pack"]
    assert "snapshot_hash" not in attempt_1
    assert "snapshot_hash" not in attempt_2
    assert "scoring_config" not in attempt_1
    assert "scoring_config" not in attempt_2


def test_reviewer_key_resolution_uses_only_the_frozen_attempt_pack(client) -> None:
    from app.services.instrument_snapshot import (
        build_instrument_snapshot,
        reviewer_key_text_from_snapshot,
    )

    family, attempt_1_pack, attempt_2_pack = _two_attempt_family()
    keyless_snapshot = build_instrument_snapshot(
        family,
        tenant_id="tenant_a",
        attempt_key="attempt_1",
    )
    assert reviewer_key_text_from_snapshot(keyless_snapshot) is None

    source_pack_repository.save_pack(
        attempt_1_pack.model_copy(
            update={
                "materials": [
                    *attempt_1_pack.materials,
                    SourcePackMaterial(
                        id="attempt_1_facilitator_key",
                        title="reviewer/facilitator_key.md",
                        content="Attempt 1 answer key.",
                        metadata={
                            "candidate_visible": False,
                            "path": "reviewer/facilitator_key.md",
                            "artifact_type": "md",
                        },
                    ),
                ]
            }
        )
    )
    source_pack_repository.save_pack(
        attempt_2_pack.model_copy(
            update={
                "materials": [
                    *attempt_2_pack.materials,
                    SourcePackMaterial(
                        id="attempt_2_facilitator_key",
                        title="reviewer/facilitator_key.md",
                        content="Attempt 2 answer key.",
                        metadata={
                            "candidate_visible": False,
                            "path": "reviewer/facilitator_key.md",
                            "artifact_type": "md",
                        },
                    ),
                ]
            }
        )
    )

    attempt_1 = build_instrument_snapshot(
        family,
        tenant_id="tenant_a",
        attempt_key="attempt_1",
    )
    attempt_2 = build_instrument_snapshot(
        family,
        tenant_id="tenant_a",
        attempt_key="attempt_2",
    )

    assert reviewer_key_text_from_snapshot(attempt_1) == "Attempt 1 answer key."
    assert reviewer_key_text_from_snapshot(attempt_2) == "Attempt 2 answer key."


def test_snapshot_copies_pack_content_without_redundant_per_material_hash(client) -> None:
    from app.services.instrument_snapshot import build_instrument_snapshot

    family, attempt_1_pack, _ = _two_attempt_family()
    snapshot = build_instrument_snapshot(
        family,
        tenant_id="tenant_a",
        attempt_key="attempt_1",
    )

    material = snapshot["pack"]["materials"][0]
    assert material["reference"] == {
        "source_pack_id": str(attempt_1_pack.id),
        "material_id": "baseline_brief",
    }
    assert material["content"] == "Frozen baseline material"
    assert "content_hash" not in material

    changed = attempt_1_pack.model_copy(
        update={
            "materials": [
                attempt_1_pack.materials[0].model_copy(
                    update={"content": "Edited after session creation"}
                )
            ]
        }
    )
    source_pack_repository.save_pack(changed)

    assert snapshot["pack"]["materials"][0]["content"] == "Frozen baseline material"


@pytest.mark.parametrize(
    ("policy", "field"),
    [
        ({"oral_defense_required": "yes"}, "oral_defense_required"),
        ({"oral_required_clip_types": "presentation"}, "oral_required_clip_types"),
        ({"oral_required_clip_types": ["unknown_clip"]}, "oral_required_clip_types"),
        ({"oral_weight": "fifteen percent"}, "oral_weight"),
        ({"oral_weight": 1.1}, "oral_weight"),
    ],
)
def test_snapshot_rejects_malformed_oral_scoring_policy(
    client,
    policy: dict,
    field: str,
) -> None:
    from app.services.instrument_snapshot import (
        InstrumentSnapshotError,
        build_instrument_snapshot,
    )

    family, _, _ = _two_attempt_family()

    with pytest.raises(
        InstrumentSnapshotError,
        match=f"session_scoring_policy_invalid:{field}",
    ):
        build_instrument_snapshot(
            family,
            tenant_id="tenant_a",
            attempt_key="attempt_1",
            session_policy=policy,
        )


def test_versioned_publish_validator_rejects_missing_required_pack_variant(client) -> None:
    from app.services.data_pack_validation import DataPackValidationError, validate_data_pack

    family, _, _ = _two_attempt_family()
    broken = family.model_copy(deep=True)
    broken.flow_config.attempts[1].source_pack_id = uuid4()

    with pytest.raises(
        DataPackValidationError,
        match="flow_config_required_source_pack_not_found:attempt_2",
    ):
        validate_data_pack(broken, tenant_id="tenant_a")


def test_data_pack_validation_rejects_cross_tenant_rubric_owner(client) -> None:
    from app.services.data_pack_validation import DataPackValidationError, validate_data_pack

    family, _, _ = _two_attempt_family()
    rubric_id = family.flow_config.attempts[0].rubric_id
    assert rubric_id is not None
    rubric_payload = store.rubrics.get(rubric_id)
    assert rubric_payload is not None
    store.rubrics[rubric_id] = {
        **rubric_payload,
        "owner_tenant_id": "tenant_b",
    }

    with pytest.raises(
        DataPackValidationError,
        match="flow_config_rubric_not_found_for_tenant:attempt_1",
    ):
        validate_data_pack(family, tenant_id="tenant_a")


def test_publish_rejects_cross_tenant_rubric_owner(
    client,
    reviewer_headers,
) -> None:
    family, _, _ = _two_attempt_family()
    rubric_id = family.flow_config.attempts[0].rubric_id
    assert rubric_id is not None
    rubric_payload = store.rubrics.get(rubric_id)
    assert rubric_payload is not None
    store.rubrics[rubric_id] = {
        **rubric_payload,
        "owner_tenant_id": "tenant_b",
    }

    response = publish_bound(
        client, family.id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )

    assert response.status_code == 409
    assert (
        response.json()["detail"]
        == "flow_config_rubric_not_found_for_tenant:attempt_1"
    )


def test_snapshot_rejects_family_without_real_source_pack(client) -> None:
    from app.services.instrument_snapshot import (
        InstrumentSnapshotError,
        build_instrument_snapshot,
    )

    rubric = _rubric("No-pack rubric")
    case = CaseSpec(
        tenant_id="tenant_a",
        title="No-pack case",
        scenario="This legacy case has no source pack.",
        artifacts=[{"name": "legacy-inline.csv"}],
        metrics=[],
        allowed_tools=["copilot"],
        status="published",
    )
    case_repository.save_case(case)
    family = TaskFamily(
        case_id=case.id,
        variants=[TaskVariant(prompt="Legacy inline prompt")],
        rubric_id=rubric.id,
        status="published",
    )
    case_repository.save_task_family(family)

    with pytest.raises(
        InstrumentSnapshotError,
        match="instrument_source_pack_required:attempt_1",
    ):
        build_instrument_snapshot(
            family,
            tenant_id="tenant_a",
        )


def test_employer_session_case_comes_only_from_frozen_instrument(client) -> None:
    from app.schemas.sessions import Session
    from app.services.employer_read_models import (
        _case_for_session,
    )
    from app.services.instrument_snapshot import build_instrument_snapshot

    family, _, _ = _two_attempt_family()
    snapshot = build_instrument_snapshot(
        family,
        tenant_id="tenant_a",
        attempt_key="attempt_1",
    )
    session = Session(
        tenant_id="tenant_a",
        task_family_id=family.id,
        candidate_id="candidate_frozen_case",
        instrument_snapshot=snapshot,
    )
    current_case = case_repository.get_case(family.case_id)
    assert current_case is not None
    case_repository.save_case(
        current_case.model_copy(
            update={"title": "Mutable authoring title after launch"}
        )
    )

    frozen_case = _case_for_session(session)
    assert frozen_case is not None
    assert frozen_case.title == "Frozen task"


def test_session_read_uses_the_frozen_snapshot_after_authoring_rows_change(
    client,
    admin_headers,
    candidate_headers,
) -> None:
    family, attempt_1_pack, _ = _two_attempt_family()
    case_repository.save_task_family(family.model_copy(update={"status": "published"}))
    attach_unit(family.id, roles=False)

    created = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": str(family.id),
            "candidate_id": "candidate_1",
            "attempt_key": "attempt_1",
            "policy": {
                "workspace_runtime": "candidate_workspace",
                "raw_content_opt_in": True,
            },
        },
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    assert "instrument_snapshot" not in created.json()

    changed_family = family.model_copy(deep=True, update={"status": "published"})
    changed_family.variants[0].prompt = "Edited prompt after session creation"
    case_repository.save_task_family(changed_family)
    source_pack_repository.save_pack(
        attempt_1_pack.model_copy(
            update={
                "materials": [
                    attempt_1_pack.materials[0].model_copy(
                        update={"content": "Edited pack after session creation"}
                    )
                ]
            }
        )
    )

    fetched = client.get(
        f"/v1/sessions/{session_id}",
        headers=candidate_headers,
    )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["task_prompt"] == "Attempt 1 prompt"

    persisted = session_repository.get_session(session_id)
    assert persisted is not None
    assert (
        persisted.instrument_snapshot["pack"]["materials"][0]["content"]
        == "Frozen baseline material"
    )


def test_rubric_owner_lookup_uses_rubric_store(monkeypatch) -> None:
    import app.services.instrument_snapshot as instrument_snapshot

    rubric_id = uuid4()
    reads: list[object] = []
    monkeypatch.setattr(
        instrument_snapshot.store.rubrics,
        "get",
        lambda key: (
            reads.append(key)
            or {"owner_tenant_id": "tenant_isolated"}
        ),
    )

    assert (
        instrument_snapshot._rubric_owner_tenant_id(
            rubric_id,
            tenant_id="tenant_isolated",
        )
        == "tenant_isolated"
    )
    assert reads == [rubric_id]
