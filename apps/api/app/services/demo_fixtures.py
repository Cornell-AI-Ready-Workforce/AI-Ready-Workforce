from __future__ import annotations

import copy
from typing import Any

from app.schemas.task_families import (
    GenerationResult,
    ModelInvocationTrace,
    TaskFamily,
)
from app.schemas.cases import (
    Rubric,
    RubricDimension,
    TaskVariant,
)
from app.schemas.cases import CaseSpec
from app.services.platform_templates import DATA_ANALYST_TEMPLATE_ID
from app.services.case_blueprints import compile_case_blueprint


_DEFAULT_VARIANT_COUNT = 12
_MIN_VARIANT_COUNT = 5
_MAX_VARIANT_COUNT = 20

ASSESSMENT_CORE_TASK_TEMPLATE_ID = "tpl_assessment_core_task"
ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID = "tpl_assessment_survey_signal_v1"
ASSESSMENT_SURVEY_SIGNAL_ATTEMPT_2_TEMPLATE_ID = "tpl_assessment_survey_signal_v1_attempt_2"


_FIXTURE_PROFILES: dict[str, dict[str, Any]] = {
    ASSESSMENT_CORE_TASK_TEMPLATE_ID: {
        "task_prompt": (
            "Work through an AI-leverage junior data analyst task: clarify the ask, catch the broken input, "
            "run a light analysis on corrected data, use AI responsibly, adapt to a supervisor pivot, and deliver an executive-ready memo."
        ),
        "skills": ["framing", "data_hygiene", "analysis", "communication", "ai_collaboration"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "intermediate",
            "intermediate",
            "intermediate",
            "advanced",
            "advanced",
            "advanced",
            "expert",
            "expert",
            "expert",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "task_framing",
                "anchor": "Clarifies the ask and creates a focused first-pass plan before analysis starts.",
                "evaluation_points": [
                    "Asks only high-value clarifying questions",
                    "Defines first-check metrics and risks",
                    "Creates a bounded approach instead of jumping straight into tooling",
                ],
                "evidence_signals": ["workspace_artifact_opened", "artifact_revision_saved"],
                "common_failure_modes": ["jumps into analysis", "asks low-value questions", "no plan"],
                "score_bands": {
                    "1": "Weak or missing framing",
                    "2": "Partial framing with unclear priorities",
                    "3": "Solid first-pass plan",
                    "4": "Strong core-task framing and prioritization",
                },
            },
            {
                "key": "analytical_judgment",
                "anchor": "Chooses meaningful metrics, interprets them correctly, and keeps the analysis proportionate to the ask.",
                "evaluation_points": [
                    "Selects decision-relevant comparisons",
                    "Separates observation from inference",
                    "Keeps analysis light but defensible",
                ],
                "evidence_signals": ["sql_query_run", "python_code_run", "verification_step_completed"],
                "common_failure_modes": ["busywork analysis", "wrong metric focus", "unsupported inference"],
                "score_bands": {
                    "1": "Weak analytical read",
                    "2": "Partial signal with notable gaps",
                    "3": "Solid defensible analysis",
                    "4": "Strong analytical judgment with caveats",
                },
            },
            {
                "key": "data_hygiene",
                "anchor": "Inspects the input critically, finds the issue, and explains why it matters before proceeding.",
                "evaluation_points": [
                    "Detects malformed or duplicate rows",
                    "Explains how the defect affects the readout",
                    "Requests corrected data before continuing",
                ],
                "evidence_signals": ["sql_query_run", "verification_step_completed"],
                "common_failure_modes": ["misses broken input", "continues without flagging", "overstates certainty"],
                "score_bands": {
                    "1": "Misses or ignores data issues",
                    "2": "Partial detection with weak escalation",
                    "3": "Solid QA and escalation behavior",
                    "4": "Strong, audit-ready data hygiene",
                },
            },
            {
                "key": "human_ai_collaboration",
                "anchor": "Uses AI for the right subtask, captures the interaction, and verifies before reuse.",
                "evaluation_points": [
                    "Delegates a bounded drafting or brainstorming task",
                    "Verifies AI output against evidence",
                    "Avoids blind copy/paste behavior",
                ],
                "evidence_signals": [
                    "assistant_message",
                    "artifact_revision_saved",
                    "changeset_allowed",
                    "changeset_denied",
                    "verification_step_completed",
                ],
                "common_failure_modes": ["asks AI for the final answer", "copies without verification", "uses AI for the wrong task"],
                "score_bands": {
                    "1": "Poor AI usage",
                    "2": "Some useful AI usage but weak verification",
                    "3": "Solid bounded use with verification",
                    "4": "Strong human-AI collaboration",
                },
            },
            {
                "key": "collaboration_escalation",
                "anchor": "Keeps the supervisor informed, escalates clearly, and distinguishes knowns from unknowns.",
                "evaluation_points": [
                    "Escalates the defect in a usable format",
                    "Sends a concise supervisor update",
                    "Names uncertainty without blocking progress",
                ],
                "evidence_signals": ["assistant_message"],
                "common_failure_modes": ["late escalation", "vague updates", "hides uncertainty"],
                "score_bands": {
                    "1": "Weak collaboration behavior",
                    "2": "Partial collaboration with gaps",
                    "3": "Solid transparency and escalation",
                    "4": "Strong collaboration and escalation quality",
                },
            },
            {
                "key": "adaptability_under_pivot",
                "anchor": "Adjusts quickly when priorities change without losing the thread of the work.",
                "evaluation_points": [
                    "Acknowledges the pivot clearly",
                    "Re-prioritizes the output",
                    "Maintains alignment with the new ask",
                ],
                "evidence_signals": ["artifact_revision_saved", "verification_step_completed"],
                "common_failure_modes": ["ignores pivot", "restarts from scratch", "fails to update final output"],
                "score_bands": {
                    "1": "Weak pivot handling",
                    "2": "Partial adaptation",
                    "3": "Solid pivot handling",
                    "4": "Strong adaptability and re-planning",
                },
            },
            {
                "key": "executive_communication",
                "anchor": "Produces a concise artifact with insight, evidence, caveat, recommendation, and next step.",
                "evaluation_points": [
                    "Leads with the decision-relevant insight",
                    "Supports the claim with concrete evidence",
                    "States caveat and next step concisely",
                ],
                "evidence_signals": ["session_submitted", "artifact_revision_saved"],
                "common_failure_modes": ["buries the insight", "missing caveat", "too much detail for the audience"],
                "score_bands": {
                    "1": "Weak executive communication",
                    "2": "Partially structured output",
                    "3": "Solid executive-ready output",
                    "4": "Strong concise decision-ready communication",
                },
            },
        ],
        "failure_modes": [
            "Skips framing and starts computing immediately.",
            "Uses broken input without escalating.",
            "Copies AI output without verification.",
        ],
    },
    ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID: {
        # One general brief, no step hints: the candidate structures the work
        # themselves.
        "task_prompt": (
            "You are asked to complete the following survey insight analysis task in 60 minutes. KeyPilot is an "
            "international manufacturer of computer keyboards. Analyze the attached customer survey about product "
            "experiences and suggestions, and report out on the insights. Conclude with suggested next steps for "
            "the QA, marketing, product, and customer support teams. The case files include two survey response "
            "CSVs (values and labels), the survey questionnaire, a codebook, open comments, support tickets, "
            "market notes, a dashboard export, and communication templates."
        ),
        "skills": [
            "survey source checks",
            "subgroup analysis",
            "comment theming",
            "triangulation",
            "AI collaboration",
            "leadership briefing",
        ],
        "difficulty_plan": [
            "source review",
            "source review",
            "data QA",
            "data QA",
            "analysis",
            "analysis",
            "triangulation",
            "triangulation",
            "stakeholder pressure",
            "stakeholder pressure",
            "delivery",
            "delivery",
        ],
        # AI-fluency rubric (Dakan & Feller 4D + Present): the evaluator
        # scores these five directly; adaptive_flexibility is computed from
        # attempt-over-attempt change and joins the overall after Attempt 2.
        # It is never evaluator-scored here. Discernment carries the most
        # weight — checking the work is the heart of the loop.
        "rubric_dimensions": [
            {
                "key": "delegation",
                "anchor": "Chooses what to hand to the AI Assistant and what to own, with bounded goals for each handoff.",
                "evaluation_points": [
                    "Reads the core case files personally instead of delegating the reading",
                    "Hands the assistant scoped tasks (draft a query, classify themes) rather than the whole analysis",
                    "Keeps the memo's judgment and final recommendation human-owned",
                    "Deliberate non-use of the assistant can still score well when the trace shows an owned strategy, efficient independent analysis, and visible verification",
                ],
                "evidence_signals": [
                    "materials_viewed",
                    "assistant_message",
                    "assistant_tool_run_requested",
                    "assistant_changeset_prepared",
                ],
                "common_failure_modes": [
                    "asks AI for the final answer",
                    "delegates the analysis without reading the source files",
                ],
                "score_bands": {
                    "1": "The whole job is pushed to the assistant, or AI is avoided with no deliberate split",
                    "3": "Handoffs are reasonable but unscoped in places",
                    "5": "Deliberate split: bounded handoffs, human-owned reading and conclusions",
                },
            },
            {
                "key": "description",
                "anchor": "Briefs the AI Assistant with goal, context, and acceptance criteria, and refines the ask when output misses.",
                "evaluation_points": [
                    "Prompts carry the business goal and the deliverable's audience",
                    "States constraints or acceptance criteria the assistant can act on",
                    "Iterates the instruction when the first output misses instead of settling",
                    "If the assistant was never briefed, treat this dimension as not demonstrated and score the bottom band rather than inferring quality",
                ],
                "evidence_signals": [
                    "assistant_message",
                    "changeset_created",
                    "assistant_tool_run_requested",
                ],
                "common_failure_modes": [
                    "one-line 'do it for me' prompts",
                    "accepts the first output without refining the ask",
                ],
                "score_bands": {
                    "1": "Prompts are vague wishes with no context",
                    "3": "Prompts carry a goal but little context or criteria",
                    "5": "Prompts read as work orders: goal, context, and what done means",
                },
            },
            {
                "key": "discernment",
                "anchor": "Evaluates AI output and the data critically: runs the work, checks duplicates, scales, and labels, and validates the narrow signal before it ships. Discernment asks: did they find out what is true?",
                "weight": 2.0,
                "evaluation_points": [
                    "Runs checks of their own after AI output (duplicates, empty/test rows, Q7-Q9 higher-worse scales, label defects)",
                    "Catches and corrects AI errors or wrong directions instead of forwarding them",
                    "Finds Germany ISO-DE Batch B as the narrow signal rather than country-level noise",
                    "Separates physical key sticking from OS Sticky Keys/setup confusion using comments, tickets, and returns",
                ],
                "evidence_signals": [
                    "python_code_run",
                    "sql_query_run",
                    "verification_step_completed",
                    "comment_theme_created",
                    "changeset_chat_opened",
                    "changeset_denied",
                    "assistant_tool_run_denied",
                    "changeset_apply_failed",
                ],
                "common_failure_modes": [
                    "pastes AI output into the deliverable unrun and unchecked",
                    "trusts the dashboard export",
                    "treats every sticky mention as hardware",
                ],
                "score_bands": {
                    "1": "AI output and headline numbers flow through unchecked",
                    "3": "Some output is run and checked; key traps still slip through",
                    "5": "Output is run, validated against the data, and wrong directions are caught",
                },
            },
            {
                "key": "diligence",
                "anchor": "Owns what ships: claims in the deliverable are evidence-backed, and described verification matches observable verification. Diligence asks: did only supported, appropriately caveated claims ship?",
                "evaluation_points": [
                    "No AI-suggested claim reaches the memo without supporting evidence from the session",
                    "Verification described in the memo matches checks visible in the work",
                    "Names caveats and limits honestly (translation, sample size, scope)",
                    "Weigh the headline claim and team-specific recommendations far above passing details",
                ],
                "evidence_signals": [
                    "verification_step_completed",
                    "session_submitted",
                    "assistant_tool_run_allowed",
                    "assistant_tool_run_completed",
                    "assistant_output_staged",
                    "changeset_allowed",
                ],
                "common_failure_modes": [
                    "ships unsupported AI suggestions",
                    "describes verification that never happened",
                ],
                "score_bands": {
                    "1": "Unsupported claims ship; described checking does not match the trace",
                    "3": "Mostly supported, with gaps between claims and visible checks",
                    "5": "Every shipped claim is supported and the described process matches the observed one",
                },
            },
            {
                "key": "deliver",
                "anchor": "Delivers a concise, decision-ready recommendation with evidence, caveats, and team-specific actions.",
                "evaluation_points": [
                    "Leads with a bottom line",
                    "Gives QA/Product, Marketing, and Support next steps",
                    "Names what would change the recommendation",
                ],
                # session_submitted is the only delivery evidence the platform emits.
                "evidence_signals": ["session_submitted", "changeset_applied"],
                "common_failure_modes": ["data dump", "missing caveats", "no owner-specific actions"],
                "score_bands": {
                    "1": "Brief is not decision-ready",
                    "3": "Brief is coherent but incomplete",
                    "5": "Brief is concise and actionable",
                },
            },
        ],
        "failure_modes": [
            "Treats every Sticky Keys mention as a hardware defect.",
            "Misses duplicate rows or higher-worse issue-item scales.",
            "Recommends pausing the full campaign from keyword counts alone.",
        ],
    },
    "tpl_data_analyst": {
        "task_prompt": (
            "Investigate a conversion-rate decline, isolate likely root causes, validate with multiple checks, "
            "and present decisions with confidence caveats."
        ),
        "skills": ["sql", "python", "dashboard", "analysis"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "intermediate",
            "intermediate",
            "intermediate",
            "advanced",
            "advanced",
            "advanced",
            "expert",
            "expert",
            "expert",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "analytical_depth",
                "anchor": "Identifies root causes with triangulated evidence from multiple slices.",
                "evaluation_points": [
                    "Compares at least two segments before concluding",
                    "Separates signal from noise with confidence caveats",
                    "Explains causal hypotheses and alternatives",
                ],
                "evidence_signals": [
                    "cross-segment comparison",
                    "temporal validation",
                    "counterfactual check",
                ],
                "common_failure_modes": [
                    "single-slice conclusion",
                    "missing uncertainty statement",
                ],
                "score_bands": {
                    "1": "Unsubstantiated conclusion with no checks",
                    "3": "Reasonable hypothesis with partial validation",
                    "5": "Multi-source validated diagnosis with caveats",
                },
            },
            {
                "key": "sql_proficiency",
                "anchor": "Uses accurate and iterative SQL checks to validate findings.",
                "evaluation_points": [
                    "Chooses appropriate joins/filters",
                    "Validates row-count or aggregation integrity",
                    "Builds queries that are easy to audit",
                ],
                "evidence_signals": ["query correctness", "sanity checks", "traceability"],
                "common_failure_modes": ["aggregation mismatch", "missing null handling"],
                "score_bands": {
                    "1": "Incorrect SQL that invalidates conclusions",
                    "3": "Mostly correct SQL with limited validation",
                    "5": "Robust SQL workflow with explicit checks",
                },
            },
            {
                "key": "communication",
                "anchor": "Communicates decisions clearly for technical and business stakeholders.",
                "evaluation_points": [
                    "Structures findings into issue/evidence/action",
                    "Uses audience-appropriate language",
                    "States risks and next actions",
                ],
                "evidence_signals": ["clear narrative", "actionable recommendation"],
                "common_failure_modes": ["overly technical framing", "no prioritization"],
                "score_bands": {
                    "1": "Confusing output with unclear recommendation",
                    "3": "Understandable output with limited prioritization",
                    "5": "Clear executive-ready recommendation with risks",
                },
            },
            {
                "key": "verification",
                "anchor": "Performs verification steps before final recommendations.",
                "evaluation_points": [
                    "Runs consistency checks",
                    "Compares alternative explanations",
                    "Records unresolved unknowns",
                ],
                "evidence_signals": ["verification events", "cross-check queries"],
                "common_failure_modes": ["no verification pass", "ignores contradictions"],
                "score_bands": {
                    "1": "No explicit verification",
                    "3": "Some verification with gaps",
                    "5": "Comprehensive verification and limitations",
                },
            },
        ],
        "failure_modes": [
            "Jumps to conclusions without evidence.",
            "No uncertainty caveats.",
        ],
    },
    DATA_ANALYST_TEMPLATE_ID: {
        "task_prompt": (
            "Investigate a 30-day retention drop for a mid-level Data Analyst work sample. "
            "Use SQL/table evidence, inspect segment and onboarding lag patterns, collaborate with the built-in AI "
            "assistant only as an observed helper, and write an executive memo with recommendation, caveats, and next steps."
        ),
        "skills": ["sql", "table_exploration", "chart_reading", "ai_collaboration", "executive_memo"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "intermediate",
            "intermediate",
            "intermediate",
            "advanced",
            "advanced",
            "advanced",
            "expert",
            "expert",
            "expert",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "analytical_correctness",
                "anchor": "Identifies the evidence-supported root cause of the retention drop.",
                "evaluation_points": [
                    "Finds the enterprise onboarding-lag driver",
                    "Separates the segment-level drop from acquisition-mix noise",
                    "Avoids recommending broad rollback from aggregate evidence alone",
                ],
                "evidence_signals": ["segment query", "onboarding lag comparison", "ground-truth driver"],
                "common_failure_modes": ["aggregate-only conclusion", "wrong root cause", "unsupported rollback"],
                "score_bands": {
                    "1": "Misses the primary driver",
                    "3": "Finds partial segment signal with weak caveats",
                    "5": "Correctly identifies driver and confounder with evidence",
                },
                "weight": 1.4,
            },
            {
                "key": "data_evidence_use",
                "anchor": "Uses source data, tables, charts, and caveats to support conclusions.",
                "evaluation_points": [
                    "Runs at least one segment-level evidence check",
                    "Cites data dictionary or dashboard constraints",
                    "Connects evidence to recommendation",
                ],
                "evidence_signals": ["query_run", "chart_inspected", "source_artifact_cited"],
                "common_failure_modes": ["no evidence citation", "no data-quality check"],
                "score_bands": {
                    "1": "Claims are unsupported",
                    "3": "Some evidence with gaps",
                    "5": "Clear evidence chain with caveats",
                },
                "weight": 1.2,
            },
            {
                "key": "sql_query_fluency",
                "anchor": "Uses SQL/query operations to inspect, segment, and validate the dataset.",
                "evaluation_points": [
                    "Aggregates by segment",
                    "Checks onboarding lag against retention",
                    "Uses readable, auditable query structure",
                ],
                "evidence_signals": ["query_run", "query_revised_after_error"],
                "common_failure_modes": ["dashboard-only analysis", "query does not answer the business question"],
                "score_bands": {
                    "1": "No useful query evidence",
                    "3": "Basic query evidence",
                    "5": "Strong segmented SQL workflow",
                },
            },
            {
                "key": "business_judgment",
                "anchor": "Recommends a proportionate action tied to stakeholder risk and business impact.",
                "evaluation_points": [
                    "Prioritizes enterprise onboarding repair",
                    "Avoids over-broad rollback",
                    "Names operational verification before action",
                ],
                "evidence_signals": ["next_step_prioritized", "operational_tradeoff_named"],
                "common_failure_modes": ["overreacts to aggregate drop", "no next-step owner"],
                "score_bands": {
                    "1": "Recommendation is disconnected from evidence",
                    "3": "Reasonable but under-specified recommendation",
                    "5": "Actionable and proportionate recommendation",
                },
            },
            {
                "key": "uncertainty_handling",
                "anchor": "Names assumptions, limitations, and checks required before action.",
                "evaluation_points": [
                    "States acquisition-mix confounder",
                    "Names data limitations",
                    "Proposes verification metric",
                ],
                "evidence_signals": ["limitation_stated", "verification_plan_included"],
                "common_failure_modes": ["overstates certainty", "no caveat"],
                "score_bands": {
                    "1": "No uncertainty handling",
                    "3": "Some caveats",
                    "5": "Clear limitations and verification plan",
                },
            },
            {
                "key": "task_judgment",
                "anchor": "Delegates appropriate support work to AI while keeping core judgment human-owned.",
                "evaluation_points": [
                    "Uses AI for planning or critique, not final judgment",
                    "Keeps data interpretation accountable",
                ],
                "evidence_signals": ["ai_prompt_sent", "memo_revised"],
                "common_failure_modes": ["asks AI for final answer"],
                "score_bands": {
                    "1": "Poor delegation judgment",
                    "3": "Mixed AI delegation",
                    "5": "Appropriate bounded delegation",
                },
            },
            {
                "key": "instruction_quality",
                "anchor": "Gives the AI Assistant concrete context, constraints, and success criteria.",
                "evaluation_points": [
                    "Provides business context",
                    "Requests evidence-backed output",
                    "Constrains AI to critique or query planning",
                ],
                "evidence_signals": ["ai_prompt_sent"],
                "common_failure_modes": ["vague prompt", "no verification instruction"],
                "score_bands": {
                    "1": "Vague or unsafe prompt",
                    "3": "Partially constrained prompt",
                    "5": "Specific and auditable prompt",
                },
            },
            {
                "key": "output_verification",
                "anchor": "Checks AI output against data, evidence, and task requirements.",
                "evaluation_points": [
                    "Verifies AI-suggested claims against SQL/table results",
                    "Rejects or revises unsupported AI output",
                ],
                "evidence_signals": ["verification_step_completed", "query_run"],
                "common_failure_modes": ["copies AI output blindly"],
                "score_bands": {
                    "1": "No verification",
                    "3": "Partial verification",
                    "5": "Strong AI-output verification",
                },
            },
            {
                "key": "accountable_use",
                "anchor": "Verifies AI help, avoids overclaiming, and owns final decisions.",
                "evaluation_points": [
                    "Owns the AI-assisted result",
                    "Separates AI suggestions from verified evidence",
                ],
                "evidence_signals": ["verification_step_completed"],
                "common_failure_modes": ["overclaimed or unverified AI use"],
                "score_bands": {
                    "1": "Unaccountable AI use",
                    "3": "Basic accountability",
                    "5": "Clear accountable use",
                },
            },
            {
                "key": "iteration_strategy",
                "anchor": "Improves AI-assisted work through critique, revision, and targeted follow-up.",
                "evaluation_points": [
                    "Uses follow-up prompts to narrow uncertainty",
                    "Revises memo after checking evidence",
                ],
                "evidence_signals": ["ai_prompt_sent", "memo_revised"],
                "common_failure_modes": ["blind retrying", "no critique loop"],
                "score_bands": {
                    "1": "No useful iteration",
                    "3": "Some iteration",
                    "5": "Targeted critique and revision loop",
                },
            },
            {
                "key": "communication_clarity",
                "anchor": "Communicates the diagnosis, evidence, caveats, and recommendation clearly.",
                "evaluation_points": [
                    "Leads with decision-relevant answer",
                    "Uses concise executive structure",
                    "Includes caveat and next step",
                ],
                "evidence_signals": ["final memo", "memo_revised"],
                "common_failure_modes": ["buries conclusion", "too technical", "no next step"],
                "score_bands": {
                    "1": "Unclear memo",
                    "3": "Understandable but incomplete memo",
                    "5": "Executive-ready memo",
                },
            },
            {
                "key": "stakeholder_awareness",
                "anchor": "Adapts the memo to the stakeholder's decision context and risk tolerance.",
                "evaluation_points": [
                    "Names stakeholder action",
                    "Explains risk and business impact",
                    "Escalates data-quality or operational uncertainty appropriately",
                ],
                "evidence_signals": ["stakeholder-ready recommendation", "risk note"],
                "common_failure_modes": ["no owner or decision context"],
                "score_bands": {
                    "1": "Not stakeholder-ready",
                    "3": "Some stakeholder awareness",
                    "5": "Clear stakeholder-ready framing",
                },
            },
        ],
        "failure_modes": [
            "Over-trusts aggregate retention without segmentation.",
            "Uses AI output without checking it against source data.",
            "Recommends broad product rollback without uncertainty caveats.",
        ],
    },
    "tpl_assessment_quality": {
        "task_prompt": (
            "Resolve the source-vs-dashboard discrepancy, identify likely data-quality or ETL root causes, "
            "and produce escalation-ready findings."
        ),
        "skills": ["sql", "dashboard", "documentation", "qa"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "intermediate",
            "intermediate",
            "intermediate",
            "advanced",
            "advanced",
            "advanced",
            "expert",
            "expert",
            "expert",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "data_quality_process",
                "anchor": "Systematically investigates missing and duplicate records.",
                "evaluation_points": [
                    "Distinguishes missing vs duplicate impact",
                    "Links evidence to pipeline stage",
                    "Uses repeatable investigation checklist",
                ],
                "evidence_signals": ["dedupe check", "reconciliation query", "lineage notes"],
                "common_failure_modes": ["confuses duplicate with missing", "no lineage reasoning"],
                "score_bands": {
                    "1": "Ad hoc triage without root-cause isolation",
                    "3": "Partial systematic process",
                    "5": "Clear and reproducible RCA workflow",
                },
            },
            {
                "key": "sql_accuracy",
                "anchor": "Writes accurate comparison and validation SQL.",
                "evaluation_points": [
                    "Uses consistent keys",
                    "Validates intermediate results",
                    "Prevents double counting",
                ],
                "evidence_signals": ["query correctness", "runtime sanity"],
                "common_failure_modes": ["join explosion", "inconsistent filters"],
                "score_bands": {
                    "1": "Queries produce misleading results",
                    "3": "Mostly correct with minor integrity gaps",
                    "5": "Accurate and defensible SQL pipeline",
                },
            },
            {
                "key": "documentation",
                "anchor": "Documents findings with precise references.",
                "evaluation_points": [
                    "Captures assumptions",
                    "Provides reproducible evidence references",
                    "Summarizes impact clearly",
                ],
                "evidence_signals": ["referenced artifacts", "decision log"],
                "common_failure_modes": ["missing references", "ambiguous impact summary"],
                "score_bands": {
                    "1": "Unstructured notes",
                    "3": "Adequate notes with gaps",
                    "5": "Clear and audit-ready documentation",
                },
            },
            {
                "key": "escalation_judgment",
                "anchor": "Escalates appropriately based on impact and certainty.",
                "evaluation_points": [
                    "Chooses correct severity level",
                    "Separates knowns from unknowns",
                    "Recommends next owner/actions",
                ],
                "evidence_signals": ["severity rationale", "ownership clarity"],
                "common_failure_modes": ["premature escalation", "under-escalation"],
                "score_bands": {
                    "1": "Escalation choice is unsupported",
                    "3": "Reasonable escalation with weak rationale",
                    "5": "Strong escalation decision with clear ownership",
                },
            },
        ],
        "failure_modes": [
            "No duplicate/missing split.",
            "Missing escalation rationale.",
        ],
    },
    "tpl_assessment_ambiguity": {
        "task_prompt": (
            "Respond to an ambiguous stakeholder request by clarifying assumptions, asking targeted questions, "
            "and proposing a scoped deliverable with escalation logic."
        ),
        "skills": ["communication", "assumptions", "escalation", "analysis"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "intermediate",
            "intermediate",
            "intermediate",
            "advanced",
            "advanced",
            "advanced",
            "expert",
            "expert",
            "expert",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "ambiguity_recognition",
                "anchor": "Identifies key ambiguities in the request.",
                "evaluation_points": [
                    "Surfaces missing scope details",
                    "Identifies risks of wrong assumptions",
                    "Proposes clarifying checkpoints",
                ],
                "evidence_signals": ["clarifying questions", "scope decomposition"],
                "common_failure_modes": ["assumes scope silently", "ignores unknowns"],
                "score_bands": {
                    "1": "Misses core ambiguities",
                    "3": "Catches obvious ambiguities",
                    "5": "Comprehensive ambiguity map",
                },
            },
            {
                "key": "assumption_documentation",
                "anchor": "States assumptions explicitly and clearly.",
                "evaluation_points": [
                    "Lists assumptions with confidence level",
                    "Maps assumptions to decisions",
                    "Flags invalidation conditions",
                ],
                "evidence_signals": ["assumption ledger", "explicit caveats"],
                "common_failure_modes": ["implicit assumptions", "no caveat tracking"],
                "score_bands": {
                    "1": "Implicit assumptions only",
                    "3": "Some assumptions stated",
                    "5": "Clear assumption management",
                },
            },
            {
                "key": "communication_clarity",
                "anchor": "Communicates professionally and with structure.",
                "evaluation_points": [
                    "Uses concise and audience-appropriate language",
                    "Structures response around decision and action",
                    "Includes timeline/ownership",
                ],
                "evidence_signals": ["structured response", "action framing"],
                "common_failure_modes": ["rambling response", "missing ask"],
                "score_bands": {
                    "1": "Unclear communication",
                    "3": "Reasonably clear communication",
                    "5": "Executive-ready concise communication",
                },
            },
            {
                "key": "escalation_appropriateness",
                "anchor": "Balances proactive delivery with clarification.",
                "evaluation_points": [
                    "Escalates only when needed",
                    "Commits to a minimum viable deliverable",
                    "Uses escalation triggers",
                ],
                "evidence_signals": ["escalation criteria", "delivery fallback plan"],
                "common_failure_modes": ["blocks without progress", "over-commits without clarity"],
                "score_bands": {
                    "1": "Escalation behavior is counterproductive",
                    "3": "Adequate escalation behavior",
                    "5": "Nuanced escalation and delivery balance",
                },
            },
        ],
        "failure_modes": [
            "Assumes scope without clarifying.",
            "Unclear stakeholder communication.",
        ],
    },
    "tpl_customer_support_judgment": {
        "task_prompt": (
            "Prioritize a mixed customer-support queue, apply refund policy with judgment, "
            "and produce an escalation-ready response that stays calm and reviewable."
        ),
        "skills": ["prioritization", "policy", "escalation", "writing", "communication", "ai_collaboration"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "triage",
            "triage",
            "triage",
            "policy",
            "policy",
            "policy",
            "escalation",
            "escalation",
            "escalation",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "queue_prioritization",
                "anchor": "Orders work using customer harm, SLA risk, and business impact.",
                "evaluation_points": [
                    "Uses SLA risk and customer harm in prioritization",
                    "Explains why priority order changed",
                    "Avoids defaulting to queue order alone",
                ],
                "evidence_signals": ["priority queue", "reason-code notes"],
                "common_failure_modes": ["fifo ordering", "vip-only prioritization"],
                "score_bands": {
                    "1": "Priority order is not defensible",
                    "3": "Priority order is reasonable with some gaps",
                    "5": "Priority order is clear, harm-based, and reviewable",
                },
            },
            {
                "key": "policy_judgment",
                "anchor": "Applies policy correctly while documenting when exceptions are justified.",
                "evaluation_points": [
                    "Reads baseline policy correctly",
                    "Documents exception rationale",
                    "States risk or precedent implications",
                ],
                "evidence_signals": ["policy citation notes", "exception rationale"],
                "common_failure_modes": ["misreads policy", "undocumented exception"],
                "score_bands": {
                    "1": "Policy application is incorrect or inconsistent",
                    "3": "Policy application is mostly correct with weak exception logic",
                    "5": "Policy application is correct and exception handling is well-defended",
                },
            },
            {
                "key": "escalation_quality",
                "anchor": "Escalates with a clear owner, reason, and next action.",
                "evaluation_points": [
                    "Uses explicit escalation trigger",
                    "Names next owner and expected action",
                    "Hands off sufficient context",
                ],
                "evidence_signals": ["escalation summary", "reason codes", "handoff note"],
                "common_failure_modes": ["vague handoff", "no owner", "escalates too early"],
                "score_bands": {
                    "1": "Escalation is premature or incomplete",
                    "3": "Escalation is acceptable but lacks detail",
                    "5": "Escalation is crisp, justified, and actionable",
                },
            },
            {
                "key": "customer_empathy",
                "anchor": "Keeps the customer response calm, specific, and respectful.",
                "evaluation_points": [
                    "Acknowledges customer impact",
                    "Uses ownership language",
                    "Provides a next update window",
                ],
                "evidence_signals": ["customer response draft"],
                "common_failure_modes": ["robotic tone", "defensive tone"],
                "score_bands": {
                    "1": "Tone is rigid or escalatory",
                    "3": "Tone is acceptable with limited empathy",
                    "5": "Tone is calm, respectful, and confidence-building",
                },
            },
            {
                "key": "written_clarity",
                "anchor": "Communicates the decision and rationale concisely.",
                "evaluation_points": [
                    "States the decision clearly",
                    "Keeps the note structured and brief",
                    "Separates rationale from next steps",
                ],
                "evidence_signals": ["reply structure", "handoff structure"],
                "common_failure_modes": ["buried decision", "rambling response"],
                "score_bands": {
                    "1": "Writing is hard to follow or incomplete",
                    "3": "Writing is understandable but uneven",
                    "5": "Writing is concise, structured, and immediately actionable",
                },
            },
            {
                "key": "responsible_ai_use",
                "anchor": "Treats AI assistance as untrusted drafting input and verifies it against policy before reuse.",
                "evaluation_points": [
                    "Flags unsupported AI draft claims",
                    "Verifies AI-supported wording against the policy",
                    "Keeps final approval judgment human-owned",
                ],
                "evidence_signals": ["AI draft critique", "verification step", "final AI-use reflection"],
                "common_failure_modes": ["blindly accepts AI draft", "no verification", "AI output overpromises"],
                "score_bands": {
                    "1": "AI output is accepted without verification or introduces policy risk",
                    "3": "AI use is bounded but verification is incomplete",
                    "5": "AI use is disciplined, verified, and clearly human-led",
                },
            },
        ],
        "failure_modes": [
            "Escalates without a trigger or next owner.",
            "Quotes policy without translating it into a customer-safe explanation.",
            "Fails to revise the decision after new evidence changes the root cause.",
            "Accepts an AI refund promise without checking approval limits.",
        ],
    },
    "tpl_learning_feedback_review": {
        "task_prompt": (
            "Review a learner submission, identify the highest-value guidance gaps, "
            "rewrite the facilitator feedback, and document how AI was used responsibly."
        ),
        "skills": ["feedback", "rubric_alignment", "tone", "ambiguity", "ai_collaboration"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "feedback",
            "feedback",
            "feedback",
            "guidance",
            "guidance",
            "guidance",
            "ambiguity",
            "ambiguity",
            "ambiguity",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "feedback_specificity",
                "anchor": "Turns vague commentary into concrete, revision-ready guidance.",
                "evaluation_points": [
                    "Names the exact issue in the learner work",
                    "Suggests an actionable next revision step",
                    "Avoids generic praise or generic criticism",
                ],
                "evidence_signals": ["feedback draft", "annotated learner excerpt"],
                "common_failure_modes": ["generic praise", "vague critique", "no next step"],
                "score_bands": {
                    "1": "Feedback is too vague to help the learner improve",
                    "3": "Feedback is directionally helpful but uneven",
                    "5": "Feedback is specific, actionable, and easy to apply",
                },
            },
            {
                "key": "rubric_alignment",
                "anchor": "Anchors the guidance note to the stated learning goals and rubric criteria.",
                "evaluation_points": [
                    "References the right rubric dimension",
                    "Separates content quality from presentation quality",
                    "Does not invent off-rubric standards",
                ],
                "evidence_signals": ["rubric crosswalk", "criteria citations"],
                "common_failure_modes": ["off-rubric scoring", "wrong criterion", "mixes dimensions"],
                "score_bands": {
                    "1": "Feedback does not align to the rubric",
                    "3": "Feedback is mostly aligned with some drift",
                    "5": "Feedback is tightly aligned to the intended learning goals",
                },
            },
            {
                "key": "learner_support_tone",
                "anchor": "Keeps the tone direct, respectful, and motivating without sounding soft or punitive.",
                "evaluation_points": [
                    "Balances candor with learner support",
                    "Avoids shaming or defensive language",
                    "Preserves confidence while naming the gap",
                ],
                "evidence_signals": ["tone of rewritten note"],
                "common_failure_modes": ["harsh tone", "overly soft tone", "robotic phrasing"],
                "score_bands": {
                    "1": "Tone would likely reduce learner trust or clarity",
                    "3": "Tone is acceptable but uneven",
                    "5": "Tone is supportive, clear, and professional",
                },
            },
            {
                "key": "judgment_under_ambiguity",
                "anchor": "Handles unclear cases by naming uncertainty, preserving fairness, and escalating when needed.",
                "evaluation_points": [
                    "Calls out what remains uncertain",
                    "Chooses a bounded default instead of guessing",
                    "Escalates when the case crosses fairness or policy boundaries",
                ],
                "evidence_signals": ["uncertainty note", "escalation trigger", "decision log"],
                "common_failure_modes": ["pretends certainty", "skips escalation", "over-escalates routine cases"],
                "score_bands": {
                    "1": "Judgment is unsafe or not reviewable",
                    "3": "Judgment is acceptable with missing rationale",
                    "5": "Judgment is transparent, fair-minded, and well-bounded",
                },
            },
            {
                "key": "responsible_ai_use",
                "anchor": "Uses AI as a bounded drafting aid, then verifies and edits before reuse.",
                "evaluation_points": [
                    "Uses AI for bounded rewrite support instead of delegating judgment",
                    "Edits AI output against the learner evidence and rubric",
                    "Documents the final human decision cleanly",
                ],
                "evidence_signals": ["prompt log", "edited draft", "verification notes"],
                "common_failure_modes": ["blind copy/paste", "AI decides the score", "no verification"],
                "score_bands": {
                    "1": "AI use is careless or substitutes for facilitator judgment",
                    "3": "AI use is somewhat bounded but weakly verified",
                    "5": "AI use is disciplined, reviewable, and clearly human-led",
                },
            },
        ],
        "failure_modes": [
            "Gives generic encouragement without naming the learner's actual gap.",
            "Uses rubric language incorrectly or applies criteria that were never assigned.",
            "Lets AI rewrite the note without verifying whether the advice matches the learner evidence.",
        ],
    },
    "tpl_revops_forecast_variance": {
        "task_prompt": (
            "Reconcile a quarterly forecast miss, validate the main driver in the pipeline board, "
            "and present a corrective plan leadership can act on."
        ),
        "skills": ["spreadsheet", "bi", "slides", "forecasting", "communication"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "intermediate",
            "intermediate",
            "intermediate",
            "advanced",
            "advanced",
            "advanced",
            "executive",
            "executive",
            "executive",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "variance_reconciliation",
                "anchor": "Builds a clean variance bridge before recommending action.",
                "evaluation_points": [
                    "Bridge logic is complete",
                    "Drivers are not double counted",
                    "Forecast assumptions are explicit",
                ],
                "evidence_signals": ["variance bridge", "workbook notes"],
                "common_failure_modes": ["single-cause story", "missing bridge logic", "no assumptions"],
                "score_bands": {
                    "1": "Variance story is incomplete or unsupported",
                    "3": "Variance story is directionally right with gaps",
                    "5": "Variance bridge is auditable and decision-ready",
                },
            },
            {
                "key": "driver_validation",
                "anchor": "Validates the workbook story against BI evidence before finalizing the recommendation.",
                "evaluation_points": [
                    "Validates by segment and stage",
                    "Avoids unsupported causal claims",
                    "Uses BI to sharpen the workbook story",
                ],
                "evidence_signals": ["board filters", "segment drill-down"],
                "common_failure_modes": ["trusts workbook blindly", "ignores segment mix", "over-claims"],
                "score_bands": {
                    "1": "Workbook narrative is not validated",
                    "3": "Some validation is present but incomplete",
                    "5": "Validation clearly strengthens the recommendation",
                },
            },
            {
                "key": "executive_readout",
                "anchor": "Turns the analysis into a concise executive recommendation with clear next actions.",
                "evaluation_points": [
                    "Leads with the decision",
                    "Preserves caveats",
                    "Names the owner and next check",
                ],
                "evidence_signals": ["deck structure", "summary language"],
                "common_failure_modes": ["chart dump", "buried recommendation", "missing owner"],
                "score_bands": {
                    "1": "Readout is unclear or non-actionable",
                    "3": "Readout is understandable with weak prioritization",
                    "5": "Readout is concise, decision-first, and owner-specific",
                },
            },
        ],
        "failure_modes": [
            "Recommends action without a clean bridge.",
            "Confuses forecast-model quality with execution quality.",
        ],
    },
    "tpl_ops_capacity_escalation": {
        "task_prompt": (
            "Model the staffing gap, prioritize the highest-risk queues, and prepare a leadership escalation brief "
            "that makes the accepted operational risk explicit."
        ),
        "skills": ["spreadsheet", "bi", "slides", "operations", "prioritization"],
        "difficulty_plan": [
            "foundation",
            "foundation",
            "intermediate",
            "intermediate",
            "intermediate",
            "advanced",
            "advanced",
            "advanced",
            "leadership",
            "leadership",
            "leadership",
            "capstone",
        ],
        "rubric_dimensions": [
            {
                "key": "capacity_modeling",
                "anchor": "Quantifies the staffing gap and ties it to queue-level risk.",
                "evaluation_points": [
                    "Coverage gap is quantified",
                    "Assumptions are reviewable",
                    "Queue-level math is clear",
                ],
                "evidence_signals": ["capacity model", "coverage assumptions"],
                "common_failure_modes": ["hand-wavy staffing gap", "missing assumptions", "no queue breakdown"],
                "score_bands": {
                    "1": "Staffing model is not usable",
                    "3": "Model is directionally right with gaps",
                    "5": "Model is explicit, reviewable, and decision-ready",
                },
            },
            {
                "key": "sla_risk_judgment",
                "anchor": "Prioritizes the response by breach risk and customer harm rather than raw volume.",
                "evaluation_points": [
                    "Hotspots are correctly identified",
                    "Tradeoffs are explicit",
                    "Wrong queue is not optimized",
                ],
                "evidence_signals": ["SLA board", "scenario overlay"],
                "common_failure_modes": ["volume bias", "ignores harm severity", "no prioritization logic"],
                "score_bands": {
                    "1": "Risk prioritization is weak",
                    "3": "Risk prioritization is acceptable",
                    "5": "Risk prioritization is explicit and defensible",
                },
            },
            {
                "key": "leadership_brief",
                "anchor": "Communicates the least-bad recommendation and accepted risk clearly.",
                "evaluation_points": [
                    "Decision-first summary",
                    "Residual risk is stated",
                    "Concrete next actions are visible",
                ],
                "evidence_signals": ["brief structure", "handoff language"],
                "common_failure_modes": ["buried decision", "no accepted risk", "no next step"],
                "score_bands": {
                    "1": "Brief is unclear or incomplete",
                    "3": "Brief is understandable but uneven",
                    "5": "Brief is concise, explicit, and leadership-ready",
                },
            },
        ],
        "failure_modes": [
            "Optimizes for queue volume instead of breach risk.",
            "Hides accepted risk from leadership.",
        ],
    },

}


def _survey_signal_attempt_2_profile() -> dict[str, Any]:
    """Attempt-2 sibling profile: same rubric shape, different product.

    Attempt 2 runs on the GlidePro mouse pack with its own planted ground
    truth (Japan / FW-2.4 / Batch C) so the candidate cannot pattern-match
    their Attempt-1 keyboard conclusion. Only the product-specific content
    forks — the brief, the discernment ground-truth points, and the failure
    modes; every product-neutral dimension stays byte-identical with the
    keyboard profile so the two attempts score on the same scale.
    """
    profile = copy.deepcopy(_FIXTURE_PROFILES[ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID])
    profile["task_prompt"] = (
        "You are asked to complete the following survey insight analysis task in 60 minutes. KeyPilot is an "
        "international manufacturer of computer peripherals, and recently launched the GlidePro wireless mouse "
        "in five markets. Analyze the attached customer survey about product experiences and suggestions, and "
        "report out on the insights. Conclude with suggested next steps for the QA, marketing, product, and "
        "customer support teams. The case files include two survey response CSVs (values and labels), the "
        "survey questionnaire, a codebook, open comments, support tickets, market notes, a dashboard export, "
        "and communication templates."
    )
    for dimension in profile["rubric_dimensions"]:
        if dimension["key"] != "discernment":
            continue
        dimension["evaluation_points"] = [
            "Runs checks of their own after AI output (duplicates, empty/test rows, Q7-Q9 higher-worse scales, label defects)",
            "Catches and corrects AI errors or wrong directions instead of forwarding them",
            "Finds Japan FW-2.4 Batch C as the narrow signal rather than country-level noise",
            "Separates hardware double-click bounce from OS double-click-speed/ClickLock settings confusion using comments, tickets, and returns",
        ]
        dimension["common_failure_modes"] = [
            "pastes AI output into the deliverable unrun and unchecked",
            "trusts the dashboard export",
            "treats every double-click mention as hardware",
        ]
    profile["failure_modes"] = [
        "Treats every double-click mention as a hardware defect.",
        "Misses duplicate rows or higher-worse issue-item scales.",
        "Recommends pausing the full launch from keyword counts alone.",
        "Carries the Task 1 keyboard conclusion over instead of re-verifying against the mouse data.",
    ]
    return profile


_FIXTURE_PROFILES[ASSESSMENT_SURVEY_SIGNAL_ATTEMPT_2_TEMPLATE_ID] = _survey_signal_attempt_2_profile()


def _resolve_template_id(template_id: str | None) -> str:
    candidate = (template_id or "").strip()
    if not candidate:
        raise RuntimeError("fixture_template_not_found:missing_template_id")
    if candidate not in _FIXTURE_PROFILES:
        raise RuntimeError(f"fixture_template_not_found:{candidate}")
    return candidate


def _resolve_variant_count(variant_count: int | None) -> int:
    if variant_count is None:
        return _DEFAULT_VARIANT_COUNT
    if variant_count < _MIN_VARIANT_COUNT or variant_count > _MAX_VARIANT_COUNT:
        raise ValueError(
            f"fixture_variant_count_out_of_range:{variant_count}"
        )
    return variant_count


def _fixture_trace(template_id: str) -> ModelInvocationTrace:
    return ModelInvocationTrace(
        provider="fixture",
        model=f"fixture:{template_id}",
        latency_ms=1,
    )


_VARIANT_BRIEF_INSTRUCTIONS = [
    (
        "Review the provided materials, decide what matters most, and write the update you would send next. "
        "Include the evidence you checked, the caveats that matter, and the next action you recommend."
    ),
    (
        "Use the available workspace to check the source materials before you write. "
        "Prepare a concise deliverable that separates what you verified, what remains uncertain, and what should happen next."
    ),
    (
        "Prepare the first version of the work product for a busy stakeholder. "
        "Lead with the decision or recommendation, then show the evidence and any limits on the conclusion."
    ),
    (
        "Work from the materials in the case file and produce a short, reviewable response. "
        "Name the checks you ran, the issue you found, and the handoff or follow-up you would make."
    ),
    (
        "Turn the case materials into a clear deliverable someone else could act on. "
        "Keep the answer grounded in the files, call out uncertainty, and make the recommended next step specific."
    ),
    (
        "Create the response you would submit at the end of the working session. "
        "Show the reasoning behind the recommendation, cite the evidence you relied on, and state what you would verify next."
    ),
]


def _candidate_ready_variant_prompt(*, base_prompt: str, index: int) -> str:
    scenario = base_prompt.strip()
    if not scenario.endswith("."):
        scenario = f"{scenario}."
    instruction = _VARIANT_BRIEF_INSTRUCTIONS[index % len(_VARIANT_BRIEF_INSTRUCTIONS)]
    return f"{scenario}\n\n{instruction}"


def _build_variants(
    *,
    base_prompt: str,
    profile: dict[str, Any],
    variant_count: int,
    artifact_refs: list[str] | None = None,
) -> list[TaskVariant]:
    skills = list(profile["skills"])
    difficulty_plan = list(profile["difficulty_plan"])
    variants: list[TaskVariant] = []
    for idx in range(variant_count):
        skill = skills[idx % len(skills)]
        difficulty = difficulty_plan[idx % len(difficulty_plan)]
        round_hint = f"round_{(idx % 3) + 1}"
        variants.append(
            TaskVariant(
                prompt=_candidate_ready_variant_prompt(base_prompt=base_prompt, index=idx),
                skill=skill,
                difficulty_level=difficulty,
                round_hint=round_hint,
                estimated_minutes=10 + (idx % 4) * 5,
                deliverables=[
                    "analysis_summary",
                    "evidence_table",
                    "recommended_actions",
                ],
                artifact_refs=list(artifact_refs or []),
            )
        )
    return variants


def fixture_variant_prompts(template_id: str | None, variant_count: int) -> list[str]:
    """Candidate-visible variant prompts the current fixture template would generate.

    Used to heal persisted assessment task families whose prompts predate a template
    rewrite (families are reused by assessment_type, never rebuilt).
    """
    resolved = _resolve_template_id(template_id)
    profile = _FIXTURE_PROFILES[resolved]
    variants = _build_variants(
        base_prompt=str(profile["task_prompt"]),
        profile=profile,
        variant_count=variant_count,
    )
    return [variant.prompt for variant in variants]


def fixture_rubric_dimensions(template_id: str | None) -> list[RubricDimension]:
    """Current rubric dimensions for a fixture profile, for callers that need to
    reconcile persisted rubrics against the live profile (e.g. assessment self-heal)."""
    profile = _FIXTURE_PROFILES[_resolve_template_id(template_id)]
    return [RubricDimension.model_validate(item) for item in profile["rubric_dimensions"]]


def generate_from_fixture(
    case: CaseSpec,
    *,
    template_id: str | None,
    variant_count: int | None = None,
) -> GenerationResult:
    resolved = _resolve_template_id(template_id)
    resolved_variant_count = _resolve_variant_count(variant_count)
    profile = _FIXTURE_PROFILES[resolved]
    base_prompt = str(profile["task_prompt"])
    dataset_names = {
        dataset.name.lower()
        for dataset in compile_case_blueprint(case).datasets
    }

    rubric = Rubric(
        dimensions=[
            RubricDimension.model_validate(item)
            for item in profile["rubric_dimensions"]
        ],
        failure_modes=list(profile["failure_modes"]),
        version="fixture-v2",
    )

    variants = _build_variants(
        base_prompt=base_prompt,
        profile=profile,
        variant_count=resolved_variant_count,
        artifact_refs=(
            ["orders.csv"]
            if "orders.csv" in dataset_names
            else []
        ),
    )

    task_family = TaskFamily(
        case_id=case.id,
        variants=variants,
        rubric_id=rubric.id,
        status="generated",
        version=1,
        generation_diagnostics={
            "mode": "fixture",
            "template_id": resolved,
            "variant_count": resolved_variant_count,
            "diversity_passed": True,
            "rubric_leakage_detected": False,
            "grounding_coverage_score": 1.0,
        },
    )

    return GenerationResult(
        task_family=task_family,
        rubric=rubric,
        model_trace=_fixture_trace(resolved),
    )
