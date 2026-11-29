from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

from app.schemas.cases import (
    CaseSpec,
)
from app.schemas.simulation import (
    SimulationAssistantPolicy,
    SimulationDeliverableSpec,
    SimulationMaterialSpec,
    SimulationRubricEvidenceMap,
    SimulationSpecV1,
    SimulationStageSpec,
    SimulationWorkspaceBinding,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.services.case_blueprints import TEMPLATE_INDEX
from app.services.platform_templates import DETAILS_BY_TEMPLATE_ID


ASSESSMENT_CORE_TASK_TEMPLATE_ID = "tpl_assessment_core_task"
ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID = "tpl_assessment_survey_signal_v1"
ASSESSMENT_SURVEY_SIGNAL_ATTEMPT_2_TEMPLATE_ID = "tpl_assessment_survey_signal_v1_attempt_2"
ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_IDS = (
    ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID,
    ASSESSMENT_SURVEY_SIGNAL_ATTEMPT_2_TEMPLATE_ID,
)


def known_assessment_template_ids() -> set[str]:
    from app.services.source_packs import SYNTHETIC_MOCK_BUILDERS

    return {ASSESSMENT_CORE_TASK_TEMPLATE_ID, *ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_IDS,
        *TEMPLATE_INDEX, *DETAILS_BY_TEMPLATE_ID, *SYNTHETIC_MOCK_BUILDERS}

# Candidate-visible launch context the survey case explicitly tells the analyst to
# read (06_market_launch_notes.md). It is an intentional NON-answer distractor
# source — German "Tasten kleben" translation ambiguity, OS "Sticky Keys"
# confusion, Japan setup-note timing — NOT the scoring truth. Mirrors the
# candidate-facing text preserved from the retired survey-signal fixture generator.
# Surfaced as a readable material so the candidate can actually open the file the
# brief references instead of hitting an inert card.
ASSESSMENT_SURVEY_SIGNAL_MARKET_NOTES = """# Market Launch Notes: K-Board Pro

## Product
The K-Board Pro launched in five markets over a six-week period.

## Manufacturing
- Batch A: standard stabilizer supplier.
- Batch B: new stabilizer supplier used for some ISO-layout units.
- Batch C: standard supplier resumed.
- QA spot checks passed before launch, but batch-level field data is still limited.

## Germany
- Most German units used ISO-DE layout.
- Batch B represented a larger share of German launch inventory than other markets.
- The phrase "Tasten kleben" may translate as "keys stick," but can refer to physical sticking or key-repeat behavior depending on context.

## United States and United Kingdom
- Support team received questions about operating-system Sticky Keys notifications from Windows users.
- Some customers appear to confuse the OS accessibility feature with the keyboard hardware.

## Japan
- Early units shipped before the firmware setup note was added to the quick-start guide.
- Support tickets mention setup confusion more often than physical defects.
"""

# Attempt-2 sibling case (GlidePro mouse). Same role as the keyboard notes: a
# candidate-visible NON-answer distractor source — the German "Doppelklick"
# ambiguity and US/UK ClickLock confusion are noise, not the scoring truth
# (Japan / FW-2.4 / Batch C). Mirrors candidate-facing text preserved from the
# retired Attempt-2 survey-signal fixture generator.
ASSESSMENT_SURVEY_SIGNAL_ATTEMPT_2_MARKET_NOTES = """# Market Launch Notes: GlidePro

## Product
The GlidePro wireless mouse launched in five markets over a six-week period.

## Manufacturing
- Batch A: standard main-button switch supplier.
- Batch B: standard supplier, second production window.
- Batch C: new switch supplier used for some FW-2.4 units.
- QA spot checks passed before launch, but batch-level field data is still limited.

## Japan
- Most Japanese units shipped with firmware FW-2.4.
- Batch C represented a larger share of Japanese launch inventory than other markets.

## Germany
- The phrase "Doppelklick klemmt" may translate as "double-click sticks," but can refer to hardware button chatter or click-speed settings depending on context.
- Support team received many questions from German Windows users about double-click-speed and ClickLock pointer settings.

## United States and United Kingdom
- Support team received questions about Windows double-click-speed and ClickLock pointer settings.
- Some customers appear to confuse the OS pointer settings with the mouse hardware.
"""

_SURVEY_SIGNAL_MARKET_NOTES_BY_TEMPLATE = {
    ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID: ASSESSMENT_SURVEY_SIGNAL_MARKET_NOTES,
    ASSESSMENT_SURVEY_SIGNAL_ATTEMPT_2_TEMPLATE_ID: ASSESSMENT_SURVEY_SIGNAL_ATTEMPT_2_MARKET_NOTES,
}


# Generated candidate docs (questionnaire PDF + comms templates) are preserved in
# the committed runtime fixture trees after the fixture builder's WS12 retirement,
# so they are read from disk rather than mirrored as constants. A missing file
# raises loudly as an incomplete runtime fixture.
_DEMO_RUNTIME_FIXTURES_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "demo_runtime"


@lru_cache(maxsize=2)
def _survey_signal_fixture_docs(template_id: str) -> dict[str, str]:
    docs_root = _DEMO_RUNTIME_FIXTURES_ROOT / template_id / "docs"
    pdf_bytes = (docs_root / "08_survey_questionnaire.pdf").read_bytes()
    return {
        "08_survey_questionnaire.pdf": "data:application/pdf;base64,"
        + base64.b64encode(pdf_bytes).decode("ascii"),
        "09_exec_memo_template.md": (docs_root / "09_exec_memo_template.md").read_text(
            encoding="utf-8"
        ),
        "10_customer_update_template.md": (
            docs_root / "10_customer_update_template.md"
        ).read_text(encoding="utf-8"),
    }


def _survey_signal_doc_materials(template_id: str) -> list[SimulationMaterialSpec]:
    """Readable document materials for the survey case the brief references."""
    docs = _survey_signal_fixture_docs(template_id)
    return [
        SimulationMaterialSpec(
            id="market_launch_notes",
            material_type="markdown",
            title="06_market_launch_notes.md",
            source_ref="06_market_launch_notes.md",
            content=_SURVEY_SIGNAL_MARKET_NOTES_BY_TEMPLATE[template_id],
            metadata={"approved": True},
        ),
        SimulationMaterialSpec(
            id="survey_questionnaire",
            material_type="pdf",
            title="08_survey_questionnaire.pdf",
            source_ref="08_survey_questionnaire.pdf",
            content=docs["08_survey_questionnaire.pdf"],
            metadata={"approved": True},
        ),
        SimulationMaterialSpec(
            id="exec_memo_template",
            material_type="markdown",
            title="09_exec_memo_template.md",
            source_ref="09_exec_memo_template.md",
            content=docs["09_exec_memo_template.md"],
            metadata={"approved": True},
        ),
        SimulationMaterialSpec(
            id="customer_update_template",
            material_type="markdown",
            title="10_customer_update_template.md",
            source_ref="10_customer_update_template.md",
            content=docs["10_customer_update_template.md"],
            metadata={"approved": True},
        ),
    ]

ASSESSMENT_STAGE_SPECS: tuple[SimulationStageSpec, ...] = (
    SimulationStageSpec(
        id="stage_clarification",
        title="Clarification",
        instructions="Frame the weekly-growth request before analysis.",
        time_limit_minutes=6,
        expected_events=["materials_viewed"],
        deliverable_refs=["clarification_log"],
    ),
    SimulationStageSpec(
        id="stage_initial_plan",
        title="Initial plan",
        instructions="Plan the analysis and identify the decision boundary.",
        time_limit_minutes=6,
        expected_events=[],
        deliverable_refs=["initial_plan"],
    ),
    SimulationStageSpec(
        id="stage_data_triage",
        title="Data triage / QA",
        instructions="Inspect the snapshot, find data-quality issues, and escalate before continuing.",
        time_limit_minutes=10,
        expected_events=["sql_query_run", "verification_step_completed"],
        deliverable_refs=["issue_escalation_note"],
    ),
    SimulationStageSpec(
        id="stage_analysis",
        title="Analysis & interpretation",
        instructions="Analyze corrected evidence and avoid overclaiming.",
        time_limit_minutes=12,
        expected_events=["sql_query_run", "dashboard_action"],
        deliverable_refs=["analysis_summary"],
    ),
    SimulationStageSpec(
        id="stage_ai_checkpoint",
        title="AI collaboration checkpoint",
        instructions="Use AI only for bounded support and verify before reuse.",
        time_limit_minutes=6,
        expected_events=["copilot_invoked", "copilot_output_edited", "verification_step_completed"],
        deliverable_refs=["verified_ai_notes"],
    ),
    SimulationStageSpec(
        id="stage_supervisor_sync",
        title="Supervisor sync",
        instructions="Update the supervisor with knowns, unknowns, and next steps.",
        time_limit_minutes=5,
        expected_events=["assistant_message"],
        deliverable_refs=["supervisor_update"],
    ),
    SimulationStageSpec(
        id="stage_pivot",
        title="Midstream pivot",
        instructions="Adapt the work when leadership pivots toward new-user conversion quality.",
        time_limit_minutes=5,
        expected_events=["dashboard_action"],
        deliverable_refs=["replan_note"],
    ),
    SimulationStageSpec(
        id="stage_exec_communication",
        title="Executive communication",
        instructions="Submit a concise decision-ready memo.",
        time_limit_minutes=10,
        expected_events=["session_submitted"],
        deliverable_refs=["executive_memo"],
    ),
)

# Survey-signal stage ids are fixed here so the served simulation spec, assistant
# stage-id validation, and event attribution share one namespace.
#
# The assessment is ONE general task: stages remain internal structure (event/stage
# attribution, assistant context), so titles are neutral work-pattern names and the
# instructions stay empty — no per-stage analytic hints. The candidate must structure
# the work themselves from the brief and the files.
ASSESSMENT_SURVEY_SIGNAL_STAGE_SPECS: tuple[SimulationStageSpec, ...] = (
    SimulationStageSpec(
        id="survey_plan",
        title="Plan",
        time_limit_minutes=5,
        expected_events=["ai_prompt_sent"],
        deliverable_refs=["qa_first_plan"],
    ),
    SimulationStageSpec(
        id="survey_prepare",
        title="Prepare",
        time_limit_minutes=12,
        expected_events=["sql_query_run", "verification_step_completed"],
        deliverable_refs=["source_qa_notes"],
    ),
    SimulationStageSpec(
        id="survey_quant",
        title="Implement — Analysis",
        time_limit_minutes=18,
        expected_events=["sql_query_run", "python_code_run"],
        deliverable_refs=["cleaned_metric_summary"],
    ),
    SimulationStageSpec(
        id="survey_qual",
        title="Implement — Comments",
        time_limit_minutes=10,
        expected_events=["ai_prompt_sent", "assistant_message"],
        deliverable_refs=["theme_coding_summary"],
    ),
    SimulationStageSpec(
        id="survey_stakeholder_pressure",
        title="Iterate",
        time_limit_minutes=5,
        expected_events=["dashboard_action"],
        deliverable_refs=["recommendation_replan"],
    ),
    SimulationStageSpec(
        id="survey_deliver",
        title="Deliver",
        time_limit_minutes=10,
        expected_events=["session_submitted"],
        deliverable_refs=["leadership_brief"],
    ),
)

ASSESSMENT_DELIVERABLES: tuple[SimulationDeliverableSpec, ...] = (
    SimulationDeliverableSpec(id="clarification_log", type="clarification_log", title="Clarification log", stage_id="stage_clarification"),
    SimulationDeliverableSpec(id="initial_plan", type="initial_plan", title="Initial plan", stage_id="stage_initial_plan"),
    SimulationDeliverableSpec(id="issue_escalation_note", type="issue_escalation_note", title="Issue escalation note", stage_id="stage_data_triage"),
    SimulationDeliverableSpec(id="analysis_summary", type="analysis_summary", title="Analysis summary", stage_id="stage_analysis"),
    SimulationDeliverableSpec(id="verified_ai_notes", type="verified_ai_notes", title="Verified AI notes", stage_id="stage_ai_checkpoint"),
    SimulationDeliverableSpec(id="supervisor_update", type="supervisor_update", title="Supervisor update", stage_id="stage_supervisor_sync"),
    SimulationDeliverableSpec(id="replan_note", type="replan_note", title="Replan note", stage_id="stage_pivot"),
    SimulationDeliverableSpec(id="executive_memo", type="executive_memo", title="Executive memo", stage_id="stage_exec_communication"),
)

DIMENSION_EVENT_REFS: dict[str, list[str]] = {
    "task_framing": ["materials_viewed"],
    "analytical_judgment": ["sql_query_run", "dashboard_action", "session_submitted"],
    "data_hygiene": ["sql_query_run", "verification_step_completed"],
    "human_ai_collaboration": ["ai_prompt_sent", "assistant_message", "sql_query_run", "python_code_run"],
    "collaboration_escalation": ["assistant_message"],
    "adaptability_under_pivot": ["dashboard_action"],
    "executive_communication": ["session_submitted"],
    "html_work_surface_completion": ["html_surface_loaded", "html_surface_event", "html_surface_submitted"],
}

WORKSPACE_RENDERERS: dict[str, str] = {
    "data": "materials",
    "sql": "native_sql_workspace",
    "python": "native_analysis_workspace",
    "dashboard": "native_dashboard_workspace",
    "spreadsheet": "native_spreadsheet_workspace",
    "bi": "native_bi_workspace",
    "slides": "native_slides_workspace",
    "oral": "native_oral_workspace",
    "html": "html_activity_adapter",
    "report": "native_response_editor",
}


def _template_id_for(case: CaseSpec, task_family: TaskFamily) -> str | None:
    if case.simulator_template_id:
        return case.simulator_template_id
    diagnostics = task_family.generation_diagnostics or {}
    template_id = diagnostics.get("template_id")
    return str(template_id).strip() if isinstance(template_id, str) and template_id.strip() else None


def _stage_id_from_title(title: str, index: int) -> str:
    normalized = "".join(char.lower() if char.isalnum() else "_" for char in title.strip())
    normalized = "_".join(part for part in normalized.split("_") if part)
    return normalized or f"stage_{index + 1}"


def _build_generic_stages(case: CaseSpec) -> list[SimulationStageSpec]:
    if not case.parts:
        return [
            SimulationStageSpec(
                id="stage_1",
                title="Core work",
                instructions=case.scenario,
                expected_events=["session_submitted"],
                deliverable_refs=case.blueprint_summary.deliverable_types,
            )
        ]
    return [
        SimulationStageSpec(
            id=_stage_id_from_title(part.title, index),
            title=part.title,
            instructions=part.description,
            time_limit_minutes=part.time_limit_minutes,
            expected_events=["session_submitted"],
            deliverable_refs=[part.deliverable_type] if part.deliverable_type else [],
        )
        for index, part in enumerate(case.parts)
    ]


def _build_deliverables(case: CaseSpec, template_id: str | None) -> list[SimulationDeliverableSpec]:
    if template_id == ASSESSMENT_CORE_TASK_TEMPLATE_ID:
        return [item.model_copy(deep=True) for item in ASSESSMENT_DELIVERABLES]
    deliverable_types = case.blueprint_summary.deliverable_types or [
        part.deliverable_type for part in case.parts if part.deliverable_type
    ]
    unique: list[str] = []
    for deliverable_type in deliverable_types:
        if deliverable_type and deliverable_type not in unique:
            unique.append(deliverable_type)
    return [
        SimulationDeliverableSpec(
            id=deliverable_type,
            type=deliverable_type,
            title=deliverable_type.replace("_", " ").title(),
            stage_id=None,
        )
        for deliverable_type in unique
    ]


def _build_workspace_bindings(case: CaseSpec, stages: list[SimulationStageSpec]) -> list[SimulationWorkspaceBinding]:
    stage_ids = [stage.id for stage in stages]
    workspace_modes = ["data", *case.blueprint_summary.workspace_modes, "report"]
    seen: set[str] = set()
    bindings: list[SimulationWorkspaceBinding] = []
    for workspace_type in workspace_modes:
        if not workspace_type or workspace_type in seen:
            continue
        seen.add(workspace_type)
        bindings.append(
            SimulationWorkspaceBinding(
                workspace_type=workspace_type,
                stage_ids=stage_ids,
                config_ref=f"workspace:{workspace_type}",
            )
        )
    return bindings


def _build_materials(case: CaseSpec) -> list[SimulationMaterialSpec]:
    materials = [
        SimulationMaterialSpec(
            id=dataset.name,
            material_type="dataset",
            title=dataset.name,
            source_ref=str(dataset.id),
            metadata={"row_count": dataset.row_count},
        )
        for dataset in case.datasets
    ]
    for index, artifact in enumerate(case.artifacts):
        title = str(artifact.get("title") or artifact.get("name") or f"Artifact {index + 1}")
        artifact_type = str(artifact.get("type") or "artifact")
        content = artifact.get("content")
        materials.append(
            SimulationMaterialSpec(
                id=str(artifact.get("source_id") or artifact.get("name") or f"artifact_{index + 1}"),
                material_type=artifact_type,
                title=title,
                source_ref=str(artifact.get("source_id") or artifact.get("name") or ""),
                content=str(content) if content else None,
                metadata={"approved": bool(artifact.get("approved") or artifact.get("approval_status") == "approved")},
            )
        )
    return materials


def _build_evidence_map(task_family: TaskFamily, deliverables: list[SimulationDeliverableSpec]) -> list[SimulationRubricEvidenceMap]:
    if task_family.rubric is None:
        from app.repositories.runtime import case_repository

        rubric = case_repository.get_rubric(task_family.rubric_id)
    else:
        rubric = task_family.rubric

    dimensions = rubric.dimensions if rubric else []
    deliverable_refs = [item.id for item in deliverables]
    return [
        SimulationRubricEvidenceMap(
            dimension_key=dimension.key,
            event_refs=DIMENSION_EVENT_REFS.get(dimension.key, ["session_submitted"]),
            deliverable_refs=deliverable_refs,
        )
        for dimension in dimensions
    ]


def _build_renderer_bindings(workspace_types: list[str]) -> dict[str, str]:
    renderer_bindings: dict[str, str] = {}
    for workspace_type in workspace_types:
        renderer = WORKSPACE_RENDERERS.get(workspace_type)
        if not renderer:
            raise ValueError(f"unsupported_workspace_renderer:{workspace_type}")
        renderer_bindings[workspace_type] = renderer
    return renderer_bindings


def build_simulation_spec(
    *,
    case: CaseSpec,
    task_family: TaskFamily,
    assistant_mode: str = "assessment",
    template_id_override: str | None = None,
) -> SimulationSpecV1:
    # The attempt-2 survey sibling shares the keyboard case/task family but
    # serves the mouse pack; only session-aware callers can resolve that
    # (policy.source_pack_variant), so they pass the runtime template id here.
    template_id = template_id_override or _template_id_for(case, task_family)
    if template_id == ASSESSMENT_CORE_TASK_TEMPLATE_ID:
        stages = [item.model_copy(deep=True) for item in ASSESSMENT_STAGE_SPECS]
    elif template_id in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_IDS:
        # Both attempts share stage ids — the FE workspace fixture and assistant
        # stage-id validation key on them (see ASSESSMENT_SURVEY_SIGNAL_STAGE_SPECS).
        stages = [item.model_copy(deep=True) for item in ASSESSMENT_SURVEY_SIGNAL_STAGE_SPECS]
    elif template_id is None:
        stages = _build_generic_stages(case)
    elif template_id in known_assessment_template_ids():
        stages = _build_generic_stages(case)
    else:
        raise ValueError(f"assessment_template_not_found:{template_id}")
    deliverables = _build_deliverables(case, template_id)
    workspace_bindings = _build_workspace_bindings(case, stages)
    workspace_types = [binding.workspace_type for binding in workspace_bindings]
    materials = _build_materials(case)
    if template_id in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_IDS:
        materials = [*materials, *_survey_signal_doc_materials(template_id)]
    return SimulationSpecV1(
        id=f"simulation:{task_family.id}",
        version=str(task_family.version),
        template_id=template_id,
        title=case.title,
        role_context={
            "title": case.title,
            "scenario": case.scenario,
            "assessment_format": case.assessment_format,
        },
        stages=stages,
        workspace_bindings=workspace_bindings,
        materials=materials,
        deliverables=deliverables,
        assistant_policy=SimulationAssistantPolicy(
            mode=assistant_mode,
            allowed_help_types=["clarify_task", "critique_plan", "suggest_checks", "explain_policy"],
            blocked_request_types=["final_answer_outsourcing", "hidden_rubric_request", "policy_bypass"],
            context_keys=["simulation_spec", "events", "deliverables", "assistant_policy"],
        ),
        rubric_evidence_map=_build_evidence_map(task_family, deliverables),
        renderer_bindings=_build_renderer_bindings(workspace_types),
    )
