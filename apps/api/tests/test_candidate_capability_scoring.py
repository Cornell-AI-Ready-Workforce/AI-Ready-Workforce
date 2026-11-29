from __future__ import annotations

import json
from uuid import UUID, uuid4

import pytest

from helpers import (
    create_candidate_workspace_family,
)

from app.projections import load_stream_slice, scoring_input
from app.schemas.sessions import (
    Session,
)
from app.schemas.source_packs import (
    SourcePackMaterial,
)
from app.services.instrument_snapshot import build_instrument_snapshot
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.services.score_job_inputs import _candidate_response_sections


def test_candidate_workspace_scoring_preserves_deliverable_boundaries() -> None:
    first = "## Deliverable: Plan\n\nFirst deliverable"
    second = "## Deliverable: Email\n\nSecond deliverable"
    session = Session(
        tenant_id="tenant_a",
        task_family_id=uuid4(),
        candidate_id="candidate_1",
        status="submitted",
        policy={"workspace_runtime": "candidate_workspace"},
        final_response=f"{first}\n\n{second}",
        instrument_snapshot={},
    )

    assert _candidate_response_sections(
        session,
        deliverable_text="",
        oral_bundle=None,
    ) == [first, second]


def _family_with_mixed_candidate_access():
    family = create_candidate_workspace_family()
    case = case_repository.get_case(family.case_id)
    assert case is not None and case.source_pack_id is not None
    case = case.model_copy(
        update={
            "artifacts": [
                {
                    "type": "csv",
                    "name": "legacy_visible.csv",
                    "title": "Legacy visible data",
                    "content": "Summary profile only; source rows are unavailable.",
                }
            ]
        }
    )
    case_repository.save_case(case)
    pack = source_pack_repository.get_pack(case.source_pack_id)
    assert pack is not None
    pack = pack.model_copy(
        update={
            "materials": [
                *pack.materials,
                SourcePackMaterial(
                    id="explicit_full_csv",
                    title="Explicit full CSV",
                    content="field,value",
                    metadata={
                        "candidate_visible": True,
                        "path": "sources/explicit.csv",
                        "artifact_type": "csv",
                        "content_mode": "full",
                    },
                ),
                SourcePackMaterial(
                    id="legacy_summary_csv",
                    title="Legacy summary CSV",
                    content="A prose-only profile with no source rows.",
                    metadata={
                        "candidate_visible": True,
                        "path": "sources/legacy.csv",
                        "artifact_type": "csv",
                    },
                ),
                SourcePackMaterial(
                    id="unmarked_reviewer_notes",
                    title="Reviewer calibration notes",
                    content="Hidden reviewer-only scoring guidance.",
                    metadata={
                        "path": "reviewer/calibration.md",
                        "artifact_type": "md",
                    },
                ),
            ]
        }
    )
    source_pack_repository.save_pack(pack)
    return family


def _project_scoring_input(
    family,
    *,
    workspace_runtime: str | None = "candidate_workspace",
    direct_edit_capability_version: str | None = "1.0",
) -> tuple[Session, object]:
    snapshot = build_instrument_snapshot(family, tenant_id="tenant_a")
    session = Session(
        tenant_id="tenant_a",
        task_family_id=family.id,
        candidate_id="candidate_1",
        status="submitted",
        policy=(
            {
                "workspace_runtime": workspace_runtime,
                **(
                    {
                        "direct_edit_capability_version": direct_edit_capability_version
                    }
                    if direct_edit_capability_version is not None
                    else {}
                ),
            }
            if workspace_runtime is not None
            else {}
        ),
        final_response="Candidate-owned final response.",
        instrument_snapshot=snapshot,
    )
    session_repository.save_session(session)
    stream = load_stream_slice(session.id, tenant_id="tenant_a")
    projected = scoring_input(
        stream,
        session=session,
        task_prompt=str(snapshot["task_prompt"]),
        memory_context=None,
        rubric=dict(snapshot["rubric"]),
        task_family_version=str(snapshot["task_family"]["version"]),
    )
    return session, projected


def test_scoring_projection_builds_deterministic_candidate_only_access_manifest(
    client,
) -> None:
    family = _family_with_mixed_candidate_access()

    _, first = _project_scoring_input(family)
    _, second = _project_scoring_input(family)

    assert first.candidate_capability_manifest == second.candidate_capability_manifest
    assert first.candidate_capability_manifest == {
        "version": "2.0",
        "artifacts": [
            {
                "path": "action_plan.json",
                "title": "action_plan.json",
                "artifact_type": "json",
                "content_mode": "full",
                "edit_mechanisms": ["change_set", "direct_edit"],
            },
            {
                "path": "source_evidence.md",
                "title": "source_evidence.md",
                "artifact_type": "md",
                "content_mode": "full",
                "edit_mechanisms": ["read_only"],
            },
            {
                "path": "sources/explicit.csv",
                "title": "Explicit full CSV",
                "artifact_type": "csv",
                "content_mode": "full",
                "edit_mechanisms": ["read_only"],
            },
            {
                "path": "sources/legacy.csv",
                "title": "Legacy summary CSV",
                "artifact_type": "csv",
                "content_mode": "summary",
                "edit_mechanisms": ["read_only"],
            },
            {
                "path": "stakeholder_note.md",
                "title": "stakeholder_note.md",
                "artifact_type": "md",
                "content_mode": "full",
                "edit_mechanisms": ["change_set", "direct_edit"],
            },
        ],
    }
    serialized = json.dumps(first.candidate_capability_manifest, sort_keys=True)
    assert "reviewer/key.json" not in serialized
    assert "reviewer/calibration.md" not in serialized
    assert "reviewer_key" not in serialized
    assert "hidden" not in serialized
    assert all(
        set(artifact) == {
            "path",
            "title",
            "artifact_type",
            "content_mode",
            "edit_mechanisms",
        }
        for artifact in first.candidate_capability_manifest["artifacts"]
    )


def test_imported_deck_smoke_capabilities_exclude_moves_reviewer_key(client, admin_headers):
    from deck_helpers import create_deck_smoke_session
    from app.projections.scoring_input import candidate_capability_manifest

    session_id = create_deck_smoke_session(client, admin_headers)
    snapshot = session_repository.get_session(UUID(session_id)).instrument_snapshot
    manifest = candidate_capability_manifest(snapshot, workspace_runtime='candidate_workspace', direct_edit_capability_version='1.0')
    rows = {row['path']: row for row in manifest['artifacts']}
    assert set(rows) == {'inputs/workforce_brief.md', 'templates/workforce_plan.html', 'templates/decision_email.md'}
    assert rows['templates/workforce_plan.html']['content_mode'] == 'full'
    assert rows['templates/workforce_plan.html']['edit_mechanisms'] == ['change_set', 'direct_edit']
    assert rows['templates/decision_email.md']['content_mode'] == 'full'
    assert rows['inputs/workforce_brief.md']['edit_mechanisms'] == ['read_only']
    assert 'net_growth' not in json.dumps(manifest)


def test_document_v1_content_mode_projects_as_full_access(client) -> None:
    family = create_candidate_workspace_family()
    case = case_repository.get_case(family.case_id)
    assert case is not None and case.source_pack_id is not None
    pack = source_pack_repository.get_pack(case.source_pack_id)
    assert pack is not None
    pack = pack.model_copy(
        update={
            "materials": [
                *pack.materials,
                SourcePackMaterial(
                    id="semantic_request_email",
                    title="Dana request email",
                    content='{"schema_version": "document_v1", "blocks": [{"type": "paragraph", "content": "Plan the recovery day."}]}',
                    metadata={
                        "candidate_visible": True,
                        "path": "sources/request.email.json",
                        "artifact_type": "email",
                        "content_mode": "document_v1",
                    },
                ),
                SourcePackMaterial(
                    id="semantic_plan_output",
                    title="Working Session Plan",
                    content='{"schema_version": "document_v1", "blocks": [{"type": "paragraph", "content": "Template"}]}',
                    metadata={
                        "candidate_visible": True,
                        "path": "outputs/01_working_session_plan.document.json",
                        "artifact_type": "document",
                        "content_mode": "document_v1",
                        "ai_draft": True,
                        "deliverable": "working_session_plan",
                        "deliverable_label": "Working Session Plan",
                    },
                ),
            ]
        }
    )
    source_pack_repository.save_pack(pack)

    _, projected = _project_scoring_input(family)
    rows = {
        row["path"]: row
        for row in projected.candidate_capability_manifest["artifacts"]
    }
    # document_v1 is a workspace rendering mode; for scoring it means the
    # candidate had full access to the material.
    assert rows["sources/request.email.json"]["content_mode"] == "full"
    assert rows["sources/request.email.json"]["edit_mechanisms"] == ["read_only"]
    # Semantic editable outputs (artifact_type document/email) support the
    # Work-tab direct Save, so the access manifest must list direct_edit.
    plan = rows["outputs/01_working_session_plan.document.json"]
    assert plan["content_mode"] == "full"
    assert plan["edit_mechanisms"] == ["change_set", "direct_edit"]


def test_legacy_candidate_workspace_manifest_keeps_change_set_only(client) -> None:
    family = _family_with_mixed_candidate_access()

    _, projected = _project_scoring_input(
        family,
        direct_edit_capability_version=None,
    )

    editable = [
        artifact
        for artifact in projected.candidate_capability_manifest["artifacts"]
        if artifact["path"] in {"action_plan.json", "stakeholder_note.md"}
    ]
    assert projected.candidate_capability_manifest["version"] == "2.0"
    assert [artifact["edit_mechanisms"] for artifact in editable] == [
        ["change_set"],
        ["change_set"],
    ]


def test_standard_simulator_manifest_keeps_rendered_simulation_materials(client) -> None:
    family = _family_with_mixed_candidate_access()

    _, projected = _project_scoring_input(family, workspace_runtime=None)

    rows = {artifact["path"]: artifact for artifact in projected.candidate_capability_manifest["artifacts"]}
    assert rows["legacy_visible.csv"]["title"] == "Legacy visible data"


@pytest.mark.parametrize("path", ["people.csv", "plan.md", "missing.csv"])
def test_coaching_sources_require_read_only_manifest_paths(path):
    from app.projections.scoring_input import candidate_capability_manifest

    snapshot = {key: {} for key in (
        "snapshot_version", "task_family", "variant", "task_prompt", "rubric", "attempt",
        "session_scoring_policy",
    )}
    sources = {"attendee count": path}
    snapshot.update(
        flow_config={"coaching_topics": ["attendee count"], "coaching_sources": sources},
        simulation_spec={"materials": []},
        pack={"materials": [
            {"title": material_path, "content": "Synthetic", "metadata": {
                "candidate_visible": True, "path": material_path, "ai_draft": editable,
            }}
            for material_path, editable in [("people.csv", False), ("plan.md", True)]
        ]},
    )
    if path != "people.csv":
        with pytest.raises(ValueError) as exc:
            candidate_capability_manifest(
                snapshot, workspace_runtime="candidate_workspace", direct_edit_capability_version=None,
            )
        assert str(exc.value) == f"coaching_source_not_read_only_artifact: attendee count -> {path}"
    else:
        manifest = candidate_capability_manifest(
            snapshot, workspace_runtime="candidate_workspace", direct_edit_capability_version=None,
        )
        assert manifest["coaching_sources"] == sources
        assert manifest["coaching_topics"] == ["attendee count"]


def test_artifact_titles_do_not_depend_on_coaching_topics():
    from app.projections.scoring_input import candidate_capability_manifest
    snapshot = {key: {} for key in ("snapshot_version", "task_family", "variant", "task_prompt", "rubric", "attempt", "session_scoring_policy")}
    snapshot.update(flow_config={}, simulation_spec={"materials": []}, pack={"materials": [{
        "title": "People sheet", "content": "Synthetic rows", "metadata": {
            "candidate_visible": True, "path": "people.csv", "artifact_type": "csv", "content_mode": "full",
        },
    }]})
    without = candidate_capability_manifest(snapshot, workspace_runtime="candidate_workspace", direct_edit_capability_version=None)
    snapshot["flow_config"] = {"coaching_topics": ["attendee count"]}
    with_topics = candidate_capability_manifest(snapshot, workspace_runtime="candidate_workspace", direct_edit_capability_version=None)
    assert without["artifacts"] == with_topics["artifacts"]
    assert without["artifacts"][0]["title"] == "People sheet"


def test_non_candidate_visible_pack_titles_cannot_override_visible_titles():
    from app.projections.scoring_input import candidate_capability_manifest
    snapshot = {key: {} for key in ("snapshot_version", "task_family", "variant", "task_prompt", "rubric", "attempt", "session_scoring_policy")}
    visible = {"title": "Visible title", "content": "Synthetic", "metadata": {
        "candidate_visible": True, "path": "source.md", "artifact_type": "md",
    }}
    snapshot.update(flow_config={}, simulation_spec={"materials": []}, pack={"materials": [visible]})
    for visibility in (False, None):
        snapshot["pack"]["materials"].append({"title": "Private title", "content": "Private", "metadata": {
            "candidate_visible": visibility, "path": "source.md", "artifact_type": "md",
        }})
    manifest = candidate_capability_manifest(snapshot, workspace_runtime="candidate_workspace", direct_edit_capability_version=None)
    assert [row["title"] for row in manifest["artifacts"]] == ["Visible title"]
    assert "Private title" not in json.dumps(manifest)
