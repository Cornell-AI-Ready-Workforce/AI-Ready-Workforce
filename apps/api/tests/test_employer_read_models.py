from helpers import append_test_scoring_events, create_validated_case
from stored_steps import store_steps_score

import copy
import pytest
from uuid import UUID

from app.core.security import issue_access_token
from app.schemas.cases import (
    CaseSpec,
    Rubric,
    RubricDimension,
    TaskVariant,
)
from app.schemas.contracts import (
    ReviewQueueItem,
)
from app.schemas.source_packs import (
    SourcePack,
    SourcePackMaterial,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.services.candidate_workspace import workspace_service
from app.content.document_compilation import compile_document_v1
from app.services import employer_read_models
from app.services.employer_report_scores import display_score_stat, median_float
from app.services.org_directory import ensure_membership, ensure_organization, ensure_user
from app.repositories.runtime import (
    case_repository,
    scoring_repository,
    session_repository,
    source_pack_repository,
)
from helpers import create_candidate_workspace_family


def test_employer_score_statistics_convert_the_raw_aggregate_once():
    raw_median = median_float([0.49, 0.51])

    assert display_score_stat(raw_median) == 3


def _strip(payload: dict, paths: set[tuple[str, ...]]) -> dict:
    out = copy.deepcopy(payload)
    for path in paths:
        node = out
        for key in path[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
            if node is None:
                break
        if isinstance(node, dict) and path[-1] in node:
            node[path[-1]] = None
    return out


def _candidate_headers(candidate_id: str, *, tenant_id: str = "tenant_a") -> dict[str, str]:
    token = issue_access_token(role="candidate", user_id=candidate_id, tenant_id=tenant_id).access_token
    return {"Authorization": f"Bearer {token}"}


def _create_case(client, headers: dict[str, str]) -> dict:
    response = create_validated_case(
        client,
        "/v1/cases",
        headers=headers,
        json={
            "title": "Employer read model case",
            "scenario": "Review a candidate's written analysis and judge evidence quality.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["dashboard_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["dashboard_workspace", "copilot"],
        },
    )
    assert response.status_code == 201
    return response.json()


def _assessment_family(*, evidence_summary: bool = False) -> TaskFamily:
    family = create_candidate_workspace_family()
    attempt = family.flow_config.attempts[0].model_copy(
        update={"assessment_template_id": "tpl_assessment_quality"}
    )
    family = family.model_copy(
        update={
            "flow_config": family.flow_config.model_copy(
                update={"attempts": [attempt]}
            )
        }
    )
    case_repository.save_task_family(family)
    if not evidence_summary:
        return family
    source_pack_id = family.flow_config.attempts[0].source_pack_id
    assert source_pack_id is not None
    pack = source_pack_repository.get_pack(source_pack_id)
    assert pack is not None
    retained_materials = [
        material
        for material in pack.materials
        if material.metadata.get("deliverable")
        not in {"action_plan", "stakeholder_note"}
    ]
    source_pack_repository.save_pack(
        pack.model_copy(
            update={
                "materials": [
                    *retained_materials,
                    SourcePackMaterial(
                        id="proposal_summary",
                        title="proposal_summary.md",
                        content="# AI draft proposal summary",
                        metadata={
                            "candidate_visible": True,
                            "path": "proposal_summary.md",
                            "artifact_type": "md",
                            "deliverable": "proposal_summary",
                            "deliverable_label": "Proposal summary",
                            "ai_draft": True,
                        },
                    ),
                    SourcePackMaterial(
                        id="kickoff_email",
                        title="kickoff_email.md",
                        content="AI draft kickoff email.",
                        metadata={
                            "candidate_visible": True,
                            "path": "kickoff_email.md",
                            "artifact_type": "md",
                            "deliverable": "kickoff_email",
                            "deliverable_label": "Kickoff email",
                            "ai_draft": True,
                        },
                    ),
                ]
            }
        )
    )
    variant = family.variants[0].model_copy(
        update={"deliverables": ["proposal_summary", "kickoff_email"]}
    )
    family = family.model_copy(update={"variants": [variant]})
    case_repository.save_task_family(family)
    return family


def _create_assessment_run(
    client,
    headers: dict[str, str],
    title: str,
    label: str,
    email: str,
    *,
    task_family_id: UUID | None = None,
    evidence_summary: bool = False,
) -> dict:
    family_id = task_family_id
    if family_id is None:
        family_id = _assessment_family(evidence_summary=evidence_summary).id
    run = client.post(
        "/v1/assessment-runs",
        headers=headers,
        json={
            "task_family_id": str(family_id),
            "title": title,
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run.status_code == 201, run.text
    participant = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/participants",
        headers=headers,
        json={"participant_label": label, "participant_email": email},
    )
    assert participant.status_code == 201, participant.text
    participant_payload = participant.json()
    token = participant_payload["start_url"].split("token=", 1)[1]
    launch = client.post("/v1/assessment-launch", json={"token": token})
    assert launch.status_code == 201, launch.text
    launch_payload = launch.json()
    candidate_headers = _candidate_headers(launch_payload["candidate_id"])
    acknowledged = client.post(
        f"/v1/sessions/{launch_payload['session_id']}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                    },
                }
            ]
        },
    )
    assert acknowledged.status_code == 202, acknowledged.text
    if not evidence_summary:
        for artifact in workspace_service.list_artifacts(launch_payload["session_id"]):
            if artifact["status"] != "active":
                continue
            material_id = artifact["latest_revision"]["metadata"]["material_id"]
            workspace_service.append_revision(
                artifact_id=artifact["artifact_id"],
                base_revision_id=artifact["latest_revision_id"],
                content=f"Candidate revision for {artifact['title']}",
                created_by_actor="candidate",
            )
            selected = client.put(
                f"/v1/sessions/{launch_payload['session_id']}/workspace/deliverables/{material_id}/selection",
                headers=candidate_headers,
                json={"artifact_id": artifact["artifact_id"]},
            )
            assert selected.status_code == 200, selected.text
    return {
        "run": run.json(),
        "participant": {
            **participant_payload,
            "session_id": launch_payload["session_id"],
            "candidate_id": launch_payload["candidate_id"],
        },
    }


def _score_participant_session(
    client,
    reviewer_headers: dict[str, str],
    participant: dict,
    *,
    prepare_deliverables: bool = True,
) -> dict:
    session_id = participant["session_id"]
    if prepare_deliverables:
        _prepare_participant_deliverables(client, participant)
    append_test_scoring_events(
        session_id,
        [
            {
                "event_type": "assistant_message",
                "payload": {
                    "allowed": True,
                    "message": "Help me review this submission.",
                    "reply": "Check it against the rubric evidence.",
                },
            }
        ],
        producer="assistant",
    )
    append_test_scoring_events(
        session_id,
        [{"event_type": "sql_query_error", "payload": {}}],
        producer="execution_runtime",
    )
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    session_repository.save_session(
        session.model_copy(
            update={
                "status": "submitted",
                "final_response": (
                    "I would revise the feedback with a rubric anchor and a "
                    "concrete next step."
                ),
            }
        )
    )
    return store_steps_score(session_id)


def _prepare_participant_deliverables(client, participant: dict) -> None:
    session_id = participant["session_id"]
    candidate_id = participant["candidate_id"]
    candidate_headers = _candidate_headers(candidate_id)
    progress = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert progress.status_code == 200, progress.text
    for deliverable in progress.json()["deliverables"]:
        assert deliverable["eligible_artifact_ids"]
        artifact = workspace_service.get_artifact(
            deliverable["eligible_artifact_ids"][0]
        )
        latest = artifact["latest_revision"]
        if latest["created_by_actor"] != "candidate":
            workspace_service.append_revision(
                artifact_id=artifact["artifact_id"],
                base_revision_id=artifact["latest_revision_id"],
                content=f"Candidate revision for {artifact['title']}.",
                created_by_actor="candidate",
            )
        selected = client.put(
            f"/v1/sessions/{session_id}/workspace/deliverables/"
            f"{deliverable['key']}/selection",
            headers=candidate_headers,
            json={"artifact_id": artifact["artifact_id"]},
        )
        assert selected.status_code == 200, selected.text


def _seed_workspace_identity() -> None:
    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")
    ensure_user("admin_1", email="admin@tenant-a.test", display_name="Admin One")
    ensure_membership(organization_id="tenant_a", user_id="admin_1", role="admin")


def _assert_keys_absent(payload: object, forbidden: set[str]) -> None:
    if isinstance(payload, dict):
        assert forbidden.isdisjoint(payload), f"found forbidden keys: {forbidden.intersection(payload)}"
        for value in payload.values():
            _assert_keys_absent(value, forbidden)
    elif isinstance(payload, list):
        for value in payload:
            _assert_keys_absent(value, forbidden)


def test_case_detail_prefers_active_published_contract_over_newer_draft(
    client,
    reviewer_headers,
):
    source_pack = SourcePack(
        tenant_id="tenant_a",
        title="PRO Intake authored materials",
        source_type="mock_assessment_data",
        status="approved",
        materials=[
            SourcePackMaterial(
                id="proposal_summary_draft",
                title="ai_draft_proposal_summary.json",
                content="{}",
                metadata={
                    "artifact_type": "json",
                    "candidate_visible": True,
                    "deliverable": "proposal_summary",
                    "deliverable_label": "Proposal summary",
                    "ai_draft": True,
                },
            ),
            SourcePackMaterial(
                id="kickoff_email_draft",
                title="ai_draft_kickoff_email.md",
                content="Draft kickoff email.",
                metadata={
                    "artifact_type": "md",
                    "candidate_visible": True,
                    "deliverable": "kickoff_email",
                    "deliverable_label": "Kickoff email",
                    "ai_draft": True,
                },
            ),
        ],
        permissions={"source_pack_variant": "attempt_1"},
    )
    case = CaseSpec(
        tenant_id="tenant_a",
        source_pack_id=source_pack.id,
        title="PRO Intake",
        scenario="Create proposal_summary.json and kickoff_email.md.",
        simulator_block_ids=["policy_judgment"],
        simulator_tool_ids=["copilot"],
        parts=[
            {
                "title": "Queue triage",
                "description": "Prioritize the work queue.",
                "deliverable_type": "queue_priority_plan",
            },
            {
                "title": "Escalation note",
                "description": "Prepare the escalation note.",
                "deliverable_type": "issue_escalation_note",
            },
        ],
        blueprint_summary={
            "deliverable_types": ["queue_priority_plan", "issue_escalation_note"],
            "rubric_dimension_keys": ["prioritization", "policy_judgment"],
        },
    )
    rubric = Rubric(
        dimensions=[
            RubricDimension(
                key="evidence_judgment",
                anchor="Distinguishes supported claims from unresolved assumptions.",
                weight=0.6,
            ),
            RubricDimension(
                key="responsible_ai_collaboration",
                anchor="Verifies model output before it reaches the deliverable.",
                weight=0.4,
            ),
        ],
    )
    variant = TaskVariant(
        prompt="Prepare the proposal summary and kickoff email.",
        deliverables=["proposal_summary", "kickoff_email"],
    )
    family = TaskFamily(
        case_id=case.id,
        rubric_id=rubric.id,
        variants=[variant],
        status="published",
        template_lifecycle_status="active",
        version=1,
        flow_config={
            "attempt_mode": "single_attempt",
            "attempts": [
                {
                    "key": "attempt_1",
                    "task_variant_id": str(variant.id),
                    "pack_variant": "attempt_1",
                    "source_pack_id": str(source_pack.id),
                    "rubric_behavior": "baseline",
                    "rubric_id": str(rubric.id),
                }
            ],
        },
    )
    draft_source_pack = SourcePack(
        tenant_id="tenant_a",
        title="Newer draft materials",
        source_type="mock_assessment_data",
        status="approved",
        materials=[
            SourcePackMaterial(
                id="draft_only_brief",
                title="draft_only_brief.md",
                content="Draft-only instructions.",
                metadata={
                    "artifact_type": "md",
                    "candidate_visible": True,
                    "deliverable": "draft_only_brief",
                    "deliverable_label": "Draft-only brief",
                    "ai_draft": True,
                },
            )
        ],
        permissions={"source_pack_variant": "attempt_1"},
    )
    draft_rubric = Rubric(
        dimensions=[
            RubricDimension(
                key="draft_only_dimension",
                anchor="This draft rubric is not the production contract.",
                weight=1,
            )
        ],
    )
    draft_variant = TaskVariant(
        prompt="Prepare the draft-only brief.",
        deliverables=["draft_only_brief"],
    )
    newer_draft = TaskFamily(
        id=UUID("00000000-0000-0000-0000-000000000001"),
        case_id=case.id,
        rubric_id=draft_rubric.id,
        variants=[draft_variant],
        status="generated",
        template_lifecycle_status="draft",
        version=1,
        flow_config={
            "attempt_mode": "single_attempt",
            "attempts": [
                {
                    "key": "attempt_1",
                    "task_variant_id": str(draft_variant.id),
                    "pack_variant": "attempt_1",
                    "source_pack_id": str(draft_source_pack.id),
                    "rubric_behavior": "baseline",
                    "rubric_id": str(draft_rubric.id),
                }
            ],
        },
    )
    source_pack_repository.save_pack(draft_source_pack)
    source_pack_repository.save_pack(source_pack)
    case_repository.save_case(case)
    case_repository.save_rubric(draft_rubric, owner_tenant_id=case.tenant_id)
    case_repository.save_rubric(rubric, owner_tenant_id=case.tenant_id)
    case_repository.save_task_family(newer_draft)
    case_repository.save_task_family(family)

    response = client.get(f"/v1/employer/cases/{case.id}", headers=reviewer_headers)

    assert response.status_code == 200
    payload = response.json()
    assert [item["title"] for item in payload["deliverables"]] == [
        "proposal_summary.json",
        "kickoff_email.md",
    ]
    assert [item["key"] for item in payload["rubric_dimensions"]] == [
        "evidence_judgment",
        "responsible_ai_collaboration",
    ]
    assert [item["weight"] for item in payload["rubric_dimensions"]] == ["60%", "40%"]
    assert payload["rubric_dimensions"][0]["description"] == (
        "Distinguishes supported claims from unresolved assumptions."
    )


def test_case_detail_does_not_fabricate_content_from_identifiers() -> None:
    from app.services.employer_read_models import (
        _deliverables_for_case,
        _rubric_dimensions_for_case,
    )

    case = CaseSpec(
        tenant_id="tenant_a",
        title="Identifiers only",
        scenario="No authored deliverable or rubric content is available.",
        blueprint_summary={
            "deliverable_types": ["recommendation_memo"],
            "rubric_dimension_keys": ["business_judgment"],
        },
    )

    assert _deliverables_for_case(case, []) == []
    assert _rubric_dimensions_for_case(case, []) == []


def test_employer_read_models_back_all_landed_wireframe_screens(client, admin_headers, reviewer_headers):
    _seed_workspace_identity()
    case = _create_case(client, admin_headers)
    assessment_family = _assessment_family()
    seeded = [
        _create_assessment_run(
            client,
            admin_headers,
            title=f"Cohort {idx}",
            label=f"Candidate {idx}",
            email=f"candidate{idx}@example.test",
            task_family_id=assessment_family.id,
        )
        for idx in range(6)
    ]
    _score_participant_session(client, reviewer_headers, seeded[-1]["participant"])

    dashboard = client.get("/v1/employer/dashboard", headers=reviewer_headers)
    assert dashboard.status_code == 200
    dashboard_payload = dashboard.json()
    _assert_keys_absent(dashboard_payload, {"confidence", "mean_confidence", "confidence_sample_size"})
    assert dashboard_payload["active_cases"] >= 1
    assert dashboard_payload["awaiting_review"] >= 1
    assert dashboard_payload["recent_sessions"][0]["candidate_label"] == "Candidate 5"
    assert dashboard_payload["recent_sessions"][0]["score_status"] is None

    cases_index = client.get("/v1/employer/cases", headers=reviewer_headers)
    assert cases_index.status_code == 200
    case_rows = cases_index.json()["items"]
    assert any(item["id"] == case["id"] and "task_family_count" in item for item in case_rows)
    case_row = next(item for item in case_rows if item["id"] == case["id"])
    assert case_row["category"] == "Analysis Simulation"
    assert case_row["duration_minutes"] > 0
    assessment_case_row = next(item for item in case_rows if item["candidate_count"] == 6)
    assert assessment_case_row["median_score_out_of_5"] in range(0, 6)
    assert "median_score" not in assessment_case_row

    case_detail = client.get(f"/v1/employer/cases/{assessment_case_row['id']}", headers=reviewer_headers)
    assert case_detail.status_code == 200
    case_detail_payload = case_detail.json()
    assert case_detail_payload["case"]["id"] == assessment_case_row["id"]
    assert case_detail_payload["category"] == assessment_case_row["category"]
    assert case_detail_payload["candidate_count"] == 6
    assert case_detail_payload["rubric_dimensions"]
    assert case_detail_payload["deliverables"]

    review_queue = client.get("/v1/employer/review-queue", headers=reviewer_headers)
    assert review_queue.status_code == 200
    queue_items = review_queue.json()["items"]
    assert queue_items
    assert queue_items[0]["candidate_label"] == "Candidate 5"
    assert queue_items[0]["candidate_email"] == "candidate5@example.test"
    assert queue_items[0]["case_title"] == assessment_case_row["title"]
    assert queue_items[0]["score_out_of_5"] in range(0, 6)
    assert "score" not in queue_items[0]
    # A steps_v1 result holds no trigger codes.
    assert queue_items[0]["flag_count"] == 0
    assert queue_items[0]["score_status"] is None
    _assert_keys_absent(queue_items[0], {"decision_support"})

    candidates = client.get("/v1/employer/candidates", headers=reviewer_headers)
    assert candidates.status_code == 200
    candidate_payload = candidates.json()
    assert candidate_payload["total"] == 6
    assert candidate_payload["truncated"] is False
    assert {row["candidate_label"] for row in candidate_payload["items"]} >= {f"Candidate {idx}" for idx in range(6)}
    scored_candidate = next(row for row in candidate_payload["items"] if row["candidate_label"] == "Candidate 5")
    assert scored_candidate["recent_case_title"] == assessment_case_row["title"]
    assert scored_candidate["recent_assessment_run_title"] == "Cohort 5"
    assert scored_candidate["recent_assessment_run_id"] == seeded[-1]["run"]["id"]
    assert scored_candidate["review_status"] == "in_review"
    _assert_keys_absent(
        scored_candidate,
        {"stage", "report_available", "best_score", "human_review_completed", "review_required"},
    )

    reports = client.get("/v1/employer/reports", headers=reviewer_headers)
    assert reports.status_code == 200
    reports_payload = reports.json()
    report_rows = reports_payload["items"]
    assert len(report_rows) == 1
    assert report_rows[0]["candidate_label"] == "Candidate 5"
    assert report_rows[0]["score_out_of_5"] in range(0, 6)
    assert "score" not in report_rows[0]
    assert report_rows[0]["case_title"] == assessment_case_row["title"]
    assert report_rows[0]["category"] == assessment_case_row["category"]
    assert report_rows[0]["review_status"] == "in_review"
    assert report_rows[0]["score_status"] is None
    _assert_keys_absent(
        report_rows[0],
        {"verdict", "confidence", "needs_human_review", "has_human_review"},
    )
    assert reports_payload["stats"]["total"] == 1
    assert reports_payload["stats"]["in_review"] == 1
    assert reports_payload["stats"]["awaiting_review"] == 0
    assert reports_payload["stats"]["review_complete"] == 0
    assert reports_payload["stats"]["median_score_out_of_5"] in range(0, 6)
    assert reports_payload["stats"]["p25_score_out_of_5"] in range(0, 6)
    assert reports_payload["stats"]["p75_score_out_of_5"] in range(0, 6)
    assert not {"median", "p25", "p75"} & reports_payload["stats"].keys()
    assert "signal_share_pct" not in reports_payload["stats"]
    assert "strong_signals" not in reports_payload["stats"]
    assert "flagged" not in reports_payload["stats"]
    assert "pass_rate_pct" not in reports_payload["stats"]
    assert "strong_hires" not in reports_payload["stats"]
    assert [bucket["score_out_of_5"] for bucket in reports_payload["histogram"]] == list(range(0, 6))
    assert sum(bucket["count"] for bucket in reports_payload["histogram"]) == 1
    assert all("lower" not in bucket and "upper" not in bucket for bucket in reports_payload["histogram"])
    assert reports_payload["total_runs_scanned"] == 6

    report_detail = client.get(f"/v1/employer/reports/{report_rows[0]['session_id']}", headers=reviewer_headers)
    assert report_detail.status_code == 200
    report_detail_payload = report_detail.json()
    assert report_detail_payload["summary"]["report_available"] is True
    assert report_detail_payload["human_review"]["session_id"] == report_rows[0]["session_id"]
    _assert_keys_absent(
        report_detail_payload,
        {"confidence", "final_confidence", "decision_support", "override_confidence"},
    )

    cohorts = client.get("/v1/employer/cohorts", headers=reviewer_headers)
    assert cohorts.status_code == 200
    cohort_payload = cohorts.json()
    assert cohort_payload["workspace_label"] == "Tenant A"
    assert len(cohort_payload["cohorts"]) == 6
    scored_cohort = next(item for item in cohort_payload["cohorts"] if item["id"] == seeded[-1]["run"]["id"])
    assert scored_cohort["role_label"] == "Cohort 5"
    assert scored_cohort["candidates"] == 1
    assert scored_cohort["scored"] == 1
    assert scored_cohort["destination_path"] == (
        f"/assessments?run={seeded[-1]['run']['id']}"
    )
    assert scored_cohort["stage"] in {"scoring", "calibrating", "closed", "authoring"}
    _assert_keys_absent(scored_cohort, {"cohort_kappa", "kappa_trend_7d", "kappa_delta_7d"})
    assert [stat["label"] for stat in cohort_payload["stats"]] == [
        "In flight",
        "Scored submissions",
        "Pending review",
    ]
    assert "alerts" not in cohort_payload
    assert {item["flag"] for item in cohort_payload["cohorts"]} <= {None, "archived"}

    settings = client.get("/v1/employer/workspace-settings", headers=admin_headers)
    assert settings.status_code == 200
    settings_payload = settings.json()
    assert settings_payload["organization"]["name"] == "Tenant A"
    assert settings_payload["admin_policy"]["default_retention_ttl_days"] == 1095
    assert {member["user_id"] for member in settings_payload["team_members"]} == {"admin_1", "hiring_specialist_1"}
    assert settings_payload["unsupported_fields"] == ["billing_plan", "logo_upload", "support_email", "timezone"]


def test_report_detail_exposes_backend_authored_evidence_summary(client, admin_headers, reviewer_headers):
    seeded = _create_assessment_run(
        client,
        admin_headers,
        title="Evidence summary cohort",
        label="Evidence Candidate",
        email="evidence@example.test",
        evidence_summary=True,
    )
    session_id = UUID(seeded["participant"]["session_id"])
    session = session_repository.get_session(session_id)
    assert session is not None
    candidate_workspace_session = session.model_copy(
        update={
            "policy": {
                **session.policy,
                "assessment_type": "pro_intake_kickoff_v1",
            }
        }
    )
    session_repository.save_session(candidate_workspace_session)
    deliverables = [
        artifact
        for artifact in workspace_service.list_artifacts(str(session_id))
        if artifact["status"] == "active"
    ]
    assert [artifact["title"] for artifact in deliverables] == [
        "proposal_summary.md",
        "kickoff_email.md",
    ]
    email_document = compile_document_v1(
        "# Candidate revision for kickoff_email.md\n\nSend **today**.",
        presentation_type="document",
        material_id="kickoff_email",
    )
    from stored_artifacts import stored_revision

    for artifact in deliverables:
        stored_revision(
            artifact_id=artifact["artifact_id"],
            content=(
                email_document
                if artifact["title"] == "kickoff_email.md"
                else f"# Candidate revision for {artifact['title']}"
            ),
            created_by_actor="candidate",
        )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "workspace_deliverable_selection_changed",
                "payload": {
                    "actor_type": "candidate",
                    "deliverable_key": artifact["latest_revision"]["metadata"][
                        "material_id"
                    ],
                    "artifact_id": artifact["artifact_id"],
                    "artifact_revision_id": workspace_service.get_artifact(
                        artifact["artifact_id"]
                    )["latest_revision_id"],
                },
            }
            for artifact in deliverables
        ],
        producer="candidate_workspace",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "session_submitted",
                "payload": {
                    "source": "candidate_submit",
                    "workspace_deliverables": [
                        {
                            "deliverable_key": artifact["latest_revision"][
                                "metadata"
                            ]["material_id"],
                            "artifact_id": artifact["artifact_id"],
                            "revision_id": workspace_service.get_artifact(
                                artifact["artifact_id"]
                            )["latest_revision_id"],
                            "content_hash": workspace_service.get_artifact(
                                artifact["artifact_id"]
                            )["latest_revision"]["content_hash"],
                        }
                        for artifact in deliverables
                    ],
                },
            }
        ],
        producer="session_lifecycle",
    )
    session_repository.append_events(
        session_id,
        [
            {"event_type": "ai_prompt_sent", "payload": {}},
            {"event_type": "ai_prompt_sent", "payload": {}},
            {"event_type": "artifact_revision_after_ai_response", "payload": {}},
            {"event_type": "check_logged", "payload": {}},
        ],
        producer="session_ingest",
    )
    session_repository.append_events(
        session_id,
        [{"event_type": "workspace_artifact_opened", "payload": {}}],
        producer="candidate_workspace",
    )
    session_repository.append_events(
        session_id,
        [{"event_type": "assistant_message", "payload": {}}],
        producer="assistant",
    )
    session_repository.append_events(
        session_id,
        [{"event_type": "changeset_created", "payload": {}}],
        producer="assistant_changeset",
    )
    session_repository.append_events(
        session_id,
        [{"event_type": "changeset_applied", "payload": {}}],
        producer="candidate_workspace_system",
    )
    _score_participant_session(
        client,
        reviewer_headers,
        seeded["participant"],
        prepare_deliverables=False,
    )
    stored_report = scoring_repository.get_report(session_id)
    assert stored_report is not None
    stored_overall_score = stored_report.score_result.overall_score
    first_selected = workspace_service.get_artifact(deliverables[0]["artifact_id"])
    workspace_service.append_revision(
        artifact_id=first_selected["artifact_id"],
        base_revision_id=first_selected["latest_revision_id"],
        content="# Post-submit mutation that must not alter reviewer evidence",
        created_by_actor="system",
    )

    response = client.get(
        f"/v1/employer/reports/{session_id}",
        headers=reviewer_headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert [item["artifact_manifest"]["title"] for item in payload["deliverables"]] == [
        "proposal_summary.md",
        "kickoff_email.md",
    ]
    assert [item["deliverable_type"] for item in payload["deliverables"]] == [
        "proposal_summary",
        "kickoff_email",
    ]
    assert payload["deliverables"][0]["content_markdown"] == (
        "# Candidate revision for proposal_summary.md"
    )
    assert "Post-submit mutation" not in payload["deliverables"][0]["content_markdown"]
    assert payload["deliverables"][1]["content_markdown"] == (
        "# Candidate revision for kickoff_email.md\n\nSend **today**."
    )
    assert payload["deliverables"][1]["content_json"] == email_document
    assert payload["deliverables"][1]["content_html"] is None
    assert all(item["artifact_manifest"]["source"] == "candidate_workspace" for item in payload["deliverables"])
    assert payload["evidence_summary"] == {
        "deliverable_count": 2,
        "artifact_open_count": 1,
        "prompt_count": 2,
        "assistant_message_count": 2,
        "assistant_action_count": 4,
        "edit_after_ai_response_count": 1,
        "checks_log_count": 1,
        "claim_audit_count": 0,
        "final_output_count": 1,
        "attempt_2_delta_count": 0,
        "ai_trace_count": 7,
        "revision_count": 2,
        "checkpoint_evidence_count": 3,
        "score_evidence_gap_count": 0,
        "score_evidence_gap_dimension_keys": [],
        "score_status": "supported",
    }
    assert payload["evidence_summary"]["score_evidence_gap_count"] == len(payload["summary"]["score_diagnostics"])
    assert payload["summary"]["needs_human_review"] is False
    assert payload["report"]["score_result"]["overall_score"] == stored_overall_score
    persisted_report = scoring_repository.get_report(session_id)
    assert persisted_report is not None
    assert persisted_report.score_result.overall_score == stored_overall_score


def test_candidate_review_status_comes_only_from_review_lifecycle(client, admin_headers):
    seeded = [
        _create_assessment_run(
            client,
            admin_headers,
            title=f"Lifecycle {label}",
            label=label,
            email=f"{label.replace(' ', '').lower()}@example.test",
        )
        for label in ("Awaiting Candidate", "Review Candidate", "Complete Candidate")
    ]
    review_session_id = seeded[1]["participant"]["session_id"]
    scoring_repository.save_review_item(
        ReviewQueueItem(
            session_id=review_session_id,
            tenant_id="tenant_a",
            reason="manual_review_started",
            created_by="test",
        )
    )
    complete_session_id = seeded[2]["participant"]["session_id"]
    completed = client.put(
        f"/v1/reports/{complete_session_id}/human-review",
        headers=admin_headers,
        json={
            "review_status": "approved",
            "notes_markdown": "Human review completed against the submitted evidence.",
        },
    )
    assert completed.status_code == 200

    resolved = _create_assessment_run(
        client,
        admin_headers,
        title="Lifecycle Resolved Candidate",
        label="Resolved Candidate",
        email="resolvedcandidate@example.test",
    )
    resolved_session_id = resolved["participant"]["session_id"]
    scoring_repository.save_review_item(
        ReviewQueueItem(
            session_id=resolved_session_id,
            tenant_id="tenant_a",
            reason="manual_review_started",
            created_by="test",
        )
    )
    resolved_response = client.post(
        f"/v1/submissions/{resolved_session_id}/reviews",
        headers=admin_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 100, "score": 4}
            ],
            "decision": "approved",
            "reviewer_note": "Completed human review against the submitted evidence.",
        },
    )
    assert resolved_response.status_code == 201

    response = client.get("/v1/employer/candidates", headers=admin_headers)
    assert response.status_code == 200
    statuses = {row["candidate_label"]: row["review_status"] for row in response.json()["items"]}
    assert statuses == {
        "Awaiting Candidate": "awaiting_review",
        "Review Candidate": "in_review",
        "Complete Candidate": "review_complete",
        "Resolved Candidate": "review_complete",
    }


def test_employer_session_view_is_a_stamped_rebuildable_projection(client, admin_headers, reviewer_headers):
    """Storing a score caches the employer view with a projection version and
    stream position. The position matches the input stream. Rebuilding the
    view reproduces the cached fields other than the score timestamp."""
    _seed_workspace_identity()
    seeded = _create_assessment_run(
        client, admin_headers, title="Cohort ESV", label="Candidate ESV", email="esv@example.test"
    )
    _score_participant_session(client, reviewer_headers, seeded["participant"])
    session_id = seeded["participant"]["session_id"]

    from app.db.session import SessionLocal
    from app.models.entities import EmployerSessionViewModel

    with SessionLocal() as db:
        row = db.get(EmployerSessionViewModel, str(session_id))
    assert row is not None, "the stored score did not materialize the employer_session_views cache"
    # Stamp columns present after materialization.
    assert row.projection_version
    assert row.stream_position is not None

    from app.projections import employer_session_view, load_stream_slice, stream_position_for

    session_obj = session_repository.get_session(UUID(session_id))
    saved = scoring_repository.get_score(UUID(session_id))
    cached_payload = dict(row.payload)
    stream = load_stream_slice(str(session_id), tenant_id="tenant_a")

    # The cache stamp agrees with the stream slice the projector reads.
    assert row.stream_position == stream_position_for(stream)

    rebuilt = employer_session_view(
        stream,
        session=session_obj,
        score_result=saved,
        review_status=cached_payload["review_status"],
        participant={
            "participant_label": "Candidate ESV",
            "participant_email": "esv@example.test",
            "identity_resolved": True,
        },
    )
    volatile = {("last_scored_at",)}
    assert _strip(rebuilt.model_dump(mode="json"), volatile) == _strip(cached_payload, volatile)

    # Golden output.
    assert rebuilt.session_id == UUID(session_id)
    assert rebuilt.candidate_id == session_obj.candidate_id
    assert rebuilt.candidate_label == "Candidate ESV"
    assert rebuilt.candidate_email == "esv@example.test"
    assert rebuilt.report_available is True
    assert rebuilt.score == round(saved.overall_score * 100)


def test_employer_read_models_are_staff_only(client, candidate_headers):
    response = client.get("/v1/employer/dashboard", headers=candidate_headers)
    assert response.status_code == 403
    cohorts = client.get("/v1/employer/cohorts", headers=candidate_headers)
    assert cohorts.status_code == 403
    anchor = client.get("/v1/employer/anchors/structured_reasoning", headers=candidate_headers)
    assert anchor.status_code == 403
    settings = client.get("/v1/employer/workspace-settings", headers=candidate_headers)
    assert settings.status_code == 403


def test_workspace_settings_are_readable_by_non_admin_staff_without_invite_leak(client, admin_headers):
    _seed_workspace_identity()
    for role in ("hiring_specialist", "developer"):
        user_id = f"{role}_1"
        ensure_user(user_id, email=f"{role}@tenant-a.test", display_name=role.replace("_", " ").title())
        ensure_membership(organization_id="tenant_a", user_id=user_id, role=role)

    invite = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={"email": "pending@tenant-a.test", "role": "hiring_specialist"},
    )
    assert invite.status_code == 201

    for role in ("hiring_specialist", "developer"):
        token = issue_access_token(role=role, user_id=f"{role}_1", tenant_id="tenant_a").access_token
        response = client.get(
            "/v1/employer/workspace-settings",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["organization"]["name"] == "Tenant A"
        assert {member["role"] for member in payload["team_members"]} >= {"admin", role}
        assert payload["pending_invites"] == []


@pytest.mark.parametrize('invalid', [False, 'style', 'whitespace', '<!-- comment -->', '<!DOCTYPE html>', '<?xml version="1.0" encoding="utf-8"?>', '\uffff', '<section data-slide="²"><p>Text</p></section>', '<section data-slide="1"><table><tr><td>A</td><td><ul><li>X</li></ul></td><td>C</td></tr></table></section>', '<section data-slide="1"><ul><li>X</li><td>Y</td></ul></section>', '<section data-slide="1"><h2>T</h2><ol><li>X</li><th>Y</th></ol></section>'])
def test_employer_deliverable_projects_deck(client, monkeypatch, invalid):
    from pathlib import Path
    from helpers import create_frozen_session
    session = create_frozen_session(policy={'workspace_runtime': 'candidate_workspace'}, status='submitted')
    raw = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    artifact = workspace_service.create_artifact(
        session_id=str(session.id), artifact_type='html', title='Deck', content=raw,
        created_by_actor='system', metadata={'content_mode': 'deck_html_v1'},
    )
    if invalid == 'style':
        artifact['latest_revision']['content'] = raw.replace('</style>', 'p{display:none}</style>')
    elif invalid == 'whitespace':
        artifact['latest_revision']['content'] = ' \n '
    elif invalid:
        artifact['latest_revision']['content'] = invalid
    monkeypatch.setattr(employer_read_models, '_submitted_workspace_deliverable_rows',
                        lambda _: [(artifact, artifact['latest_revision'])])
    report = employer_read_models._report_deliverables(session)
    if invalid in (False, 'style'):
        assert '## Slide 1:' in report[0].content_markdown
    assert '<' not in report[0].content_markdown
    assert report[0].deck_unrenderable is bool(invalid)
    assert report[0].content_html == (None if invalid else artifact['latest_revision']['content'])
    from app.core.deck_html import deck_html_to_markdown
    assert report[0].content_markdown == (deck_html_to_markdown(raw) if invalid in (False, 'style') else '')
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision']['content'] == raw


def test_report_detail_returns_submitted_deck_html_and_clears_purged_content(client, reviewer_headers):
    from datetime import datetime, timezone
    from pathlib import Path

    from helpers import create_frozen_session
    from test_admin_policies import _expire_session
    from app.core.principal_context import PrincipalContext, with_principal
    from app.core.deck_html import canonicalize_deck
    from app.repositories.store import store

    session = create_frozen_session(
        policy={
            'workspace_runtime': 'candidate_workspace', 'raw_content_opt_in': True, 'retention_ttl_days': 1,
        }, status='submitted',
    )
    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    artifact = workspace_service.create_artifact(
        session_id=str(session.id), artifact_type='html', title='Deck',
        content=source.replace('data-id="s1"', "data-id='s1'"),
        created_by_actor='system', metadata={'content_mode': 'deck_html_v1'},
    )
    submitted = artifact['latest_revision']
    assert submitted['content'] == canonicalize_deck(source).decode()
    session_repository.append_events(session.id, [{
        'event_type': 'session_submitted',
        'payload': {'source': 'candidate_submit', 'workspace_deliverables': [{
            'deliverable_key': 'workforce_plan', 'artifact_id': artifact['artifact_id'],
            'revision_id': submitted['revision_id'], 'content_hash': submitted['content_hash'],
        }]},
    }], producer='session_lifecycle')
    workspace_service.append_revision(
        artifact_id=artifact['artifact_id'], base_revision_id=submitted['revision_id'],
        content=source.replace('Q3 workforce plan', 'Later draft'), created_by_actor='system',
    )

    response = client.get(f'/v1/employer/reports/{session.id}', headers=reviewer_headers)
    assert response.status_code == 200, response.text
    deliverable = response.json()['deliverables'][0]
    assert deliverable['content_html'] == submitted['content']
    assert deliverable['raw_content_retained'] is True

    _expire_session(str(session.id))
    with with_principal(PrincipalContext(
        tenant_id=session.tenant_id, user_id='retention', actor_type='worker', roles=('admin',),
    )):
        assert store.purge_candidate_workspace_revision_content(
            tenant_id=session.tenant_id, session_id=str(session.id), purged_at=datetime.now(timezone.utc),
        ) == 2
    response = client.get(f'/v1/employer/reports/{session.id}', headers=reviewer_headers)
    assert response.status_code == 200, response.text
    purged = response.json()['deliverables'][0]
    assert purged['content_html'] is None
    assert purged['raw_content_retained'] is False
    assert purged['content_markdown'] == ''
    assert purged['content_json'] == {}
