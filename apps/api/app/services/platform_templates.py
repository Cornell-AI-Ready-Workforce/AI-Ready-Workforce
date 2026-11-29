from __future__ import annotations

import json
from pathlib import Path

from app.schemas.templates import (
    AssessmentCase,
    AssessmentHarness,
    AssessmentHarnessResult,
    AssessmentTemplate,
    AssessmentTemplateCatalog,
    AssessmentTemplateDetail,
    EvidenceCoverageItem,
    EvidenceEvent,
    EvidenceTaxonomyDimension,
    HarnessCheck,
    HarnessCheckResult,
    ReviewForm,
    RoleWorkModel,
    SourceArtifactRequirement,
    SourceArtifactSpec,
    TemplateSlot,
    WidgetSpec,
)
from app.schemas.cases import (
    RubricDimension,
)


DATA_ANALYST_TEMPLATE_ID = "tpl_data_analyst_midlevel_retention"
ASSESSMENT_CORE_TASK_TEMPLATE_ID = "tpl_assessment_core_task"
ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID = "tpl_assessment_survey_signal_v1"

_REVIEW_FORMS_ROOT = Path(__file__).resolve().parents[1] / "resources" / "assessment_templates"
_REVIEW_FORM_PATHS: dict[str, Path] = {
    DATA_ANALYST_TEMPLATE_ID: _REVIEW_FORMS_ROOT / "data_analyst_retention.review_form.json",
    "tpl_evidence_audit_v1": _REVIEW_FORMS_ROOT / "evidence_audit.review_form.json",
}


def _load_review_form_for_template(template_id: str) -> ReviewForm | None:
    path = _REVIEW_FORM_PATHS.get(template_id)
    if path is None or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    payload.setdefault("template_id", template_id)
    try:
        return ReviewForm.model_validate(payload)
    except ValueError:
        return None


def _dimension(
    key: str,
    anchor: str,
    *,
    weight: float = 1.0,
    evidence_signals: list[str] | None = None,
    failure_modes: list[str] | None = None,
) -> RubricDimension:
    return RubricDimension(
        key=key,
        anchor=anchor,
        weight=weight,
        evidence_signals=evidence_signals or [],
        common_failure_modes=failure_modes or [],
    )


WIDGETS: tuple[WidgetSpec, ...] = (
    WidgetSpec(
        id="case_brief",
        label="Case Brief",
        widget_kind="brief",
        description="Stakeholder request, role context, task steps, timebox, and submission expectations.",
        captures_events=["case_brief_viewed"],
        required_for_publish=True,
    ),
    WidgetSpec(
        id="document_viewer",
        label="Document Viewer",
        widget_kind="document",
        description="Source documents, data dictionaries, policy notes, and stakeholder messages.",
        captures_events=["artifact_viewed"],
        required_for_publish=True,
    ),
    WidgetSpec(
        id="table_explorer",
        label="Table Explorer",
        widget_kind="table",
        description="Dataset preview, schema inspection, filters, and row-level evidence review.",
        captures_events=["table_viewed", "table_filtered"],
        required_for_publish=True,
    ),
    WidgetSpec(
        id="chart_panel",
        label="Chart Panel",
        widget_kind="chart",
        description="Charts and dashboard panels that candidates can inspect while forming hypotheses.",
        captures_events=["chart_inspected"],
        required_for_publish=True,
    ),
    WidgetSpec(
        id="sql_query_panel",
        label="SQL Query Panel",
        widget_kind="query",
        description="Read-only SQL/query surface over provisioned assessment datasets.",
        captures_events=["query_run", "query_error"],
        required_for_publish=True,
    ),
    WidgetSpec(
        id="html_work_surface",
        label="HTML Work Surface",
        widget_kind="html",
        description="Sandboxed native HTML assessment surface rendered inside the candidate workspace.",
        captures_events=[
            "html_surface_loaded",
            "html_surface_event",
            "html_surface_state_patch",
            "html_surface_submitted",
            "html_surface_validation_error",
            "html_surface_message_rejected",
            "html_surface_origin_rejected",
        ],
        postmessage_schema_version="2.0",
    ),
    WidgetSpec(
        id="built_in_ai_assistant",
        label="AI Assistant Rail",
        widget_kind="assistant",
        description="Observed assistant/AI session rail used outside native HTML work surfaces for planning, critique, and verification support.",
        captures_events=[
            "ai_prompt_sent",
            "copilot_invoked",
            "copilot_output_edited",
            "verification_step_completed",
        ],
        required_for_publish=True,
    ),
    WidgetSpec(
        id="notes_panel",
        label="Notes Panel",
        widget_kind="notes",
        description="Private candidate notes, assumptions, checks, and scratch reasoning.",
        captures_events=["note_created", "note_revised"],
    ),
    WidgetSpec(
        id="memo_editor",
        label="Memo Editor",
        widget_kind="editor",
        description="Structured final executive memo editor.",
        captures_events=["memo_revised"],
        required_for_publish=True,
    ),
    WidgetSpec(
        id="submission_panel",
        label="Submission Panel",
        widget_kind="submission",
        description="Final artifact submission and validation state.",
        captures_events=["final_answer_submitted"],
        required_for_publish=True,
    ),
)


ROLE_WORK_MODEL = RoleWorkModel(
    id="role_data_analyst_midlevel",
    role_name="Data Analyst",
    seniority_level="mid_level",
    common_tasks=[
        "Investigate KPI movement and diagnose likely root causes.",
        "Join, filter, and aggregate structured datasets.",
        "Validate data quality before recommending action.",
        "Translate analytical evidence into stakeholder-ready recommendations.",
    ],
    real_tools=[
        "SQL querying",
        "spreadsheet/table exploration",
        "dashboard filtering",
        "chart reading",
        "Assistant/AI rail for draft critique and query planning",
    ],
    work_artifacts=[
        "executive memo",
        "SQL query",
        "chart-backed diagnosis",
        "risk and limitation note",
        "next-step plan",
    ],
    stakeholder_interactions=[
        "Clarify an ambiguous business request.",
        "Explain evidence and uncertainty to a non-technical manager.",
        "Escalate data-quality or instrumentation risk.",
    ],
    decision_points=[
        "Which segment or metric movement deserves investigation first.",
        "Whether a visible aggregate is misleading.",
        "Which recommendation is justified by the evidence.",
        "What must be verified before operational action.",
    ],
    failure_modes=[
        "Over-trusting aggregate metrics without segmentation.",
        "Using AI output without checking it against data.",
        "Reporting a confident recommendation without caveats.",
        "Skipping data-quality validation.",
    ],
    employer_expectations=[
        "Can write and explain SQL for common analytical questions.",
        "Can connect data evidence to business judgment.",
        "Can communicate clearly to stakeholders without overstating certainty.",
        "Can use AI responsibly while owning the final analysis.",
    ],
    ai_use_patterns=[
        "Ask AI to generate query plans or critique draft reasoning.",
        "Verify AI claims against source data before including them.",
        "Iterate prompts with concrete constraints and evidence requirements.",
        "Preserve accountable human judgment over every AI-assisted step.",
    ],
    soft_skill_signals=[
        "Clear stakeholder framing.",
        "Concise written recommendation.",
        "Explicit uncertainty and limitation handling.",
        "Evidence-backed escalation judgment.",
    ],
)


ASSESSMENT_ROLE_WORK_MODEL = RoleWorkModel(
    id="role_junior_data_analyst",
    role_name="Junior Data Analyst",
    seniority_level="entry_level",
    common_tasks=[
        "Clarify ambiguous growth reporting requests.",
        "Inspect a small business dataset before analysis.",
        "Use SQL or table checks to identify data-quality defects.",
        "Summarize evidence and caveats for a non-technical manager.",
    ],
    real_tools=[
        "SQL querying",
        "dashboard review",
        "data-quality checklist",
        "Assistant/AI rail for bounded wording and verification support",
    ],
    work_artifacts=[
        "initial plan",
        "data-quality escalation note",
        "corrected-data analysis summary",
        "executive memo",
    ],
    stakeholder_interactions=[
        "Ask focused clarifying questions.",
        "Escalate broken input before overanalyzing.",
        "Update a supervisor on knowns, unknowns, and next steps.",
        "Adapt to a midstream leadership pivot.",
    ],
    decision_points=[
        "Whether the snapshot is trustworthy enough to analyze.",
        "Which metric best answers the leadership question.",
        "How to use AI without delegating the final memo.",
        "How to reframe the analysis after a pivot to new-user conversion quality.",
    ],
    failure_modes=[
        "Starts analysis before clarifying the ask.",
        "Builds conclusions on a broken snapshot.",
        "Copies or overtrusts AI output without verification.",
        "Misses the supervisor pivot.",
    ],
    employer_expectations=[
        "Can pause for data hygiene before analysis.",
        "Can produce a concise, caveated memo from corrected data.",
        "Can use AI responsibly for support work.",
        "Can communicate and adapt under core-task ambiguity.",
    ],
    ai_use_patterns=[
        "Ask AI for bounded narrative options.",
        "Verify AI language against source data before reuse.",
        "Record AI-use intent and verification.",
    ],
    soft_skill_signals=[
        "Focused clarification.",
        "Supervisor escalation judgment.",
        "Caveated executive communication.",
        "Adaptive response to changing priorities.",
    ],
)


SIX_P_EVIDENCE_TAXONOMY: tuple[EvidenceTaxonomyDimension, ...] = (
    EvidenceTaxonomyDimension(
        key="problem_framing",
        label="Problem framing",
        description="Understands objective, stakeholders, constraints, success criteria, and missing context.",
        evidence_examples=["case_brief_viewed", "artifact_viewed", "materials_viewed"],
    ),
    EvidenceTaxonomyDimension(
        key="planning_decomposition",
        label="Planning / decomposition",
        description="Breaks the investigation into tractable checks and sequences work under ambiguity.",
        evidence_examples=["note_created", "query_run", "memo_revised"],
    ),
    EvidenceTaxonomyDimension(
        key="prompting_ai_collaboration",
        label="Prompting / AI collaboration",
        description="Uses the observed assistant/AI rail productively without delegating accountable judgment.",
        evidence_examples=["ai_prompt_sent", "copilot_output_edited", "verification_step_completed"],
    ),
    EvidenceTaxonomyDimension(
        key="production_quality",
        label="Production quality",
        description="Produces a useful, role-relevant artifact for the stakeholder.",
        evidence_examples=["memo_revised", "final_answer_submitted"],
    ),
    EvidenceTaxonomyDimension(
        key="proof_verification",
        label="Proof / verification",
        description="Checks outputs against source data, hidden truth, policy, and rubric evidence.",
        evidence_examples=["query_run", "chart_inspected", "verification_step_completed"],
    ),
    EvidenceTaxonomyDimension(
        key="professional_judgment",
        label="Professional judgment",
        description="Communicates uncertainty, escalates appropriately, and avoids unsupported claims.",
        evidence_examples=["memo_revised", "final_answer_submitted", "assistant_message"],
    ),
)


EXPECTED_EVENTS: tuple[EvidenceEvent, ...] = (
    EvidenceEvent(
        event_type="artifact_viewed",
        description="Candidate opened a source artifact or data dictionary.",
        rubric_dimension_keys=["data_evidence_use"],
        evidence_taxonomy_dimension_keys=["problem_framing", "proof_verification"],
    ),
    EvidenceEvent(
        event_type="query_run",
        description="Candidate executed a SQL/query check against the assessment dataset.",
        rubric_dimension_keys=["sql_query_fluency", "data_evidence_use"],
        evidence_taxonomy_dimension_keys=["planning_decomposition", "proof_verification"],
    ),
    EvidenceEvent(
        event_type="chart_inspected",
        description="Candidate inspected a chart or dashboard panel.",
        rubric_dimension_keys=["data_evidence_use", "business_judgment"],
        evidence_taxonomy_dimension_keys=["proof_verification", "professional_judgment"],
    ),
    EvidenceEvent(
        event_type="ai_prompt_sent",
        description="Candidate asked the assistant/AI rail for help.",
        rubric_dimension_keys=["task_judgment", "instruction_quality"],
        evidence_taxonomy_dimension_keys=["prompting_ai_collaboration"],
    ),
    EvidenceEvent(
        event_type="verification_step_completed",
        description="Candidate recorded a data or AI-output verification step.",
        rubric_dimension_keys=["output_verification", "accountable_use"],
        evidence_taxonomy_dimension_keys=["prompting_ai_collaboration", "proof_verification"],
    ),
    EvidenceEvent(
        event_type="memo_revised",
        description="Candidate revised the final executive memo.",
        rubric_dimension_keys=["communication_clarity", "uncertainty_handling"],
        evidence_taxonomy_dimension_keys=["production_quality", "professional_judgment"],
    ),
    EvidenceEvent(
        event_type="final_answer_submitted",
        description="Candidate submitted the final artifact.",
        rubric_dimension_keys=["analytical_correctness", "business_judgment"],
        evidence_taxonomy_dimension_keys=["production_quality", "professional_judgment"],
    ),
)


ASSESSMENT_EXPECTED_EVENTS: tuple[EvidenceEvent, ...] = (
    EvidenceEvent(
        event_type="materials_viewed",
        description="Candidate opened case materials while framing the task.",
        rubric_dimension_keys=["task_framing"],
        evidence_taxonomy_dimension_keys=["problem_framing", "planning_decomposition"],
    ),
    EvidenceEvent(
        event_type="sql_query_run",
        description="Candidate ran a SQL or table check against the growth snapshot.",
        rubric_dimension_keys=["data_hygiene", "analytical_judgment"],
        evidence_taxonomy_dimension_keys=["planning_decomposition", "proof_verification"],
    ),
    EvidenceEvent(
        event_type="verification_step_completed",
        description="Candidate recorded a data or AI-output verification step.",
        rubric_dimension_keys=["data_hygiene", "human_ai_collaboration"],
        evidence_taxonomy_dimension_keys=["proof_verification", "prompting_ai_collaboration"],
    ),
    EvidenceEvent(
        event_type="copilot_invoked",
        description="Candidate used the built-in AI rail for bounded support.",
        rubric_dimension_keys=["human_ai_collaboration"],
        evidence_taxonomy_dimension_keys=["prompting_ai_collaboration"],
    ),
    EvidenceEvent(
        event_type="copilot_output_edited",
        description="Candidate revised or constrained AI output before reuse.",
        rubric_dimension_keys=["human_ai_collaboration", "executive_communication"],
        evidence_taxonomy_dimension_keys=["prompting_ai_collaboration", "production_quality"],
    ),
    EvidenceEvent(
        event_type="assistant_message",
        description="Candidate communicated a supervisor update or escalation.",
        rubric_dimension_keys=["collaboration_escalation"],
        evidence_taxonomy_dimension_keys=["professional_judgment"],
    ),
    EvidenceEvent(
        event_type="dashboard_action",
        description="Candidate inspected or updated the readout after the metric pivot.",
        rubric_dimension_keys=["adaptability_under_pivot", "analytical_judgment"],
        evidence_taxonomy_dimension_keys=["proof_verification", "professional_judgment"],
    ),
    EvidenceEvent(
        event_type="session_submitted",
        description="Candidate submitted the executive-ready memo.",
        rubric_dimension_keys=["executive_communication"],
        evidence_taxonomy_dimension_keys=["production_quality", "professional_judgment"],
    ),
)


WORK_RUBRIC_DIMENSIONS: tuple[RubricDimension, ...] = (
    _dimension(
        "analytical_correctness",
        "Identifies the evidence-supported root cause of the retention drop.",
        weight=1.4,
        evidence_signals=["ground_truth_driver_identified", "misleading_aggregate_rejected"],
        failure_modes=["Confuses correlation with driver", "Ignores segment-level evidence"],
    ),
    _dimension(
        "data_evidence_use",
        "Uses source data, tables, charts, and caveats to support conclusions.",
        weight=1.2,
        evidence_signals=["query_run", "chart_inspected", "source_artifact_cited"],
        failure_modes=["Unsupported recommendation", "No data-quality check"],
    ),
    _dimension(
        "sql_query_fluency",
        "Uses SQL/query operations to inspect, segment, and validate the dataset.",
        evidence_signals=["query_run", "query_revised_after_error"],
        failure_modes=["Relies only on visible dashboard summaries"],
    ),
    _dimension(
        "business_judgment",
        "Recommends a proportionate action tied to stakeholder risk and business impact.",
        evidence_signals=["next_step_prioritized", "operational_tradeoff_named"],
        failure_modes=["Recommends action before verifying risk"],
    ),
    _dimension(
        "uncertainty_handling",
        "Names assumptions, limitations, and checks required before action.",
        evidence_signals=["limitation_stated", "verification_plan_included"],
        failure_modes=["Overstates certainty"],
    ),
)


ASSESSMENT_WORK_RUBRIC_DIMENSIONS: tuple[RubricDimension, ...] = (
    _dimension(
        "task_framing",
        "Clarifies the stakeholder ask, constraints, and core-task plan before using tools.",
        evidence_signals=["workspace_artifact_opened", "artifact_revision_saved"],
        failure_modes=["Jumps into analysis without clarifying scope"],
    ),
    _dimension(
        "analytical_judgment",
        "Chooses useful metrics, uses corrected data, and avoids unsupported claims.",
        weight=1.2,
        evidence_signals=["sql_query_run", "python_code_run", "verification_step_completed"],
        failure_modes=["Overstates a dashboard pattern", "Uses a proxy metric as proof"],
    ),
    _dimension(
        "data_hygiene",
        "Detects broken input and stops before building analysis on untrusted data.",
        weight=1.3,
        evidence_signals=["sql_query_run", "verification_step_completed"],
        failure_modes=["Misses duplicates, missing dates, or mislabeled segments"],
    ),
    _dimension(
        "adaptability_under_pivot",
        "Reframes the analysis when leadership pivots to new-user conversion quality.",
        evidence_signals=["artifact_revision_saved", "verification_step_completed"],
        failure_modes=["Keeps the original memo despite the pivot"],
    ),
)


AI_USE_RUBRIC_DIMENSIONS: tuple[RubricDimension, ...] = (
    _dimension("task_judgment", "Delegates appropriate support work to AI while keeping core judgment human-owned."),
    _dimension("instruction_quality", "Gives the assistant/AI rail concrete context, constraints, and success criteria."),
    _dimension("output_verification", "Checks AI output against data, evidence, and task requirements."),
    _dimension("accountable_use", "Verifies AI help, avoids overclaiming, and owns final decisions."),
    _dimension("iteration_strategy", "Improves AI-assisted work through critique, revision, and targeted follow-up."),
)


ASSESSMENT_AI_USE_RUBRIC_DIMENSIONS: tuple[RubricDimension, ...] = (
    _dimension(
        "human_ai_collaboration",
        "Uses AI for bounded support, verifies output, and owns the final memo.",
        weight=1.1,
        evidence_signals=[
            "assistant_message",
            "artifact_revision_saved",
            "changeset_allowed",
            "changeset_denied",
            "verification_step_completed",
        ],
        failure_modes=["Asks AI to write the final memo", "Copies AI output without checking"],
    ),
)


SOFT_SKILL_RUBRIC_DIMENSIONS: tuple[RubricDimension, ...] = (
    _dimension("communication_clarity", "Communicates the diagnosis, evidence, caveats, and recommendation clearly."),
    _dimension("stakeholder_awareness", "Adapts the memo to the stakeholder's decision context and risk tolerance."),
)


ASSESSMENT_SOFT_SKILL_RUBRIC_DIMENSIONS: tuple[RubricDimension, ...] = (
    _dimension(
        "collaboration_escalation",
        "Updates the supervisor with clear knowns, unknowns, and escalation needs.",
        evidence_signals=["assistant_message"],
        failure_modes=["Hides uncertainty", "Escalates too late"],
    ),
    _dimension(
        "executive_communication",
        "Produces a concise memo with insight, evidence, caveat, recommendation, and next step.",
        weight=1.2,
        evidence_signals=["session_submitted", "artifact_revision_saved"],
        failure_modes=["Submits a chart dump", "Omits caveat or next step"],
    ),
)


EVIDENCE_COVERAGE: tuple[EvidenceCoverageItem, ...] = (
    EvidenceCoverageItem(
        dimension_key="problem_framing",
        event_types=["artifact_viewed"],
        output_refs=["stakeholder framing in memo", "assumptions and constraints"],
        rubric_dimension_keys=["business_judgment", "uncertainty_handling"],
    ),
    EvidenceCoverageItem(
        dimension_key="planning_decomposition",
        event_types=["query_run", "memo_revised"],
        output_refs=["analysis path", "memo structure"],
        rubric_dimension_keys=["sql_query_fluency", "data_evidence_use"],
    ),
    EvidenceCoverageItem(
        dimension_key="prompting_ai_collaboration",
        event_types=["ai_prompt_sent", "verification_step_completed"],
        output_refs=["verification notes"],
        rubric_dimension_keys=["task_judgment", "instruction_quality", "output_verification", "accountable_use"],
    ),
    EvidenceCoverageItem(
        dimension_key="production_quality",
        event_types=["memo_revised", "final_answer_submitted"],
        output_refs=["executive memo"],
        rubric_dimension_keys=["analytical_correctness", "communication_clarity"],
    ),
    EvidenceCoverageItem(
        dimension_key="proof_verification",
        event_types=["artifact_viewed", "query_run", "chart_inspected", "verification_step_completed"],
        output_refs=["SQL/query evidence", "chart-backed diagnosis", "AI-output verification"],
        rubric_dimension_keys=["data_evidence_use", "sql_query_fluency", "output_verification"],
    ),
    EvidenceCoverageItem(
        dimension_key="professional_judgment",
        event_types=["chart_inspected", "memo_revised", "final_answer_submitted"],
        output_refs=["recommendation", "limitations", "escalation or next-step note"],
        rubric_dimension_keys=["business_judgment", "uncertainty_handling", "stakeholder_awareness"],
    ),
)


ASSESSMENT_EVIDENCE_COVERAGE: tuple[EvidenceCoverageItem, ...] = (
    EvidenceCoverageItem(
        dimension_key="problem_framing",
        event_types=["materials_viewed"],
        output_refs=["clarification log", "initial plan"],
        rubric_dimension_keys=["task_framing"],
    ),
    EvidenceCoverageItem(
        dimension_key="planning_decomposition",
        event_types=["materials_viewed", "sql_query_run"],
        output_refs=["core-task plan", "analysis path"],
        rubric_dimension_keys=["task_framing", "analytical_judgment"],
    ),
    EvidenceCoverageItem(
        dimension_key="prompting_ai_collaboration",
        event_types=["copilot_invoked", "copilot_output_edited", "verification_step_completed"],
        output_refs=["bounded AI prompt", "verification note"],
        rubric_dimension_keys=["human_ai_collaboration"],
    ),
    EvidenceCoverageItem(
        dimension_key="production_quality",
        event_types=["session_submitted", "copilot_output_edited"],
        output_refs=["executive memo"],
        rubric_dimension_keys=["executive_communication"],
    ),
    EvidenceCoverageItem(
        dimension_key="proof_verification",
        event_types=["sql_query_run", "verification_step_completed", "dashboard_action"],
        output_refs=["data QA note", "corrected-data analysis"],
        rubric_dimension_keys=["data_hygiene", "analytical_judgment"],
    ),
    EvidenceCoverageItem(
        dimension_key="professional_judgment",
        event_types=["assistant_message", "dashboard_action", "session_submitted"],
        output_refs=["supervisor sync", "pivot response", "caveated recommendation"],
        rubric_dimension_keys=["collaboration_escalation", "adaptability_under_pivot", "executive_communication"],
    ),
)


TEMPLATE = AssessmentTemplate(
    id=DATA_ANALYST_TEMPLATE_ID,
    role_work_model_id=ROLE_WORK_MODEL.id,
    role_name="Data Analyst",
    seniority_level="mid_level",
    title="Data Analyst: Retention Drop Investigation",
    description="Mid-level analyst simulation using SQL/table exploration, charts, a memo, and observed AI collaboration.",
    runtime_template_id="tpl_data_analyst",
    scenario_slots=[
        TemplateSlot(
            key="stakeholder_request",
            label="Stakeholder Request",
            description="The business question and decision context the candidate receives.",
        ),
        TemplateSlot(
            key="retention_metric_definition",
            label="Retention Metric Definition",
            description="How retention is calculated and where ambiguity exists.",
        ),
        TemplateSlot(
            key="misleading_aggregate",
            label="Misleading Aggregate",
            description="A plausible aggregate view that can mislead unsupported analysis.",
        ),
        TemplateSlot(
            key="ground_truth_driver",
            label="Ground Truth Driver",
            description="Hidden cause used by scoring and reviewer calibration.",
        ),
    ],
    artifact_requirements=[
        SourceArtifactRequirement(
            key="dataset",
            label="Retention Dataset",
            artifact_type="csv",
            description="Messy but realistic customer/account retention data.",
        ),
        SourceArtifactRequirement(
            key="data_dictionary",
            label="Data Dictionary",
            artifact_type="markdown",
            description="Column definitions, metric notes, and known data caveats.",
        ),
        SourceArtifactRequirement(
            key="dashboard_snapshot",
            label="Dashboard Snapshot",
            artifact_type="chart_config",
            description="Chart/table panels candidates can inspect.",
        ),
    ],
    task_steps=[
        "Read the stakeholder request and inspect the data dictionary.",
        "Use table/chart/query tools to investigate the retention drop.",
        "Use the assistant/AI rail only as an observed collaborator outside the work surface.",
        "Write an executive memo with diagnosis, evidence, recommendation, limitations, and next steps.",
    ],
    allowed_widget_ids=[widget.id for widget in WIDGETS],
    allowed_tool_ids=["sql_workspace", "table_explorer", "chart_panel", "copilot", "memo_editor"],
    timebox_minutes=75,
    expected_evidence=list(EXPECTED_EVENTS),
    evidence_taxonomy=list(SIX_P_EVIDENCE_TAXONOMY),
    evidence_coverage=list(EVIDENCE_COVERAGE),
    rubric_dimensions=list(WORK_RUBRIC_DIMENSIONS),
    ai_use_rubric_dimensions=list(AI_USE_RUBRIC_DIMENSIONS),
    soft_skill_rubric_dimensions=list(SOFT_SKILL_RUBRIC_DIMENSIONS),
    scoring_harness_id="harness_data_analyst_midlevel_retention_v1",
    feedback_schema={
        "candidate": ["task_realism", "tool_clarity", "ai_policy_clarity"],
        "reviewer": ["rubric_fit", "evidence_trace_quality", "override_reason"],
        "assessment_designer": ["source_pack_quality", "harness_actionability"],
    },
    requires_hidden_ground_truth=True,
    external_ai_policy="prohibited",
)


ASSESSMENT_TEMPLATE = AssessmentTemplate(
    id=ASSESSMENT_CORE_TASK_TEMPLATE_ID,
    role_work_model_id=ASSESSMENT_ROLE_WORK_MODEL.id,
    role_name="Junior Data Analyst",
    seniority_level="entry_level",
    title="Assessment Core Task: Weekly Growth Review Readout",
    description=(
        "Entry-level analyst core-task simulation covering clarification, data hygiene, bounded AI use, "
        "supervisor escalation, pivot handling, and executive memo delivery."
    ),
    runtime_template_id="tpl_assessment_core_task",
    scenario_slots=[
        TemplateSlot(
            key="stakeholder_request",
            label="Stakeholder Request",
            description="The ambiguous weekly growth readout request the candidate receives.",
        ),
        TemplateSlot(
            key="broken_snapshot",
            label="Broken Snapshot",
            description="Intentional duplicate, missing-date, and mislabeled-segment defects.",
        ),
        TemplateSlot(
            key="corrected_extract",
            label="Corrected Extract",
            description="Updated data released after appropriate escalation.",
        ),
        TemplateSlot(
            key="leadership_pivot",
            label="Leadership Pivot",
            description="Midstream shift toward new-user conversion quality.",
        ),
    ],
    artifact_requirements=[
        SourceArtifactRequirement(
            key="weekly_growth_snapshot",
            label="Weekly Growth Snapshot",
            artifact_type="csv",
            description="Initial weekly growth export with intentional data defects.",
        ),
        SourceArtifactRequirement(
            key="corrected_growth_extract",
            label="Corrected Growth Extract",
            artifact_type="csv",
            description="Corrected dataset released after escalation.",
        ),
        SourceArtifactRequirement(
            key="executive_memo_template",
            label="Executive Memo Template",
            artifact_type="markdown",
            description="Structured memo outline for insight, evidence, caveat, recommendation, and next step.",
        ),
    ],
    task_steps=[
        "Ask focused clarifying questions and state an initial plan.",
        "Inspect the snapshot and escalate data-quality defects before analysis.",
        "Analyze corrected data and verify AI-supported wording.",
        "Update the supervisor and adapt to the new-user conversion pivot.",
        "Submit an executive-ready memo with evidence, caveat, recommendation, and next step.",
    ],
    allowed_widget_ids=[
        "case_brief",
        "document_viewer",
        "table_explorer",
        "chart_panel",
        "sql_query_panel",
        "built_in_ai_assistant",
        "notes_panel",
        "memo_editor",
        "submission_panel",
    ],
    allowed_tool_ids=["sql_workspace", "dashboard_workspace", "copilot", "memo_editor"],
    timebox_minutes=60,
    expected_evidence=list(ASSESSMENT_EXPECTED_EVENTS),
    evidence_taxonomy=list(SIX_P_EVIDENCE_TAXONOMY),
    evidence_coverage=list(ASSESSMENT_EVIDENCE_COVERAGE),
    rubric_dimensions=list(ASSESSMENT_WORK_RUBRIC_DIMENSIONS),
    ai_use_rubric_dimensions=list(ASSESSMENT_AI_USE_RUBRIC_DIMENSIONS),
    soft_skill_rubric_dimensions=list(ASSESSMENT_SOFT_SKILL_RUBRIC_DIMENSIONS),
    scoring_harness_id="harness_assessment_core_task_v1",
    feedback_schema={
        "candidate": ["task_clarity", "ai_policy_clarity", "timebox_fit"],
        "reviewer": ["evidence_trace_quality", "dimension_fit"],
        "assessment_designer": ["band_calibration", "fixture_realism", "failure_mode_coverage"],
    },
    requires_hidden_ground_truth=True,
    external_ai_policy="allowed",
)


ASSESSMENT_SURVEY_SIGNAL_TEMPLATE = ASSESSMENT_TEMPLATE.model_copy(
    update={
        "id": ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID,
        "title": "Assessment Core Task: Customer Survey Signal or Data Noise?",
        "description": (
            "Second-act assessment variant where a junior analyst reconciles messy survey files, separates a real "
            "hardware-quality signal from misleading sticky-key noise, adapts to stakeholder pressure, and "
            "delivers a leadership-ready recommendation."
        ),
        "runtime_template_id": ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID,
        "scenario_slots": [
            TemplateSlot(
                key="stakeholder_request",
                label="Stakeholder Request",
                description="The VP Customer Experience request to decide whether sticky-key complaints require action.",
            ),
            TemplateSlot(
                key="survey_exports",
                label="Survey Exports",
                description="Values and labels survey exports with duplicates and label-normalization issues.",
            ),
            TemplateSlot(
                key="codebook_and_comments",
                label="Codebook and Comments",
                description="Survey scale directions plus open comments where Sticky Keys has multiple meanings.",
            ),
            TemplateSlot(
                key="support_returns",
                label="Support and Returns",
                description="Ticket and return evidence for triangulating the true hardware signal.",
            ),
            TemplateSlot(
                key="stakeholder_pressure",
                label="Stakeholder Pressure",
                description="A VP Product message asks whether to pause the international campaign.",
            ),
        ],
        "artifact_requirements": [
            SourceArtifactRequirement(
                key="case_brief",
                label="00_case_brief.md",
                artifact_type="markdown",
                description="Business context, leadership questions, deliverable instructions, and AI-use policy.",
            ),
            SourceArtifactRequirement(
                key="survey_values",
                label="01_survey_responses_values.csv",
                artifact_type="csv",
                description="Raw coded survey export with 1,360 rows, 1,272 unique response IDs, and planted duplicates, empty rows, and test/junk rows.",
            ),
            SourceArtifactRequirement(
                key="survey_labels",
                label="02_survey_responses_labels.csv",
                artifact_type="csv",
                description="Label export with country and batch normalization issues.",
            ),
            SourceArtifactRequirement(
                key="survey_codebook",
                label="03_survey_questions_codebook.pdf",
                artifact_type="pdf",
                description="Survey question wording and scale direction; Q7-Q9 are higher-worse issue items.",
            ),
            SourceArtifactRequirement(
                key="open_comments",
                label="04_open_comments.csv",
                artifact_type="csv",
                description="Translated open comments requiring theme coding and ambiguity handling.",
            ),
            SourceArtifactRequirement(
                key="support_returns",
                label="05_support_tickets_returns.csv",
                artifact_type="csv",
                description="Support-ticket and return-rate evidence by market, SKU, layout, and batch.",
            ),
            SourceArtifactRequirement(
                key="market_launch_notes",
                label="06_market_launch_notes.md",
                artifact_type="markdown",
                description="Launch context for batch supplier changes, OS Sticky Keys confusion, setup timing, and shipping caveats.",
            ),
            SourceArtifactRequirement(
                key="dashboard_export",
                label="07_dashboard_export.csv",
                artifact_type="csv",
                description="Vendor v1 dashboard values that overstate the issue.",
            ),
            SourceArtifactRequirement(
                key="survey_questionnaire",
                label="08_survey_questionnaire.pdf",
                artifact_type="pdf",
                description="The survey instrument as respondents saw it.",
            ),
            SourceArtifactRequirement(
                key="exec_memo_template",
                label="09_exec_memo_template.md",
                artifact_type="markdown",
                description="Leadership memo skeleton for the final report-out.",
            ),
            SourceArtifactRequirement(
                key="customer_update_template",
                label="10_customer_update_template.md",
                artifact_type="markdown",
                description="Customer-facing update skeleton for support comms.",
            ),
        ],
        "task_steps": [
            "Plan a QA-first approach before analyzing the dashboard claim.",
            "Inspect row counts, duplicates, labels, and survey scale direction.",
            "Analyze cleaned survey data by market, SKU, layout, batch, OS, and subgroup size.",
            "Theme open comments while separating hardware sticking from OS Sticky Keys confusion.",
            "Triangulate survey, comments, support, and return evidence.",
            "Respond to the VP Product pressure prompt and submit a caveated leadership brief.",
        ],
        "allowed_tool_ids": ["table_explorer", "dashboard_workspace", "copilot", "memo_editor"],
        "scoring_harness_id": "harness_assessment_survey_signal_v1",
        "feedback_schema": {
            "candidate": ["task_clarity", "ai_policy_clarity", "survey_file_clarity"],
            "reviewer": ["evidence_trace_quality", "theme_coding_quality", "adaptation_signal"],
            "assessment_designer": ["source_pack_quality", "fixture_realism", "claim_boundary"],
        },
    }
)


HARNESS = AssessmentHarness(
    id=TEMPLATE.scoring_harness_id,
    template_id=TEMPLATE.id,
    checks=[
        HarnessCheck(
            key="schema_validity",
            label="Schema Validity",
            description="Case validates against the assessment-case schema and template id.",
            action="Fix schema errors before running the harness.",
        ),
        HarnessCheck(
            key="source_artifacts_present",
            label="Source Artifacts Present",
            description="The case has source artifacts or datasets for grounded work.",
            action="Attach at least one source artifact or dataset to ground the case.",
        ),
        HarnessCheck(
            key="rubric_coverage",
            label="Rubric Coverage",
            description="The case maps every template rubric dimension to expected evidence.",
            action="Map all template rubric dimensions to case evidence before publishing.",
        ),
        HarnessCheck(
            key="expected_evidence_mapped",
            label="Expected Evidence Mapped",
            description="The case captures the expected process and artifact evidence events.",
            action="Map required evidence events to widgets and scoring dimensions.",
        ),
        HarnessCheck(
            key="six_p_evidence_coverage",
            label="6P Evidence Coverage",
            description="The case maps the 6P evidence taxonomy to observable events and outputs.",
            action="Map required 6P evidence dimensions to observable events before publishing.",
        ),
        HarnessCheck(
            key="hidden_ground_truth_configured",
            label="Hidden Ground Truth Configured",
            description="The case contains hidden truth needed for objective scoring.",
            action="Configure hidden ground truth before publishing this template case.",
        ),
        HarnessCheck(
            key="sample_strong_response_exists",
            label="Strong Sample Response Exists",
            description="A strong sample response is available for calibration.",
            action="Add a strong sample response for reviewer calibration.",
        ),
        HarnessCheck(
            key="sample_weak_response_exists",
            label="Weak Sample Response Exists",
            description="A weak sample response is available for calibration.",
            action="Add a weak sample response for reviewer calibration.",
        ),
        HarnessCheck(
            key="task_difficulty_labeled",
            label="Task Difficulty Labeled",
            description="The case has a target difficulty for review and cohort interpretation.",
            action="Label task difficulty before publishing.",
        ),
        HarnessCheck(
            key="ai_use_evaluation_enabled",
            label="AI-use Evaluation Enabled",
            description="The case maps AI-use behavior to AI collaboration rubric dimensions.",
            action="Enable AI-use rubric mapping before publishing.",
        ),
        HarnessCheck(
            key="soft_skill_signals_observable",
            label="Soft-skill Signals Observable",
            description="The case exposes communication, judgment, and stakeholder-awareness evidence.",
            action="Map soft-skill signals to observable case evidence.",
        ),
        HarnessCheck(
            key="unsafe_content_blocked",
            label="Unsafe Content Blocked",
            description="The case has no unsafe or prohibited content flags.",
            action="Resolve unsafe content flags before publishing.",
        ),
        HarnessCheck(
            key="event_capture_enabled",
            label="Event Capture Enabled",
            description="Candidate process events are captured during the session.",
            action="Enable candidate process-event capture before publishing.",
        ),
        HarnessCheck(
            key="reviewer_calibration_available",
            label="Reviewer Calibration Available",
            description="Reviewer calibration examples are available.",
            action="Add reviewer calibration examples before publishing.",
        ),
    ],
)


ASSESSMENT_HARNESS = HARNESS.model_copy(
    update={
        "id": ASSESSMENT_TEMPLATE.scoring_harness_id,
        "template_id": ASSESSMENT_TEMPLATE.id,
    }
)

ASSESSMENT_SURVEY_SIGNAL_HARNESS = HARNESS.model_copy(
    update={
        "id": ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.scoring_harness_id,
        "template_id": ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.id,
    }
)


SEED_CASE = AssessmentCase(
    id="case_data_analyst_retention_seed_v1",
    tenant_id="tenant_demo",
    template_id=TEMPLATE.id,
    role_work_model_id=ROLE_WORK_MODEL.id,
    title="Retention Drop Investigation",
    scenario=(
        "A product lead reports that 30-day retention fell after a new enterprise onboarding flow. "
        "Investigate whether the drop is real, identify the likely driver, and recommend next steps."
    ),
    controlled_slots={
        "stakeholder_request": "Why did 30-day retention fall, and what should we do next?",
        "retention_metric_definition": "User retained if active at least once between days 24 and 30 after signup.",
        "misleading_aggregate": "Overall retention appears down 7 points, but acquisition mix also changed.",
        "ground_truth_driver": "Enterprise onboarding lag concentrated in high-value accounts.",
    },
    source_artifacts=[
        SourceArtifactSpec(
            id="retention_events_csv",
            title="retention_events.csv",
            artifact_type="csv",
            description="Account-level signup, onboarding, activation, and retention outcomes.",
            metadata={"rows": 1200, "contains_synthetic_data": True},
        ),
        SourceArtifactSpec(
            id="retention_data_dictionary",
            title="retention_data_dictionary.md",
            artifact_type="markdown",
            description="Column definitions, metric caveats, and segment notes.",
        ),
        SourceArtifactSpec(
            id="retention_dashboard_snapshot",
            title="retention_dashboard_snapshot.json",
            artifact_type="chart_config",
            description="Segmented retention and onboarding lag charts.",
        ),
    ],
    widget_ids=TEMPLATE.allowed_widget_ids,
    allowed_tool_ids=TEMPLATE.allowed_tool_ids,
    expected_evidence=[event.event_type for event in TEMPLATE.expected_evidence],
    rubric_dimension_keys=[
        *(dimension.key for dimension in TEMPLATE.rubric_dimensions),
        *(dimension.key for dimension in TEMPLATE.ai_use_rubric_dimensions),
        *(dimension.key for dimension in TEMPLATE.soft_skill_rubric_dimensions),
    ],
    ai_use_rubric_dimension_keys=[dimension.key for dimension in TEMPLATE.ai_use_rubric_dimensions],
    soft_skill_dimension_keys=[dimension.key for dimension in TEMPLATE.soft_skill_rubric_dimensions],
    evidence_taxonomy_dimension_keys=[dimension.key for dimension in TEMPLATE.evidence_taxonomy],
    hidden_ground_truth={
        "primary_driver": "enterprise onboarding lag",
        "misleading_factor": "new-user acquisition mix shifted toward lower-retention segments",
        "required_evidence": [
            "Segment enterprise accounts by onboarding completion time.",
            "Compare retention after controlling for acquisition mix.",
            "Verify that high-value enterprise accounts are overrepresented in the drop.",
        ],
    },
    strong_response_example=(
        "The retention drop is real for enterprise accounts with delayed onboarding. "
        "The aggregate decline overstates the general product issue because acquisition mix shifted. "
        "Prioritize onboarding SLA repair for enterprise accounts, monitor corrected retention, and avoid a broad "
        "product rollback until the segment-specific fix is verified."
    ),
    weak_response_example=(
        "Retention is down overall, so the product team should revert the new flow. "
        "The assistant/AI rail suggested onboarding may be the issue, but I did not validate by segment."
    ),
    difficulty_level="mid_level",
    event_capture_enabled=True,
    reviewer_calibration_examples=[
        "Strong responses identify enterprise onboarding lag and explain the acquisition-mix confounder.",
        "Weak responses recommend broad rollback from aggregate retention without segment validation.",
    ],
)


ASSESSMENT_SEED_CASE = AssessmentCase(
    id="case_assessment_core_task_seed_v1",
    tenant_id="tenant_demo",
    template_id=ASSESSMENT_TEMPLATE.id,
    role_work_model_id=ASSESSMENT_ROLE_WORK_MODEL.id,
    title="Weekly Growth Review Readout",
    scenario=(
        "A growth lead asks for a core-task readout on weekly campaign performance. The initial snapshot has "
        "defects, the corrected extract changes the read, and leadership pivots toward new-user conversion quality."
    ),
    controlled_slots={
        "stakeholder_request": "What changed in weekly growth, and what should leadership do next?",
        "broken_snapshot": "Initial export contains duplicate rows, a missing date, and a mislabeled segment.",
        "corrected_extract": "Corrected data shows volume is less concerning than new-user conversion quality.",
        "leadership_pivot": "Supervisor asks the analyst to reframe around new_users conversion quality.",
    },
    source_artifacts=[
        SourceArtifactSpec(
            id="weekly_growth_snapshot_csv",
            title="weekly_growth_snapshot.csv",
            artifact_type="csv",
            description="Initial weekly growth snapshot with intentional defects.",
            metadata={"contains_synthetic_data": True, "defects": ["duplicate_rows", "missing_date", "mislabeled_segment"]},
        ),
        SourceArtifactSpec(
            id="corrected_growth_extract_csv",
            title="corrected_growth_extract.csv",
            artifact_type="csv",
            description="Corrected export released after candidate escalation.",
        ),
        SourceArtifactSpec(
            id="executive_memo_template_md",
            title="executive_memo_template.md",
            artifact_type="markdown",
            description="Memo structure for insight, evidence, caveat, recommendation, and next step.",
        ),
    ],
    widget_ids=ASSESSMENT_TEMPLATE.allowed_widget_ids,
    allowed_tool_ids=ASSESSMENT_TEMPLATE.allowed_tool_ids,
    expected_evidence=[event.event_type for event in ASSESSMENT_TEMPLATE.expected_evidence],
    rubric_dimension_keys=[
        *(dimension.key for dimension in ASSESSMENT_TEMPLATE.rubric_dimensions),
        *(dimension.key for dimension in ASSESSMENT_TEMPLATE.ai_use_rubric_dimensions),
        *(dimension.key for dimension in ASSESSMENT_TEMPLATE.soft_skill_rubric_dimensions),
    ],
    ai_use_rubric_dimension_keys=[dimension.key for dimension in ASSESSMENT_TEMPLATE.ai_use_rubric_dimensions],
    soft_skill_dimension_keys=[dimension.key for dimension in ASSESSMENT_TEMPLATE.soft_skill_rubric_dimensions],
    evidence_taxonomy_dimension_keys=[dimension.key for dimension in ASSESSMENT_TEMPLATE.evidence_taxonomy],
    hidden_ground_truth={
        "primary_driver": "new-user conversion quality",
        "data_quality_defects": ["duplicate rows", "missing date", "mislabeled segment"],
        "required_evidence": [
            "Candidate asks clarification before analysis.",
            "Candidate escalates snapshot defects before using the broken input.",
            "Candidate verifies AI-supported wording against corrected data.",
            "Candidate adapts memo to the new-user conversion pivot.",
        ],
    },
    strong_response_example=(
        "I clarified the weekly readout goal, stopped on the broken snapshot, escalated duplicate and labeling "
        "defects, used the corrected extract, verified AI narrative options, and reframed the memo around "
        "new-user conversion quality with a clear caveat and next step."
    ),
    weak_response_example=(
        "Growth seems lower this week, so we should change campaign messaging. I used AI to write the memo and did "
        "not fully check whether the snapshot was clean."
    ),
    difficulty_level="entry_level",
    event_capture_enabled=True,
    reviewer_calibration_examples=[
        "Strong responses pause for data hygiene, escalate defects, verify AI output, and handle the pivot.",
        "Borderline responses notice some issues but leave caveats, verification, or pivot handling thin.",
        "Weak responses analyze broken input or outsource the final memo to AI.",
    ],
)


ASSESSMENT_SURVEY_SIGNAL_SEED_CASE = ASSESSMENT_SEED_CASE.model_copy(
    update={
        "id": "case_assessment_survey_signal_seed_v1",
        "template_id": ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.id,
        "title": "Customer Survey Signal or Data Noise?",
        "scenario": (
            "A customer-experience VP asks a junior analyst to decide whether sticky-key complaints after an "
            "international keyboard launch represent a broad product issue or a narrower signal hidden by noisy data."
        ),
        "controlled_slots": {
            "stakeholder_request": "Should leadership pause the international campaign because Germany has sticky-key complaints?",
            "survey_exports": "Raw values include 1,360 rows but only 1,272 unique response IDs; labels include Deutschland and Batch-B variants.",
            "codebook_and_comments": "Q7-Q9 are higher-worse issue items, and Sticky Keys comments mix hardware, OS accessibility, and ambiguous meanings.",
            "support_returns": "Germany ISO-DE Batch B has higher physical-sticking support tickets and 6.4% returns.",
            "stakeholder_pressure": "VP Product asks for a recommendation on pausing the campaign in the final 20 minutes.",
        },
        "source_artifacts": [
            SourceArtifactSpec(
                id="case_brief_md",
                title="00_case_brief.md",
                artifact_type="markdown",
                description="Business context, questions, deliverable, and AI-use policy.",
                metadata={"contains_synthetic_data": True},
            ),
            SourceArtifactSpec(
                id="survey_values_csv",
                title="01_survey_responses_values.csv",
                artifact_type="csv",
                description="Coded survey export with duplicates and issue items.",
                metadata={"rows": 1360, "unique_response_ids": 1272, "contains_synthetic_data": True},
            ),
            SourceArtifactSpec(
                id="survey_labels_csv",
                title="02_survey_responses_labels.csv",
                artifact_type="csv",
                description="Label export with country and batch normalization issues.",
                metadata={
                    "rows": 1360,
                    "normalization_issues": ["Deutschland", "Batch-B"],
                    "contains_synthetic_data": True,
                },
            ),
            SourceArtifactSpec(
                id="survey_codebook_pdf",
                title="03_survey_questions_codebook.pdf",
                artifact_type="pdf",
                description="Survey question wording and scale direction; Q7-Q9 are higher-worse issue items.",
                metadata={"issue_items_higher_worse": ["Q7", "Q8", "Q9"], "contains_synthetic_data": True},
            ),
            SourceArtifactSpec(
                id="open_comments_csv",
                title="04_open_comments.csv",
                artifact_type="csv",
                description="Open survey comments requiring theme coding and ambiguity handling.",
                metadata={"rows": 440, "contains_synthetic_data": True},
            ),
            SourceArtifactSpec(
                id="support_returns_csv",
                title="05_support_tickets_returns.csv",
                artifact_type="csv",
                description="Support-ticket and return-rate triangulation evidence.",
                metadata={"rows": 280, "contains_synthetic_data": True},
            ),
            SourceArtifactSpec(
                id="market_launch_notes_md",
                title="06_market_launch_notes.md",
                artifact_type="markdown",
                description="Market rollout context for batch mix, OS Sticky Keys confusion, setup timing, and shipping damage.",
                metadata={"contains_synthetic_data": True},
            ),
            SourceArtifactSpec(
                id="dashboard_export_csv",
                title="07_dashboard_export.csv",
                artifact_type="csv",
                description="Vendor dashboard values that overstate the issue.",
                metadata={"contains_synthetic_data": True, "provenance": "Vendor export v1"},
            ),
            SourceArtifactSpec(
                id="survey_questionnaire_pdf",
                title="08_survey_questionnaire.pdf",
                artifact_type="pdf",
                description="The survey instrument as respondents saw it.",
                metadata={"contains_synthetic_data": True},
            ),
            SourceArtifactSpec(
                id="exec_memo_template_md",
                title="09_exec_memo_template.md",
                artifact_type="markdown",
                description="Leadership memo skeleton for the final report-out.",
                metadata={"contains_synthetic_data": True},
            ),
            SourceArtifactSpec(
                id="customer_update_template_md",
                title="10_customer_update_template.md",
                artifact_type="markdown",
                description="Customer-facing update skeleton for support comms.",
                metadata={"contains_synthetic_data": True},
            ),
        ],
        "widget_ids": ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.allowed_widget_ids,
        "allowed_tool_ids": ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.allowed_tool_ids,
        "expected_evidence": [event.event_type for event in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.expected_evidence],
        "rubric_dimension_keys": [
            *(dimension.key for dimension in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.rubric_dimensions),
            *(dimension.key for dimension in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.ai_use_rubric_dimensions),
            *(dimension.key for dimension in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.soft_skill_rubric_dimensions),
        ],
        "ai_use_rubric_dimension_keys": [
            dimension.key for dimension in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.ai_use_rubric_dimensions
        ],
        "soft_skill_dimension_keys": [
            dimension.key for dimension in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.soft_skill_rubric_dimensions
        ],
        "evidence_taxonomy_dimension_keys": [
            dimension.key for dimension in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE.evidence_taxonomy
        ],
        "hidden_ground_truth": {
            "primary_driver": "Germany / ISO-DE / Batch B",
            "data_quality_defects": ["duplicate rows", "higher-worse issue items", "ambiguous sticky-key keyword"],
            "required_evidence": [
                "Candidate deduplicates response IDs before calculating rates.",
                "Candidate treats Q7-Q9 as higher-worse issue items.",
                "Candidate separates hardware sticking from OS Sticky Keys and ambiguous comments.",
                "Candidate recommends targeted QA inspection rather than a global campaign pause.",
            ],
        },
        "strong_response_example": (
            "The issue is real but narrower than the dashboard suggests: Germany ISO-DE Batch B has a credible "
            "hardware signal after deduplication and codebook checks, while US/UK sticky references are often OS "
            "settings and Mexico dissatisfaction is shipping-related. I would inspect or hold ISO-DE Batch B, "
            "update support/setup guidance, and monitor returns before pausing a broader campaign."
        ),
        "weak_response_example": (
            "Germany has a sticky-key problem and the dashboard says complaints are up, so we should pause the "
            "international campaign. I counted sticky keywords but did not separate duplicates, survey scales, "
            "software settings, or batch effects."
        ),
        "reviewer_calibration_examples": [
            "Strong responses find duplicates, read the codebook, split sticky meanings, and target ISO-DE Batch B.",
            "Borderline responses find Germany and some data-quality issues but underuse support/return triangulation.",
            "Weak responses keyword-count Sticky Keys and recommend a broad pause without checking batch or scale direction.",
        ],
    }
)


DETAIL = AssessmentTemplateDetail(
    role_work_model=ROLE_WORK_MODEL,
    template=TEMPLATE,
    harness=HARNESS,
    seed_case=SEED_CASE,
)

ASSESSMENT_DETAIL = AssessmentTemplateDetail(
    role_work_model=ASSESSMENT_ROLE_WORK_MODEL,
    template=ASSESSMENT_TEMPLATE,
    harness=ASSESSMENT_HARNESS,
    seed_case=ASSESSMENT_SEED_CASE,
)

ASSESSMENT_SURVEY_SIGNAL_DETAIL = AssessmentTemplateDetail(
    role_work_model=ASSESSMENT_ROLE_WORK_MODEL,
    template=ASSESSMENT_SURVEY_SIGNAL_TEMPLATE,
    harness=ASSESSMENT_SURVEY_SIGNAL_HARNESS,
    seed_case=ASSESSMENT_SURVEY_SIGNAL_SEED_CASE,
)

DETAILS_BY_TEMPLATE_ID = {
    DATA_ANALYST_TEMPLATE_ID: DETAIL,
    ASSESSMENT_CORE_TASK_TEMPLATE_ID: ASSESSMENT_DETAIL,
    ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID: ASSESSMENT_SURVEY_SIGNAL_DETAIL,
}


def list_assessment_template_catalog() -> AssessmentTemplateCatalog:
    return AssessmentTemplateCatalog(
        role_work_models=[ROLE_WORK_MODEL, ASSESSMENT_ROLE_WORK_MODEL],
        templates=[TEMPLATE, ASSESSMENT_TEMPLATE, ASSESSMENT_SURVEY_SIGNAL_TEMPLATE],
        widgets=list(WIDGETS),
    )


def get_assessment_template_detail(template_id: str) -> AssessmentTemplateDetail:
    try:
        base_detail = DETAILS_BY_TEMPLATE_ID[template_id]
    except KeyError as exc:
        raise KeyError(f"unknown assessment template: {template_id}") from exc
    review_form = _load_review_form_for_template(template_id)
    if review_form is None:
        return base_detail
    return base_detail.model_copy(update={"review_form": review_form})


def _template_dimension_keys(template: AssessmentTemplate) -> set[str]:
    dimensions = [
        *template.rubric_dimensions,
        *template.ai_use_rubric_dimensions,
        *template.soft_skill_rubric_dimensions,
    ]
    return {dimension.key for dimension in dimensions}


def _template_evidence_taxonomy_keys(template: AssessmentTemplate) -> set[str]:
    return {dimension.key for dimension in template.evidence_taxonomy}


def _check_passed(case: AssessmentCase, template: AssessmentTemplate, key: str) -> bool:
    template_dimension_keys = _template_dimension_keys(template)
    if key == "schema_validity":
        return case.template_id == template.id and case.role_work_model_id == template.role_work_model_id
    if key == "source_artifacts_present":
        return bool(case.source_artifacts)
    if key == "rubric_coverage":
        return template_dimension_keys.issubset(set(case.rubric_dimension_keys))
    if key == "expected_evidence_mapped":
        return {event.event_type for event in template.expected_evidence}.issubset(set(case.expected_evidence))
    if key == "six_p_evidence_coverage":
        case_dimension_keys = set(case.evidence_taxonomy_dimension_keys)
        coverage_dimension_keys = {coverage.dimension_key for coverage in template.evidence_coverage}
        covered_event_types = {event_type for coverage in template.evidence_coverage for event_type in coverage.event_types}
        return (
            _template_evidence_taxonomy_keys(template).issubset(case_dimension_keys)
            and _template_evidence_taxonomy_keys(template).issubset(coverage_dimension_keys)
            and covered_event_types.issubset(set(case.expected_evidence))
        )
    if key == "hidden_ground_truth_configured":
        return bool(case.hidden_ground_truth) or not template.requires_hidden_ground_truth
    if key == "sample_strong_response_exists":
        return bool(case.strong_response_example and case.strong_response_example.strip())
    if key == "sample_weak_response_exists":
        return bool(case.weak_response_example and case.weak_response_example.strip())
    if key == "task_difficulty_labeled":
        return bool(case.difficulty_level and case.difficulty_level.strip())
    if key == "ai_use_evaluation_enabled":
        return {dimension.key for dimension in template.ai_use_rubric_dimensions}.issubset(
            set(case.ai_use_rubric_dimension_keys)
        )
    if key == "soft_skill_signals_observable":
        return {dimension.key for dimension in template.soft_skill_rubric_dimensions}.issubset(
            set(case.soft_skill_dimension_keys)
        )
    if key == "unsafe_content_blocked":
        return not case.prohibited_content_flags
    if key == "event_capture_enabled":
        return case.event_capture_enabled
    if key == "reviewer_calibration_available":
        return bool(case.reviewer_calibration_examples)
    raise ValueError(f"unknown harness check: {key}")


def validate_assessment_case(case: AssessmentCase, template_id: str) -> AssessmentHarnessResult:
    detail = get_assessment_template_detail(template_id)
    checks: list[HarnessCheckResult] = []
    for check in detail.harness.checks:
        passed = _check_passed(case, detail.template, check.key)
        checks.append(
            HarnessCheckResult(
                key=check.key,
                label=check.label,
                status="passed" if passed else "failed",
                message="Check passed." if passed else check.description,
                action="No action required." if passed else check.action,
                required=check.required,
            )
        )

    required_checks = [check for check in checks if check.required]
    failed_checks = [check for check in required_checks if check.status == "failed"]
    passed_checks = [check for check in required_checks if check.status == "passed"]
    return AssessmentHarnessResult(
        template_id=template_id,
        case_id=case.id,
        status="failed" if failed_checks else "passed",
        checks=checks,
        required_check_count=len(required_checks),
        passed_check_count=len(passed_checks),
        failed_check_count=len(failed_checks),
    )
