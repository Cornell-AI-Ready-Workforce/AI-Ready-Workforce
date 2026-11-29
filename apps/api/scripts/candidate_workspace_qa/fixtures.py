from __future__ import annotations

from typing import Any

from app.schemas.cases import (
    CaseSpec,
    Rubric,
    RubricDimension,
    TaskVariant,
)
from app.schemas.sessions import (
    Session,
)
from app.schemas.source_packs import (
    SourcePackMaterial,
)
from app.schemas.task_families import (
    TaskFamily,
    TaskFamilyFlowConfig,
)
from app.services.candidate_workspace import workspace_service
from app.services.instrument_snapshot import (
    build_instrument_snapshot,
)
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.services.source_packs import persist_single_attempt_instrument_pack
from app.services.source_pack_workspace import (
    frozen_instrument_workspace_seed_plan,
    seed_generated_source_pack_workspace,
)
from scripts.candidate_workspace_qa.common import (
    CANDIDATE_WORKSPACE_RUNTIME,
)


# ─────────────────────────────────────────────────────────────────
# WS10 B4 criterion-4 QA — fixture-free brief render + backend-unavailable block.
# Scenario 1: seed a cowork session with a frozen `policy.cowork_brief` and assert
# the brief renders on the real candidate route. Scenario 2: on a second such
# session, fault-inject a workspace GET failure (patch window.fetch for workspace
# requests) and assert the full-surface blocking state — identified by the
# `cowork-workspace-blocked` marker (distinct from the right rail's transient
# alert) with the composer gone (rule 6). Copy is not asserted, so the pending
# rule-10 blocking copy pick does not invalidate this QA.
#
# DEFERRED: the live browser RUN belongs to the orchestrator (needs the demo
# stack). The pure helpers below are unit-tested; the browser flow is not run here.
# ─────────────────────────────────────────────────────────────────


def _cowork_brief_snapshot() -> dict[str, Any]:
    """A representative frozen PRO Intake brief for the QA seed (`policy.cowork_brief`).

    Not computed from a live source pack — the QA validates the frontend brief
    render + the blocking path (WS10 B1–B4), so a stable representative brief is
    sufficient and keeps the QA deterministic. Its title + deliverable labels are
    the values the render assertion looks for (self-chosen, not provisional copy).
    """
    return {
        "project": "Bowers Research Office",
        "title": "PRO Intake & Kickoff Email",
        "objective": "Prepare a first internal kickoff note from the intake materials.",
        "deliverables": [
            {
                "key": "proposal_summary",
                "label": "Proposal summary",
                "done": False,
            },
            {
                "key": "kickoff_email",
                "label": "Kickoff email",
                "done": False,
            },
        ],
    }


def _brief_deliverable_labels(brief: dict[str, Any]) -> list[str]:
    deliverables = brief.get("deliverables", [])
    return [str(item["label"]) for item in deliverables if isinstance(item, dict) and item.get("label")]


def _brief_deliverable_pairs(brief: dict[str, Any]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in brief.get("deliverables", []):
        if not isinstance(item, dict):
            continue
        key = item.get("key")
        label = item.get("label")
        if isinstance(key, str) and key and isinstance(label, str) and label:
            pairs.append((key, label))
    return pairs


def _deliverable_artifact_title(deliverable_key: str, label: str) -> str:
    return {
        "proposal_summary": "proposal_summary.json",
        "kickoff_email": "kickoff_email.md",
    }.get(deliverable_key, label)


def _preflight_ack_event() -> dict[str, Any]:
    """The preflight acknowledgement event to seed for a QA cowork session.

    ``get_session`` derives ``policy.preflight_acknowledged`` from the presence of
    a ``candidate_preflight_acknowledged`` EVENT (``sessions.py`` /
    ``assessment_preflight.has_candidate_preflight_acknowledgement``), overwriting any
    seeded policy flag — so the surface only renders past the preflight gate once
    this event exists. Seeded via ``session_repository.append_events`` so the A1
    envelope stamps it, matching what the endpoint reads.
    """
    return {
        "event_type": "candidate_preflight_acknowledged",
        "payload": {
            "acknowledged_items": [
                "task_expectations",
                "ai_policy",
                "consent",
                "data_use",
                "feedback_visibility",
            ],
            "checklist_items": ["I've read the overview and I'm ready to begin."],
            "surface": "cowork_workspace",
        },
    }


def _seed_cowork_session(*, tenant_id: str, candidate_id: str, brief: dict[str, Any]) -> str:
    """Seed a candidate-workspace (cowork) session with a frozen brief for the QA.

    The frozen brief is written into ``policy.cowork_brief`` and the preflight
    transition appends the candidate intent plus the server-owned start so the
    surface renders past preflight with a durable timer boundary.
    """
    deliverable_pairs = _brief_deliverable_pairs(brief)
    deliverable_keys = [key for key, _ in deliverable_pairs]
    case = CaseSpec(
        tenant_id=tenant_id,
        title=str(brief["title"]),
        scenario=str(brief["objective"]),
        allowed_tools=["python_workspace", "editor_workspace"],
        status="approved",
    )
    rubric = Rubric(
        dimensions=[
            RubricDimension(
                key="delegation",
                anchor="Uses the AI Assistant while retaining approval control.",
                evidence_signals=["workspace_message_appended", "changeset_applied"],
                score_bands={
                    "1": "Does not review prepared Change Sets.",
                    "3": "Reviews prepared Change Sets.",
                    "5": "Uses discussion and evidence before deciding.",
                },
            ),
        ],
        version="candidate-workspace-inline-qa",
    )
    task_family = TaskFamily(
        case_id=case.id,
        rubric_id=rubric.id,
        variants=[
            TaskVariant(
                prompt=str(brief["objective"]),
                deliverables=deliverable_keys,
                estimated_minutes=30,
            )
        ],
        status="published",
        template_lifecycle_status="published",
        version=1,
        # A flow config with no scoring protocol, as before: the QA session never reaches the steps scorer, which
        # needs a scoring binding; a score job for it fails scoring_protocol_retired:unset before any model call.
        flow_config=TaskFamilyFlowConfig(),
    )
    task_family, pack = persist_single_attempt_instrument_pack(
        task_family=task_family,
        tenant_id=tenant_id,
        title=case.title,
        approved_by="system:candidate_workspace_inline_qa",
    )
    deliverable_materials = []
    for deliverable_key, label in deliverable_pairs:
        artifact_title = _deliverable_artifact_title(deliverable_key, label)
        deliverable_materials.append(
            SourcePackMaterial(
                id=deliverable_key,
                title=artifact_title,
                content=(
                    "{}"
                    if artifact_title.lower().endswith(".json")
                    else f"Draft {label}."
                ),
                metadata={
                    "candidate_visible": True,
                    "path": artifact_title,
                    "artifact_type": artifact_title.rsplit(".", 1)[-1].lower()
                    if "." in artifact_title
                    else "md",
                    "deliverable": deliverable_key,
                    "deliverable_label": label,
                    "ai_draft": True,
                },
            )
        )
    pack = pack.model_copy(
        update={
            "materials": [
                SourcePackMaterial(
                    id="source_intake",
                    title="intake_notes.md",
                    content="Use this synthetic intake note to prepare the kickoff outputs.",
                    metadata={
                        "candidate_visible": True,
                        "path": "sources/intake/intake_notes.md",
                        "artifact_type": "md",
                    },
                ),
                *deliverable_materials,
            ]
        }
    )
    case = case.model_copy(update={"source_pack_id": pack.id})
    source_pack_repository.save_pack(pack)
    case_repository.save_case(case)
    case_repository.save_rubric(rubric, owner_tenant_id=tenant_id)
    task_family = case_repository.save_task_family(task_family)
    session_policy = {
        "raw_content_opt_in": True,
        "workspace_runtime": CANDIDATE_WORKSPACE_RUNTIME,
        "assistant_mode": "assessment_ai_assisted",
        "direct_edit_capability_version": "1.0",
        "cowork_brief": brief,
        "time_limit_minutes": 30,
    }
    instrument_snapshot = build_instrument_snapshot(
        task_family,
        tenant_id=tenant_id,
        assistant_mode="assessment_ai_assisted",
        session_policy=session_policy,
    )
    session = Session(
        tenant_id=tenant_id,
        task_family_id=task_family.id,
        candidate_id=candidate_id,
        policy=session_policy,
        instrument_snapshot=instrument_snapshot,
        simulation_spec_id=str(instrument_snapshot["simulation_spec"]["id"]),
        simulation_spec_version=str(
            instrument_snapshot["simulation_spec"]["version"]
        ),
    )
    session_repository.save_session(session)
    seed_generated_source_pack_workspace(
        str(session.id),
        frozen_instrument_workspace_seed_plan(
            instrument_snapshot,
            tenant_id=tenant_id,
        ),
    )
    session_repository.append_candidate_preflight_events(
        session.id,
        [_preflight_ack_event()],
    )
    return str(session.id)


def _seed_retryable_assistant_failure(
    *,
    session_id: str,
    candidate_id: str,
) -> dict[str, str]:
    request_body = (
        "What source evidence should I verify before editing the kickoff email?"
    )
    request_message = workspace_service.append_message(
        session_id=session_id,
        role="candidate",
        body=request_body,
        created_by_actor="candidate",
        metadata={"interaction_type": "ask"},
    )
    request_message_id = str(request_message["message_id"])
    assistant_turn_id = f"live-qa-failed-{request_message_id}"
    base_payload = {
        "actor_type": "ai_assistant",
        "assistant_turn_id": assistant_turn_id,
        "request_message_id": request_message_id,
    }
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {**base_payload, "candidate_id": candidate_id},
            },
            {
                "event_type": "assistant_turn_failed",
                "payload": {
                    **base_payload,
                    "error_code": "assistant_turn_provider_unavailable",
                },
            },
        ],
        producer="assistant",
    )
    return {
        "request_message_id": request_message_id,
        "request_body": request_body,
        "assistant_turn_id": assistant_turn_id,
    }


def _origin_revision(artifact: dict[str, Any]) -> dict[str, Any]:
    revision = artifact["latest_revision"]
    while revision["revision_number"] != 1:
        revision = workspace_service.get_revision(revision["parent_revision_id"])
    return revision


def _prepare_selection_artifacts(session_id: str) -> dict[str, Any]:
    """Create deterministic, changed Output choices plus one nonselectable rail item."""
    slots: dict[str, list[dict[str, Any]]] = {}
    for artifact in workspace_service.list_artifacts(session_id):
        if artifact.get("status") != "active":
            continue
        origin = _origin_revision(artifact)
        material_id = origin["metadata"].get("material_id")
        if material_id not in {"proposal_summary", "kickoff_email"}:
            continue
        revised = workspace_service.append_revision(
            artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision_id"],
            content=f"Candidate revised {artifact['title']} for live QA.",
            created_by_actor="candidate",
            metadata={"source": "candidate_workspace_inline_live_qa"},
        )
        slots.setdefault(str(material_id), []).append(revised)

    summary = slots["proposal_summary"][0]
    summary_origin = _origin_revision(summary)
    alternative = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type=summary["artifact_type"],
        title="proposal_summary_alternative.json",
        content=summary_origin["content"],
        created_by_actor="candidate",
        metadata=summary_origin["metadata"],
    )
    alternative = workspace_service.append_revision(
        artifact_id=alternative["artifact_id"],
        base_revision_id=alternative["latest_revision_id"],
        content="Candidate revised alternative proposal summary for live QA.",
        created_by_actor="candidate",
        metadata={"source": "candidate_workspace_inline_live_qa"},
    )
    slots["proposal_summary"].append(alternative)
    generated_evidence = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="generated_evidence",
        title="qa_evidence.json",
        content={"verified": True},
        created_by_actor="assistant",
        metadata={"path": "outputs/qa_evidence.json"},
        status="generated_evidence",
    )
    viewer_artifacts = {
        "markdown": workspace_service.create_artifact(
            session_id=session_id,
            artifact_type="md",
            title="viewer_guide.md",
            content=(
                "# File viewer QA\n\n"
                "- Conversation stays visible\n"
                "- Files stay read-only\n\n"
                "| File | State |\n| --- | --- |\n| Markdown | Rendered |\n\n"
                "```ts\nconst viewerReady = true\n```\n"
                "<script>window.viewerUnsafe = true</script>"
            ),
            created_by_actor="system",
            metadata={
                "path": "sources/viewer/viewer_guide.md",
                "content_mode": "full",
            },
            status="source",
        ),
        "csv": workspace_service.create_artifact(
            session_id=session_id,
            artifact_type="csv",
            title="viewer_data.csv",
            content=(
                "owner,status,deadline,reviewer,source,notes,verification\n"
                'Finance,Ready,2026-09-12,Operations,Intake,"Reviewed, matched",Complete\n'
                "Compliance,Pending,2026-09-15,Legal,Policy,Needs follow-up,Open"
            ),
            created_by_actor="system",
            metadata={
                "path": "sources/viewer/viewer_data.csv",
                "content_mode": "full",
            },
            status="source",
        ),
        "text": workspace_service.create_artifact(
            session_id=session_id,
            artifact_type="txt",
            title="viewer_notes.txt",
            content="CHECKLIST\n    preserve indentation\nline three",
            created_by_actor="system",
            metadata={
                "path": "sources/viewer/viewer_notes.txt",
                "content_mode": "full",
            },
            status="source",
        ),
        "html": workspace_service.create_artifact(
            session_id=session_id,
            artifact_type="html",
            title="viewer_report.html",
            content=(
                "<style>body{font-family:sans-serif;color:#1f2937}</style>"
                "<h1>Sandboxed HTML preview</h1>"
                "<script>window.parent.document.body.dataset.unsafe='true'</script>"
            ),
            created_by_actor="system",
            metadata={
                "path": "sources/viewer/viewer_report.html",
                "content_mode": "full",
            },
            status="source",
        ),
    }
    return {
        "slots": slots,
        "generated_evidence": generated_evidence,
        "viewer_artifacts": viewer_artifacts,
    }
