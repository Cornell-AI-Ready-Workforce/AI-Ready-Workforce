from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.schemas.cases import (
    AssessmentFormat,
    CaseBlueprintSummary,
    CaseBlueprintValidation,
    CaseDataset,
    CasePart,
    CaseSpec,
    RubricDimension,
)


@dataclass(frozen=True)
class CaseBlueprintTool:
    id: str
    label: str
    description: str = ""
    workspace_mode: str | None = None


@dataclass(frozen=True)
class CaseBlueprintBlock:
    id: str
    label: str
    description: str = ""
    block_type: str = "primary"
    default_tool_ids: list[str] = field(default_factory=list)
    compatible_tool_ids: list[str] = field(default_factory=list)
    required_tool_ids: list[str] = field(default_factory=list)
    assessment_format: AssessmentFormat = "analysis_simulation"
    parts: list[CasePart] = field(default_factory=list)
    rubric_dimensions: list[RubricDimension] = field(default_factory=list)
    incompatible_block_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CaseBlueprintTemplate:
    id: str
    title: str
    description: str
    recommended_title: str
    recommended_scenario: str
    recommended_artifacts: list[dict[str, Any]] = field(default_factory=list)
    default_block_ids: list[str] = field(default_factory=list)
    default_tool_ids: list[str] = field(default_factory=list)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dimension(
    key: str,
    anchor: str,
    *,
    weight: float = 1.0,
    evaluation_points: list[str] | None = None,
    evidence_signals: list[str] | None = None,
    common_failure_modes: list[str] | None = None,
) -> RubricDimension:
    return RubricDimension(
        key=key,
        anchor=anchor,
        weight=weight,
        evaluation_points=evaluation_points or [],
        evidence_signals=evidence_signals or [],
        common_failure_modes=common_failure_modes or [],
    )


def _part(
    title: str,
    description: str,
    *,
    part_type: str,
    deliverable_type: str | None,
    time_limit_minutes: int | None,
) -> CasePart:
    return CasePart(
        title=title,
        description=description,
        part_type=part_type,
        deliverable_type=deliverable_type,
        time_limit_minutes=time_limit_minutes,
    )


BLUEPRINT_TOOLS: list[CaseBlueprintTool] = [
    CaseBlueprintTool(id="sql_workspace", label="SQL", description="Run SQL queries against the case data.", workspace_mode="sql"),
    CaseBlueprintTool(id="python_workspace", label="Python", description="Run Python analysis against the case data.", workspace_mode="python"),
    CaseBlueprintTool(id="dashboard_workspace", label="Dashboard", description="Inspect dashboard or artifact state.", workspace_mode="dashboard"),
    CaseBlueprintTool(id="spreadsheet_workspace", label="Spreadsheet", description="Work in spreadsheet-style analysis.", workspace_mode="spreadsheet"),
    CaseBlueprintTool(id="bi_workspace", label="BI", description="Review BI-style dashboards and filters.", workspace_mode="bi"),
    CaseBlueprintTool(id="slides_workspace", label="Slides", description="Prepare a slide-based readout.", workspace_mode="slides"),
    CaseBlueprintTool(id="oral_workspace", label="Oral", description="Record an oral defense or presentation.", workspace_mode="oral"),
    CaseBlueprintTool(id="html_workspace", label="HTML", description="Render a governed native HTML work-sample surface.", workspace_mode="html"),
    CaseBlueprintTool(id="copilot", label="Copilot", description="Use the bounded AI collaboration rail.", workspace_mode=None),
]

TOOL_INDEX = {tool.id: tool for tool in BLUEPRINT_TOOLS}

BLUEPRINT_BLOCKS: list[CaseBlueprintBlock] = [
    CaseBlueprintBlock(
        id="analysis_core",
        label="Analysis Work-Sample",
        description="Core analytical investigation using structured evidence and a recommendation.",
        block_type="primary",
        default_tool_ids=["sql_workspace", "dashboard_workspace", "copilot"],
        compatible_tool_ids=["sql_workspace", "python_workspace", "dashboard_workspace", "html_workspace", "slides_workspace", "oral_workspace", "copilot"],
        required_tool_ids=[],
        assessment_format="analysis_simulation",
        parts=[
            _part(
                "Core analysis",
                "Investigate the business question, verify assumptions, and document the recommendation.",
                part_type="analysis",
                deliverable_type="analysis_summary",
                time_limit_minutes=60,
            )
        ],
        rubric_dimensions=[
            _dimension("problem_framing", "Frames the problem, scope, and constraints clearly."),
            _dimension("evidence_reasoning", "Uses evidence quality and caveats before conclusions."),
            _dimension("decision_quality", "Recommends a decision with explicit tradeoffs and next steps."),
        ],
        incompatible_block_ids=["written_feedback_review", "policy_judgment", "stakeholder_communication", "spreadsheet_bi_analysis"],
    ),
    CaseBlueprintBlock(
        id="stakeholder_communication",
        label="Stakeholder Communication",
        description="Respond to ambiguity with scoped assumptions and a clear management response.",
        block_type="primary",
        default_tool_ids=["dashboard_workspace", "copilot"],
        compatible_tool_ids=["sql_workspace", "python_workspace", "dashboard_workspace", "html_workspace", "slides_workspace", "oral_workspace", "copilot"],
        required_tool_ids=[],
        assessment_format="case_study",
        parts=[
            _part(
                "Stakeholder response",
                "Clarify ambiguity, set assumptions, and propose a bounded next-step plan.",
                part_type="communication",
                deliverable_type="executive_memo",
                time_limit_minutes=35,
            )
        ],
        rubric_dimensions=[
            _dimension("ambiguity_management", "Names assumptions clearly and bounds uncertainty."),
            _dimension("stakeholder_communication", "Communicates with clarity, ownership, and escalation logic."),
        ],
        incompatible_block_ids=["analysis_core", "written_feedback_review", "policy_judgment", "spreadsheet_bi_analysis"],
    ),
    CaseBlueprintBlock(
        id="written_feedback_review",
        label="Written Feedback Review",
        description="Review learner work, rewrite facilitator feedback, and preserve human judgment with AI support.",
        block_type="primary",
        default_tool_ids=["dashboard_workspace", "copilot"],
        compatible_tool_ids=["dashboard_workspace", "html_workspace", "copilot"],
        required_tool_ids=[],
        assessment_format="case_study",
        parts=[
            _part(
                "Learner diagnosis",
                "Identify the most important guidance gap in the learner submission.",
                part_type="review",
                deliverable_type="gap_diagnosis",
                time_limit_minutes=15,
            ),
            _part(
                "Feedback rewrite",
                "Rewrite the facilitator note so it becomes specific, fair, and actionable.",
                part_type="feedback",
                deliverable_type="rewritten_feedback_note",
                time_limit_minutes=15,
            ),
            _part(
                "AI-use reflection",
                "Explain how AI was used without outsourcing facilitator judgment.",
                part_type="reflection",
                deliverable_type="ai_use_reflection",
                time_limit_minutes=8,
            ),
        ],
        rubric_dimensions=[
            _dimension("feedback_specificity", "Identifies the most important learner gap with a concrete next step."),
            _dimension("rubric_alignment", "Ties the feedback directly to the stated rubric or learning goals."),
            _dimension("learner_support", "Uses a tone that is clear, fair, and supportive rather than generic."),
            _dimension("judgment_under_ambiguity", "Handles ambiguity without hiding behind vague language."),
        ],
        incompatible_block_ids=["analysis_core", "stakeholder_communication", "policy_judgment", "spreadsheet_bi_analysis"],
    ),
    CaseBlueprintBlock(
        id="policy_judgment",
        label="Policy Judgment",
        description="Prioritize a queue, apply policy, and write an escalation-ready response.",
        block_type="primary",
        default_tool_ids=["dashboard_workspace", "copilot"],
        compatible_tool_ids=["dashboard_workspace", "html_workspace", "copilot"],
        required_tool_ids=[],
        assessment_format="case_study",
        parts=[
            _part(
                "Queue triage",
                "Prioritize the work queue against risk and policy constraints.",
                part_type="triage",
                deliverable_type="queue_priority_plan",
                time_limit_minutes=18,
            ),
            _part(
                "Escalation note",
                "Draft the escalation-ready response with policy reasoning and empathy.",
                part_type="communication",
                deliverable_type="issue_escalation_note",
                time_limit_minutes=18,
            ),
        ],
        rubric_dimensions=[
            _dimension("prioritization", "Prioritizes cases in the right order under pressure."),
            _dimension("policy_judgment", "Applies policy correctly and explains the reasoning."),
            _dimension("empathy", "Maintains a clear and appropriately empathetic tone."),
        ],
        incompatible_block_ids=["analysis_core", "stakeholder_communication", "written_feedback_review", "spreadsheet_bi_analysis"],
    ),
    CaseBlueprintBlock(
        id="spreadsheet_bi_analysis",
        label="Spreadsheet + BI Analysis",
        description="Model a planning problem, inspect BI evidence, and drive to a management recommendation.",
        block_type="primary",
        default_tool_ids=["spreadsheet_workspace", "bi_workspace", "copilot"],
        compatible_tool_ids=["spreadsheet_workspace", "bi_workspace", "html_workspace", "slides_workspace", "oral_workspace", "copilot"],
        required_tool_ids=[],
        assessment_format="analysis_simulation",
        parts=[
            _part(
                "Planning analysis",
                "Quantify the operating drivers and reconcile the planning problem.",
                part_type="analysis",
                deliverable_type="analysis_summary",
                time_limit_minutes=45,
            )
        ],
        rubric_dimensions=[
            _dimension("quantitative_reasoning", "Builds a coherent quantitative story from the workbook or model."),
            _dimension("driver_analysis", "Identifies the right operating drivers before recommending action."),
            _dimension("management_recommendation", "Turns the analysis into a clear management call."),
        ],
        incompatible_block_ids=["analysis_core", "stakeholder_communication", "written_feedback_review", "policy_judgment"],
    ),
    CaseBlueprintBlock(
        id="slides_readout",
        label="Slides Readout",
        description="Package the result into a constrained slide-based narrative.",
        block_type="companion",
        default_tool_ids=["slides_workspace"],
        compatible_tool_ids=["slides_workspace"],
        required_tool_ids=["slides_workspace"],
        assessment_format="analysis_simulation",
        parts=[
            _part(
                "Slide readout",
                "Deliver a concise slide-based readout of the recommendation and supporting evidence.",
                part_type="presentation",
                deliverable_type="slides",
                time_limit_minutes=20,
            )
        ],
        rubric_dimensions=[
            _dimension("executive_communication", "Presents the story clearly in a slide-constrained format."),
        ],
    ),
    CaseBlueprintBlock(
        id="oral_defense",
        label="Oral Defense",
        description="Defend the recommendation and respond to follow-up questions.",
        block_type="companion",
        default_tool_ids=["oral_workspace"],
        compatible_tool_ids=["oral_workspace"],
        required_tool_ids=["oral_workspace"],
        assessment_format="analysis_simulation",
        parts=[
            _part(
                "Oral defense",
                "Record a concise presentation and follow-up answers under challenge.",
                part_type="defense",
                deliverable_type="oral_packet",
                time_limit_minutes=20,
            )
        ],
        rubric_dimensions=[
            _dimension("oral_communication", "Explains and defends the recommendation with concise, evidence-linked answers."),
        ],
    ),
]

BLOCK_INDEX = {block.id: block for block in BLUEPRINT_BLOCKS}

BLUEPRINT_TEMPLATES: list[CaseBlueprintTemplate] = [
    CaseBlueprintTemplate(
        id="tpl_data_analyst",
        title="KPI Discrepancy Investigation",
        description="Analyst investigation case with optional oral defense.",
        recommended_title="KPI Discrepancy Investigation",
        recommended_scenario="Find the root cause of a conversion decline and recommend next actions with explicit uncertainty caveats.",
        recommended_artifacts=[
            {"type": "csv", "name": "funnel_weekly.csv"},
            {"type": "md", "name": "tracking_notes.md"},
        ],
        default_block_ids=["analysis_core", "oral_defense"],
        default_tool_ids=["sql_workspace", "python_workspace", "dashboard_workspace", "oral_workspace", "copilot"],
    ),
    CaseBlueprintTemplate(
        id="tpl_assessment_core_task",
        title="Assessment Core Task: Weekly Growth Review Readout",
        description="Junior Data Analyst core-task case with data QA, bounded AI use, pivot handling, and memo delivery.",
        recommended_title="Assessment Core Task: Weekly Growth Review Readout",
        recommended_scenario="Clarify a weekly-growth ask, catch a broken extract, analyze corrected data, use AI responsibly, handle a supervisor pivot, and write an executive memo.",
        recommended_artifacts=[
            {"type": "md", "name": "weekly_review_brief.md"},
            {"type": "csv", "name": "campaign_performance_snapshot.csv"},
            {"type": "csv", "name": "campaign_performance_corrected.csv"},
            {"type": "md", "name": "executive_memo_template.md"},
        ],
        default_block_ids=["analysis_core"],
        default_tool_ids=["sql_workspace", "dashboard_workspace", "copilot"],
    ),
    CaseBlueprintTemplate(
        id="tpl_learning_feedback_review",
        title="Learning Facilitator Written Feedback Simulation",
        description="Learning-first facilitator written feedback simulation.",
        recommended_title="Learning Facilitator Written Feedback Simulation",
        recommended_scenario="Review a learner submission, rewrite facilitator feedback so it is specific and fair, and explain responsible AI use.",
        recommended_artifacts=[
            {"type": "md", "name": "learner_submission_excerpt.md"},
            {"type": "md", "name": "facilitator_feedback_rubric.md"},
            {"type": "md", "name": "ai_use_guidelines.md"},
        ],
        default_block_ids=["written_feedback_review"],
        default_tool_ids=["dashboard_workspace", "copilot"],
    ),
    CaseBlueprintTemplate(
        id="tpl_assessment_quality",
        title="SQL Data Quality Triage",
        description="Data quality investigation with a short slide readout and defense.",
        recommended_title="SQL Data Quality Triage",
        recommended_scenario="Resolve conflicting row counts between source and dashboard before stakeholder escalation.",
        recommended_artifacts=[
            {"type": "csv", "name": "orders.csv"},
            {"type": "csv", "name": "customers.csv"},
            {"type": "log", "name": "etl_log.txt"},
        ],
        default_block_ids=["analysis_core", "slides_readout", "oral_defense"],
        default_tool_ids=["sql_workspace", "python_workspace", "dashboard_workspace", "slides_workspace", "oral_workspace", "copilot"],
    ),
    CaseBlueprintTemplate(
        id="tpl_assessment_ambiguity",
        title="Stakeholder Ambiguity Handling",
        description="Ambiguity-handling scenario with slide readout and oral defense.",
        recommended_title="Stakeholder Ambiguity Handling",
        recommended_scenario="Respond to a vague stakeholder request with clear assumptions, checks, and escalation logic.",
        recommended_artifacts=[
            {"type": "txt", "name": "request_thread.txt"},
            {"type": "csv", "name": "metric_dictionary.csv"},
        ],
        default_block_ids=["stakeholder_communication", "slides_readout", "oral_defense"],
        default_tool_ids=["dashboard_workspace", "slides_workspace", "oral_workspace", "copilot"],
    ),
    CaseBlueprintTemplate(
        id="tpl_revops_forecast_variance",
        title="RevOps Forecast Variance Review",
        description="Forecast variance analysis with spreadsheet, BI, slides, and defense.",
        recommended_title="RevOps Forecast Variance Review",
        recommended_scenario="Reconcile a forecast miss, isolate the operating drivers, and recommend an executive course correction.",
        recommended_artifacts=[
            {"type": "xlsx", "name": "forecast_variance_model.xlsx"},
            {"type": "dashboard", "name": "pipeline_board_snapshot.png"},
            {"type": "slides", "name": "forecast_readout_deck.pptx"},
        ],
        default_block_ids=["spreadsheet_bi_analysis", "slides_readout", "oral_defense"],
        default_tool_ids=["spreadsheet_workspace", "bi_workspace", "slides_workspace", "oral_workspace", "copilot"],
    ),
    CaseBlueprintTemplate(
        id="tpl_ops_capacity_escalation",
        title="Ops Capacity Escalation Simulation",
        description="Capacity planning analysis with spreadsheet, BI, and leadership brief.",
        recommended_title="Ops Capacity Escalation Simulation",
        recommended_scenario="Rebalance staffing against SLA risk, quantify tradeoffs, and brief leadership on the escalation path.",
        recommended_artifacts=[
            {"type": "xlsx", "name": "capacity_rebalance_model.xlsx"},
            {"type": "dashboard", "name": "sla_risk_board_snapshot.png"},
            {"type": "slides", "name": "capacity_escalation_brief.pptx"},
        ],
        default_block_ids=["spreadsheet_bi_analysis", "slides_readout"],
        default_tool_ids=["spreadsheet_workspace", "bi_workspace", "slides_workspace", "copilot"],
    ),
    CaseBlueprintTemplate(
        id="tpl_customer_support_judgment",
        title="Customer Support Escalation Judgment",
        description="Support queue prioritization and policy-judgment simulation.",
        recommended_title="Customer Support Escalation Judgment",
        recommended_scenario="Prioritize a mixed ticket queue, apply policy correctly, and draft an escalation-ready response.",
        recommended_artifacts=[
            {"type": "csv", "name": "ticket_queue.csv"},
            {"type": "md", "name": "refund_policy.md"},
            {"type": "txt", "name": "vip_customer_thread.txt"},
        ],
        default_block_ids=["policy_judgment"],
        default_tool_ids=["dashboard_workspace", "copilot"],
    ),
]

TEMPLATE_INDEX = {template.id: template for template in BLUEPRINT_TEMPLATES}

TOOL_SKILL_MAP = {
    "sql_workspace": "sql",
    "python_workspace": "python",
    "dashboard_workspace": "dashboard",
    "spreadsheet_workspace": "spreadsheet",
    "bi_workspace": "bi",
    "slides_workspace": "communication",
    "oral_workspace": "communication",
    "html_workspace": "work_sample",
}

BLOCK_SKILL_FALLBACKS = {
    "analysis_core": ["analysis", "communication"],
    "stakeholder_communication": ["communication", "judgment"],
    "written_feedback_review": ["feedback", "judgment", "communication"],
    "policy_judgment": ["policy", "communication", "prioritization"],
    "spreadsheet_bi_analysis": ["spreadsheet", "analysis", "communication"],
}

BLOCK_OBJECTIVES = {
    "analysis_core": [
        "Isolate the highest-value driver before locking the recommendation.",
        "Validate assumptions with traceable evidence before concluding.",
        "Translate the analysis into a bounded business recommendation.",
    ],
    "stakeholder_communication": [
        "Clarify ambiguity without pretending missing requirements are settled.",
        "State assumptions explicitly and tie them to a bounded next-step plan.",
        "Escalate only when the uncertainty crosses a clear threshold.",
    ],
    "written_feedback_review": [
        "Identify the most important learner gap instead of giving generic commentary.",
        "Rewrite the note so it becomes actionable, fair, and rubric-grounded.",
        "Explain how AI was used without outsourcing facilitator judgment.",
    ],
    "policy_judgment": [
        "Prioritize the queue against SLA risk and customer impact.",
        "Apply policy correctly and explain the escalation path.",
        "Write a response that preserves empathy while keeping the decision precise.",
    ],
    "spreadsheet_bi_analysis": [
        "Reconcile the planning problem with a quantitative driver bridge.",
        "Use BI evidence to confirm where the operational risk actually sits.",
        "Turn the analysis into a management-ready recommendation.",
    ],
    "slides_readout": [
        "Compress the recommendation into a slide-based narrative.",
    ],
    "oral_defense": [
        "Defend the recommendation under follow-up pressure without losing clarity.",
    ],
}


@dataclass
class CompiledCaseBlueprint:
    template_id: str | None
    block_ids: list[str]
    tool_ids: list[str]
    workspace_modes: list[str]
    deliverable_types: list[str]
    rubric_dimensions: list[RubricDimension]
    datasets: list[CaseDataset]
    parts: list[CasePart]
    artifacts: list[dict[str, Any]]
    assessment_format: AssessmentFormat
    skill_plan: list[str]
    objective_plan: list[str]
    artifact_refs: list[str]
    validation_errors: list[str]
    validation_warnings: list[str]

    def summary(self) -> CaseBlueprintSummary:
        return CaseBlueprintSummary(
            workspace_modes=self.workspace_modes,
            deliverable_types=self.deliverable_types,
            rubric_dimension_keys=[dimension.key for dimension in self.rubric_dimensions],
            dataset_names=[dataset.name for dataset in self.datasets],
            part_titles=[part.title for part in self.parts],
        )


def _dedupe_strings(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
    return result


def _unique_dimensions(dimensions: list[RubricDimension]) -> list[RubricDimension]:
    result: list[RubricDimension] = []
    seen: set[str] = set()
    for dimension in dimensions:
        if dimension.key in seen:
            continue
        seen.add(dimension.key)
        result.append(dimension)
    return result


def _default_block_ids(case: CaseSpec, template_id: str | None) -> list[str]:
    if case.simulator_block_ids:
        return _dedupe_strings(case.simulator_block_ids)
    if template_id and template_id in TEMPLATE_INDEX:
        return TEMPLATE_INDEX[template_id].default_block_ids[:]
    return []


def _default_tool_ids(case: CaseSpec, template_id: str | None) -> list[str]:
    if case.simulator_tool_ids:
        return _dedupe_strings(case.simulator_tool_ids)
    if template_id and template_id in TEMPLATE_INDEX:
        return TEMPLATE_INDEX[template_id].default_tool_ids[:]
    if case.allowed_tools:
        return _dedupe_strings(case.allowed_tools)
    return []


def compile_case_blueprint(case: CaseSpec) -> CompiledCaseBlueprint:
    template_id = case.simulator_template_id.strip() if isinstance(case.simulator_template_id, str) and case.simulator_template_id.strip() else None
    tool_ids = _default_tool_ids(case, template_id)
    block_ids = _default_block_ids(case, template_id)

    validation_errors: list[str] = []
    validation_warnings: list[str] = []

    if template_id and template_id not in TEMPLATE_INDEX:
        validation_errors.append(f"unknown_template:{template_id}")

    blocks: list[CaseBlueprintBlock] = []
    for block_id in block_ids:
        block = BLOCK_INDEX.get(block_id)
        if block is None:
            validation_errors.append(f"unknown_block:{block_id}")
            continue
        blocks.append(block)

    primary_blocks = [block.id for block in blocks if block.block_type == "primary"]
    if len(primary_blocks) == 0:
        validation_errors.append("missing_primary_block")
    elif len(primary_blocks) > 1:
        validation_errors.append("incompatible_primary_blocks")

    for block in blocks:
        for incompatible in block.incompatible_block_ids:
            if incompatible in block_ids:
                validation_errors.append(f"incompatible_block_pair:{block.id}:{incompatible}")

    compatible_tool_ids = _dedupe_strings([
        tool_id
        for block in blocks
        for tool_id in block.compatible_tool_ids
    ])
    default_tool_ids = _dedupe_strings([
        tool_id
        for block in blocks
        for tool_id in block.default_tool_ids
    ])
    if not tool_ids:
        tool_ids = default_tool_ids

    if not tool_ids:
        validation_errors.append("missing_tool_selection")

    for tool_id in tool_ids:
        if tool_id not in TOOL_INDEX:
            validation_errors.append(f"unknown_tool:{tool_id}")
        elif compatible_tool_ids and tool_id not in compatible_tool_ids:
            validation_errors.append(f"incompatible_tool:{tool_id}")

    for block in blocks:
        for required_tool_id in block.required_tool_ids:
            if required_tool_id not in tool_ids:
                validation_errors.append(f"missing_required_tool:{block.id}:{required_tool_id}")

    selected_template = TEMPLATE_INDEX.get(template_id) if template_id else None
    artifacts = case.artifacts[:] if case.artifacts else (selected_template.recommended_artifacts[:] if selected_template else [])

    datasets = case.datasets[:] if case.datasets else []
    if not datasets:
        for artifact in artifacts:
            name = str(artifact.get("name", "")).strip()
            artifact_type = str(artifact.get("type", "")).strip()
            if not name:
                continue
            if artifact_type in {"csv", "xlsx", "dashboard", "log", "txt", "md", "docx", "slides", "html"}:
                datasets.append(
                    CaseDataset(
                        case_id=case.id,
                        name=name,
                        description=f"{artifact_type or 'artifact'} asset",
                    )
                )

    parts = case.parts[:] if case.parts else [part.model_copy(deep=True) for block in blocks for part in block.parts]
    deliverable_types = _dedupe_strings([part.deliverable_type for part in parts if part.deliverable_type])
    workspace_modes = _dedupe_strings([
        TOOL_INDEX[tool_id].workspace_mode
        for tool_id in tool_ids
        if tool_id in TOOL_INDEX and TOOL_INDEX[tool_id].workspace_mode
    ])

    assessment_format: AssessmentFormat = "analysis_simulation"
    if blocks:
        if "written_feedback_review" in block_ids:
            assessment_format = "facilitator_feedback"
        elif any(block.assessment_format == "case_study" for block in blocks):
            assessment_format = "case_study"
        elif len(tool_ids) == 1 and tool_ids[0] == "sql_workspace":
            assessment_format = "sql_proficiency"

    dimensions = [dimension.model_copy(deep=True) for block in blocks for dimension in block.rubric_dimensions]
    if "sql_workspace" in tool_ids:
        dimensions.append(_dimension("sql_quality", "Builds correct and iterative SQL reasoning with checks."))
    if "python_workspace" in tool_ids:
        dimensions.append(_dimension("analysis_implementation", "Uses Python to verify and extend the analysis rigorously."))
    if "spreadsheet_workspace" in tool_ids:
        dimensions.append(_dimension("spreadsheet_rigor", "Maintains coherent spreadsheet logic and driver traceability."))
    if "bi_workspace" in tool_ids:
        dimensions.append(_dimension("bi_judgment", "Uses BI evidence to isolate and explain the right drivers."))
    if "html_workspace" in tool_ids:
        dimensions.append(_dimension("html_work_surface_completion", "Completes the native HTML work surface with observable progress and submission events."))
    if "copilot" in tool_ids:
        dimensions.append(_dimension("responsible_ai_use", "Uses AI to accelerate the work without outsourcing judgment."))
    rubric_dimensions = _unique_dimensions(dimensions)

    tool_skill_plan = _dedupe_strings([TOOL_SKILL_MAP[tool_id] for tool_id in tool_ids if tool_id in TOOL_SKILL_MAP])
    fallback_skill_plan = _dedupe_strings([skill for block_id in block_ids for skill in BLOCK_SKILL_FALLBACKS.get(block_id, [])])
    primary_block_id = primary_blocks[0] if primary_blocks else None
    if primary_block_id in {"written_feedback_review", "policy_judgment", "stakeholder_communication"}:
        skill_plan = fallback_skill_plan or [skill for skill in tool_skill_plan if skill != "dashboard"]
    else:
        skill_plan = tool_skill_plan or fallback_skill_plan
    if not skill_plan:
        skill_plan = ["analysis"]

    objective_plan = _dedupe_strings([objective for block_id in block_ids for objective in BLOCK_OBJECTIVES.get(block_id, [])])
    if not objective_plan:
        objective_plan = ["Produce a defensible recommendation with explicit assumptions and next steps."]

    artifact_refs = _dedupe_strings(
        [str(artifact.get("name", "")).strip() for artifact in artifacts if str(artifact.get("name", "")).strip()]
        + [dataset.name for dataset in datasets]
    )

    return CompiledCaseBlueprint(
        template_id=template_id,
        block_ids=block_ids,
        tool_ids=tool_ids,
        workspace_modes=workspace_modes,
        deliverable_types=deliverable_types,
        rubric_dimensions=rubric_dimensions,
        datasets=datasets,
        parts=parts,
        artifacts=artifacts,
        assessment_format=assessment_format,
        skill_plan=skill_plan,
        objective_plan=objective_plan,
        artifact_refs=artifact_refs,
        validation_errors=_dedupe_strings(validation_errors),
        validation_warnings=_dedupe_strings(validation_warnings),
    )


def hydrate_case_blueprint(case: CaseSpec, *, validated: bool | None = None) -> CaseSpec:
    compiled = compile_case_blueprint(case)
    if validated is None:
        validated = (
            case.blueprint_validation.status == "validated"
            or case.status == "validated"
        ) and not compiled.validation_errors

    next_status = case.status
    if next_status != "archived":
        next_status = "validated" if validated and not compiled.validation_errors else "draft"

    validation = CaseBlueprintValidation(
        status="validated" if validated and not compiled.validation_errors else "draft",
        errors=compiled.validation_errors,
        warnings=compiled.validation_warnings,
        validated_at=_now() if validated and not compiled.validation_errors else None,
    )

    return case.model_copy(
        update={
            "artifacts": compiled.artifacts,
            "allowed_tools": compiled.tool_ids,
            "simulator_template_id": compiled.template_id,
            "simulator_block_ids": compiled.block_ids,
            "simulator_tool_ids": compiled.tool_ids,
            "status": next_status,
            "assessment_format": compiled.assessment_format,
            "datasets": compiled.datasets,
            "parts": compiled.parts,
            "blueprint_summary": compiled.summary(),
            "blueprint_validation": validation,
            "updated_at": _now(),
        }
    )


def validate_case_blueprint(case: CaseSpec) -> CaseSpec:
    compiled = compile_case_blueprint(case)
    if compiled.validation_errors:
        raise ValueError("; ".join(compiled.validation_errors))
    return hydrate_case_blueprint(case, validated=True)
