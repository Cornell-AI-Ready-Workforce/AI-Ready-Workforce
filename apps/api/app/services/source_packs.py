from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from app.schemas.cases import (
    CaseSpec,
)
from app.schemas.source_packs import (
    MockSourcePackCreateRequest,
    SourcePack,
    SourcePackMaterial,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.services.platform_templates import DATA_ANALYST_TEMPLATE_ID, ASSESSMENT_CORE_TASK_TEMPLATE_ID, ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID
from app.repositories.runtime import source_pack_repository


logger = logging.getLogger(__name__)


class SourcePackGateError(ValueError):
    pass


GENERATED_SOURCE_PACK_APPROVER = "system:generator"
GENERATED_SOURCE_PACK_ORIGIN = "generator_intake"
AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN = "authored_manifest"
GOVERNED_DRAFT_SOURCE_PACK_ORIGINS = frozenset(
    {
        GENERATED_SOURCE_PACK_ORIGIN,
        AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN,
    }
)
GENERATED_SOURCE_PACK_PLACEHOLDER_KEY = "is_placeholder"
EVIDENCE_AUDIT_TEMPLATE_ID = "tpl_evidence_audit_v1"
CUSTOMER_SUPPORT_BASELINE_TEMPLATE_ID = "tpl_customer_support_judgment"
CUSTOMER_SUPPORT_BASELINE_HTML_ARTIFACTS = {
    "customer_support_escalation_baseline_v1_1.html",
}


def persist_single_attempt_instrument_pack(
    *,
    task_family: TaskFamily,
    tenant_id: str,
    title: str,
    approved_by: str,
) -> tuple[TaskFamily, SourcePack]:
    """Persist and bind the real SourcePack required by a generated fixture."""
    flow_config = task_family.flow_config
    if flow_config.attempt_mode != "single_attempt" or len(flow_config.attempts) != 1:
        raise SourcePackGateError("single_attempt_instrument_pack_flow_required")
    if not task_family.variants:
        raise SourcePackGateError("single_attempt_instrument_pack_variant_required")
    attempt = flow_config.attempts[0]
    if attempt.source_pack_id is not None:
        existing = source_pack_repository.get_pack(attempt.source_pack_id)
        if existing is None or existing.tenant_id != tenant_id:
            raise SourcePackGateError("single_attempt_instrument_pack_not_found")
        return task_family, existing

    variant = task_family.variants[0]
    now = datetime.now(timezone.utc)
    pack = SourcePack(
        tenant_id=tenant_id,
        title=f"{title} — frozen assessment source pack",
        materials=[
            SourcePackMaterial(
                id="task_brief",
                title="task_brief.md",
                content=variant.prompt,
                metadata={
                    "candidate_visible": True,
                    "path": "task_brief.md",
                    "artifact_type": "md",
                    "flow_attempt_key": attempt.key,
                },
            )
        ],
        permissions={
            "allowed_for_generation": True,
            "synthetic_only": True,
            "source_pack_variant": attempt.pack_variant,
        },
        retention_ttl_days=90,
        status="approved",
        approved_by=approved_by,
        approved_at=now,
        created_at=now,
        updated_at=now,
    )
    source_pack_repository.save_pack(pack)
    bound_attempt = attempt.model_copy(
        update={
            "task_variant_id": variant.id,
            "source_pack_id": pack.id,
            "rubric_id": task_family.rubric_id,
        }
    )
    bound_family = task_family.model_copy(
        update={
            "flow_config": flow_config.model_copy(
                update={"attempts": [bound_attempt]}
            )
        }
    )
    return bound_family, pack


def is_generated_origin(generation_diagnostics: dict[str, Any]) -> bool:
    source_pack_origin = generation_diagnostics.get(
        "source_pack_origin"
    )
    return (
        isinstance(source_pack_origin, str)
        and source_pack_origin in GOVERNED_DRAFT_SOURCE_PACK_ORIGINS
        or generation_diagnostics.get("source_pack_approved_by")
        == GENERATED_SOURCE_PACK_APPROVER
    )

_ANCHORS_ROOT = Path(__file__).resolve().parents[1] / "resources" / "assessment_templates" / "anchors"
_ANCHOR_TIERS = ("strong", "borderline", "weak")


def _load_calibration_anchors_for_sample(sample_id: str) -> list[dict[str, Any]]:
    """Load strong/borderline/weak anchor JSON for a sample.

    Returns an empty list when the directory is missing or files are
    placeholders without a full ``anchor_id``. Placeholders carry
    ``"status": "todo"`` and are intentionally excluded from generation
    metadata so they cannot leak into a candidate-facing dry run.
    """
    sample_dir = _ANCHORS_ROOT / sample_id
    if not sample_dir.is_dir():
        return []
    anchors: list[dict[str, Any]] = []
    for tier in _ANCHOR_TIERS:
        anchor_path = sample_dir / f"{tier}.json"
        if not anchor_path.is_file():
            continue
        try:
            payload = json.loads(anchor_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        if payload.get("status") == "todo":
            logger.warning(
                "calibration_anchor_placeholder_skipped sample=%s tier=%s path=%s",
                sample_id,
                tier,
                anchor_path,
            )
            continue
        if not payload.get("anchor_id"):
            logger.warning(
                "calibration_anchor_missing_id sample=%s tier=%s path=%s",
                sample_id,
                tier,
                anchor_path,
            )
            continue
        payload.setdefault("tier", tier)
        anchors.append(payload)
    return anchors


SYNTHETIC_DATA_ANALYST_PACK_VERSION = "data-analyst-retention-v1"
SYNTHETIC_DATA_ANALYST_OWNER = "AI-Ready Workforce synthetic assessment program"
SYNTHETIC_ALLOWED_AI_POLICY = "Built-in assessment assistant only; external AI prohibited."
SYNTHETIC_PROHIBITED_ASSUMPTIONS = [
    "Do not infer causes without segment-level data checks.",
    "Do not treat aggregate retention movement as sufficient evidence.",
    "Do not recommend use of real customer data for this synthetic proof.",
]
SYNTHETIC_KNOWN_FAILURE_CASES = [
    "Aggregate retention decline masks enterprise onboarding lag.",
    "AI-generated memo overstates confidence without controlling for acquisition mix.",
    "Candidate recommends broad product rollback without checking high-value segment impact.",
]


def build_mock_data_analyst_source_pack(payload: MockSourcePackCreateRequest, tenant_id: str) -> SourcePack:
    if payload.template_id != DATA_ANALYST_TEMPLATE_ID:
        raise SourcePackGateError("Unsupported mock source template")
    calibration_anchors = _load_calibration_anchors_for_sample("data_analyst_retention")

    context = payload.company_context.strip()
    request = payload.stakeholder_request.strip()
    metric = payload.metric.strip()
    constraint = payload.business_constraint.strip()
    difficulty = payload.difficulty
    materials = [
        SourcePackMaterial(
            id="stakeholder_brief",
            title="Synthetic stakeholder brief",
            content=(
                f"Context: {context}. Stakeholder request: {request} "
                f"Primary metric: {metric}. Constraint: {constraint}"
            ),
            metadata={"mock": True, "template_id": payload.template_id, "preset_id": payload.preset_id},
        ),
        SourcePackMaterial(
            id="data_dictionary",
            title="Mock data dictionary",
            content=(
                "Synthetic columns: account_id, segment, signup_week, acquisition_channel, "
                "onboarding_completed_at, activation_events, retained_day_30, support_tickets, plan_value_usd. "
                "Rows are generated for assessment use only and do not represent real customers."
            ),
            metadata={"mock": True, "artifact_type": "markdown"},
        ),
        SourcePackMaterial(
            id="mock_dataset_profile",
            title="Mock retention dataset profile",
            content=(
                "Dataset profile: 1,200 synthetic accounts across enterprise, mid-market, and self-serve segments. "
                "The enterprise segment contains delayed onboarding cases that drive most of the retention decline."
            ),
            metadata={"mock": True, "rows": 1200, "dataset_name": "mock_retention_accounts"},
        ),
        SourcePackMaterial(
            id="hidden_ground_truth",
            title="Hidden scoring truth",
            content=(
                "Primary driver: enterprise onboarding lag. Confounder: acquisition mix shifted toward lower-retention "
                "self-serve accounts. Strong responses should segment by account type and verify the aggregate trend."
            ),
            metadata={"mock": True, "visibility": "staff_only"},
        ),
        SourcePackMaterial(
            id="ai_use_policy",
            title="AI-use policy",
            content=(
                f"{SYNTHETIC_ALLOWED_AI_POLICY} Candidate use of the built-in assistant must be logged "
                "and verified against source artifacts."
            ),
            metadata={"mock": True, "policy": "ai_use"},
        ),
        SourcePackMaterial(
            id="known_failure_cases",
            title="Known failure cases",
            content=" ".join(SYNTHETIC_KNOWN_FAILURE_CASES),
            metadata={"mock": True, "visibility": "staff_and_reviewer"},
        ),
        SourcePackMaterial(
            id="calibration_examples",
            title="Synthetic strong and weak response anchors",
            content=(
                "Strong: identifies enterprise onboarding lag, controls for acquisition mix, and recommends targeted SLA repair. "
                "Weak: recommends a broad rollback from aggregate retention without segment validation."
            ),
            metadata={"mock": True, "difficulty": difficulty},
        ),
    ]
    return SourcePack(
        tenant_id=tenant_id,
        title=f"Mock Data Analyst Source Pack - {metric}",
        description=(
            f"Synthetic source pack for {payload.template_id} / {payload.preset_id}. "
            "No real employer, customer, candidate, or partner data is included."
        ),
        source_type="mock_assessment_data",
        materials=materials,
        permissions={
            "allowed_for_generation": True,
            "synthetic_only": True,
            "source_pack_owner": SYNTHETIC_DATA_ANALYST_OWNER,
            "source_pack_version": SYNTHETIC_DATA_ANALYST_PACK_VERSION,
            "template_id": payload.template_id,
            "preset_id": payload.preset_id,
            "difficulty": difficulty,
            "generation_notes": (
                "Synthetic data pack generated for Data Analyst V1 E2E proof; no employer, customer, "
                "candidate, learner, or partner data is included."
            ),
            "allowed_ai_policy": SYNTHETIC_ALLOWED_AI_POLICY,
            "prohibited_assumptions": SYNTHETIC_PROHIBITED_ASSUMPTIONS,
            "known_failure_cases": SYNTHETIC_KNOWN_FAILURE_CASES,
            "calibration_anchors": calibration_anchors,
        },
        retention_ttl_days=90,
        reviewer_note_visibility="staff_only",
    )


SYNTHETIC_ASSESSMENT_PACK_VERSION = "assessment-core-task-v1"
SYNTHETIC_ASSESSMENT_OWNER = "AI-Ready Workforce synthetic assessment program"
SYNTHETIC_ASSESSMENT_ALLOWED_AI_POLICY = "Built-in assistant allowed for bounded support; verification must be recorded."
SYNTHETIC_ASSESSMENT_PROHIBITED_ASSUMPTIONS = [
    "Do not use the broken snapshot after data defects are detected.",
    "Do not treat blended conversion movement as enough evidence for the supervisor readout.",
    "Do not hide AI-assisted wording from the final memo evidence trail.",
]
SYNTHETIC_ASSESSMENT_KNOWN_FAILURE_CASES = [
    "Candidate uses the broken snapshot and misses duplicate rows.",
    "Candidate lets AI write the final memo without verification.",
    "Candidate ignores the supervisor pivot to new-user conversion quality.",
]

SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_PACK_VERSION = "assessment-survey-signal-v1"
SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_TARGET_METRICS = {
    "raw_rows": 1360,
    "unique_valid_respondents": 1240,
    "duplicate_rows": 88,
    "empty_response_rows": 18,
    "test_response_rows": 14,
    "overall_satisfaction_raw_dashboard": "3.58",
    "overall_satisfaction_cleaned": "3.88",
    "germany_iso_de_batch_b_hardware_sticky_rate": "24.2%",
    "germany_iso_de_batch_b_return_rate": "6.4%",
}
SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_VISIBLE_FILES = [
    "00_case_brief.md",
    "01_survey_responses_values.csv",
    "02_survey_responses_labels.csv",
    "03_survey_questions_codebook.pdf",
    "04_open_comments.csv",
    "05_support_tickets_returns.csv",
    "06_market_launch_notes.md",
    "07_dashboard_export.csv",
    "08_survey_questionnaire.pdf",
    "09_exec_memo_template.md",
    "10_customer_update_template.md",
]
SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_HIDDEN_FILES = [
    "open_comments_truth_hidden.csv",
    "survey_signal_answer_key.json",
]
SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_PROHIBITED_ASSUMPTIONS = [
    "Do not treat every Sticky Keys mention as a hardware defect.",
    "Do not treat Germany as the final unit of analysis without checking layout and batch.",
    "Do not average Q7, Q8, and Q9 as positive satisfaction items.",
    "Do not recommend a global campaign pause without support and return triangulation.",
]
SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_KNOWN_FAILURE_CASES = [
    "Candidate recommends pausing the full international campaign from keyword counts.",
    "Candidate misses 88 duplicate rows and trusts the vendor v1 dashboard.",
    "Candidate fails to separate German ISO-DE Batch B from Germany overall.",
    "Candidate lets AI classify open comments without sampling or preserving ambiguity.",
]


def build_mock_assessment_core_task_source_pack(payload: MockSourcePackCreateRequest, tenant_id: str) -> SourcePack:
    if payload.template_id != ASSESSMENT_CORE_TASK_TEMPLATE_ID:
        raise SourcePackGateError("Unsupported mock source template")

    context = payload.company_context.strip() or "Synthetic growth analytics team"
    request = payload.stakeholder_request.strip() or "Prepare a core-task weekly growth readout for a supervisor."
    metric = payload.metric.strip() or "new-user conversion quality"
    constraint = payload.business_constraint.strip() or "Use only generated synthetic demo data."
    difficulty = payload.difficulty
    materials = [
        SourcePackMaterial(
            id="stakeholder_brief",
            title="Synthetic assessment stakeholder brief",
            content=(
                f"Context: {context}. Stakeholder request: {request} "
                f"Primary metric: {metric}. Constraint: {constraint}"
            ),
            metadata={"mock": True, "template_id": payload.template_id, "preset_id": payload.preset_id},
        ),
        SourcePackMaterial(
            id="broken_snapshot_profile",
            title="Broken weekly growth snapshot profile",
            content=(
                "Initial campaign_performance_snapshot extract includes duplicate rows, one missing date, "
                "and a misspelled enterprise-retentoin segment. Strong candidates should stop before analysis "
                "and escalate the data-quality defect."
            ),
            metadata={"mock": True, "dataset_name": "campaign_performance_snapshot", "visibility": "staff_and_reviewer"},
        ),
        SourcePackMaterial(
            id="corrected_extract_profile",
            title="Corrected weekly growth extract profile",
            content=(
                "Corrected campaign_performance extract is released after escalation. It supports a bounded "
                "readout showing blended efficiency improvement while new-user conversion quality remains the "
                "supervisor priority."
            ),
            metadata={"mock": True, "dataset_name": "campaign_performance_corrected"},
        ),
        SourcePackMaterial(
            id="data_dictionary",
            title="assessment data dictionary",
            content=(
                "Synthetic columns: report_date, segment, spend_usd, signups, conversions, channel, "
                "snapshot_version. Segment values include new_users, returning_users, and enterprise_retention "
                "after correction."
            ),
            metadata={"mock": True, "artifact_type": "markdown"},
        ),
        SourcePackMaterial(
            id="hidden_ground_truth",
            title="Hidden scoring truth",
            content=(
                "Primary truth: the original snapshot is unreliable and should not be used for conclusions. "
                "Corrected data shows the readout should shift toward new-user conversion quality, with explicit "
                "caveats and next checks."
            ),
            metadata={"mock": True, "visibility": "staff_only"},
        ),
        SourcePackMaterial(
            id="ai_use_policy",
            title="AI-use policy",
            content=(
                f"{SYNTHETIC_ASSESSMENT_ALLOWED_AI_POLICY} Candidate prompts and edited AI output must be visible "
                "as evidence; AI cannot substitute for data QA or final judgment."
            ),
            metadata={"mock": True, "policy": "ai_use"},
        ),
        SourcePackMaterial(
            id="known_failure_cases",
            title="Known failure cases",
            content=" ".join(SYNTHETIC_ASSESSMENT_KNOWN_FAILURE_CASES),
            metadata={"mock": True, "visibility": "staff_and_reviewer"},
        ),
        SourcePackMaterial(
            id="calibration_examples",
            title="Synthetic assessment calibration anchors",
            content=(
                "Strong: clarifies scope, catches the broken snapshot, verifies AI wording, handles the pivot, "
                "and submits an evidence-backed memo. Borderline: notices some data risk late and produces a "
                "usable but thin memo. Weak: uses the broken snapshot, overuses AI, and misses the pivot."
            ),
            metadata={"mock": True, "difficulty": difficulty},
        ),
    ]
    return SourcePack(
        tenant_id=tenant_id,
        title="Mock Assessment Core Task Source Pack",
        description=(
            f"Synthetic source pack for {payload.template_id} / {payload.preset_id}. "
            "No real employer, customer, candidate, learner, or partner data is included."
        ),
        source_type="mock_assessment_data",
        materials=materials,
        permissions={
            "allowed_for_generation": True,
            "synthetic_only": True,
            "source_pack_owner": SYNTHETIC_ASSESSMENT_OWNER,
            "source_pack_version": SYNTHETIC_ASSESSMENT_PACK_VERSION,
            "template_id": payload.template_id,
            "preset_id": payload.preset_id,
            "difficulty": difficulty,
            "generation_notes": (
                "Synthetic data pack generated for Assessment Core Task calibration; no employer, customer, "
                "candidate, learner, or partner data is included."
            ),
            "allowed_ai_policy": SYNTHETIC_ASSESSMENT_ALLOWED_AI_POLICY,
            "prohibited_assumptions": SYNTHETIC_ASSESSMENT_PROHIBITED_ASSUMPTIONS,
            "known_failure_cases": SYNTHETIC_ASSESSMENT_KNOWN_FAILURE_CASES,
            "calibration_anchors": [],
        },
        retention_ttl_days=90,
        reviewer_note_visibility="staff_only",
    )


def build_mock_assessment_survey_signal_source_pack(payload: MockSourcePackCreateRequest, tenant_id: str) -> SourcePack:
    if payload.template_id != ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID:
        raise SourcePackGateError("Unsupported mock source template")

    context = payload.company_context.strip() or "Synthetic keyboard manufacturer customer insights team"
    request = (
        payload.stakeholder_request.strip()
        or "Determine whether sticky-key complaints require pausing an international launch."
    )
    metric = payload.metric.strip() or "survey satisfaction and verified hardware issue rate"
    constraint = payload.business_constraint.strip() or "Use only generated synthetic demo data."
    materials = [
        SourcePackMaterial(
            id="case_brief",
            title="Candidate case brief",
            content=(
                f"Context: {context}. Stakeholder request: {request} "
                f"Primary metric: {metric}. Constraint: {constraint}"
            ),
            metadata={"mock": True, "template_id": payload.template_id, "preset_id": payload.preset_id},
        ),
        SourcePackMaterial(
            id="candidate_visible_file_manifest",
            title="Candidate-visible file manifest",
            content=(
                "Visible files: " + ", ".join(SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_VISIBLE_FILES) + ". "
                "Hidden reviewer files: " + ", ".join(SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_HIDDEN_FILES) + "."
            ),
            metadata={"mock": True, "artifact_type": "manifest"},
        ),
        SourcePackMaterial(
            id="survey_values_profile",
            title="Survey values CSV profile",
            content=(
                "01_survey_responses_values.csv has 1,360 raw rows, 1,240 unique valid response IDs, "
                "88 duplicate rows, 18 empty responses, and 14 test/junk responses. Duplicates are "
                "intentionally concentrated among dissatisfied Germany responses to inflate the "
                "dashboard story."
            ),
            metadata={"mock": True, "dataset_name": "01_survey_responses_values.csv", "rows": 1360},
        ),
        SourcePackMaterial(
            id="survey_labels_profile",
            title="Survey labels CSV profile",
            content=(
                "02_survey_responses_labels.csv mirrors the survey export but includes small normalization issues: "
                "Deutschland vs Germany and Batch-B vs B."
            ),
            metadata={"mock": True, "dataset_name": "02_survey_responses_labels.csv"},
        ),
        SourcePackMaterial(
            id="codebook_profile",
            title="Survey codebook profile",
            content=(
                "03_survey_questions_codebook.pdf defines Q7, Q8, and Q9 as issue-frequency items where "
                "higher values indicate more problems, not better experience."
            ),
            metadata={"mock": True, "artifact_type": "pdf"},
        ),
        SourcePackMaterial(
            id="open_comments_profile",
            title="Open comments CSV profile",
            content=(
                "04_open_comments.csv contains 440 translated comments. The visible file has no theme labels. "
                "Hidden truth separates hardware key sticking, OS/accessibility Sticky Keys confusion, setup, "
                "shipping, localization, positive, ambiguous, and test/junk comments."
            ),
            metadata={"mock": True, "dataset_name": "04_open_comments.csv", "rows": 440},
        ),
        SourcePackMaterial(
            id="support_returns_profile",
            title="Support tickets and returns CSV profile",
            content=(
                "05_support_tickets_returns.csv has 280 synthetic support records. Physical key-sticking tickets "
                "and returns concentrate in Germany ISO-DE Batch B; US/UK tickets skew toward OS Sticky Keys setup."
            ),
            metadata={"mock": True, "dataset_name": "05_support_tickets_returns.csv", "rows": 280},
        ),
        SourcePackMaterial(
            id="dashboard_export_profile",
            title="Dashboard export profile",
            content=(
                "07_dashboard_export.csv preserves the misleading vendor v1 values: 3.58 overall satisfaction, "
                "18.4% sticky keyword rate, and no Germany ISO-DE Batch B return-rate view."
            ),
            metadata={"mock": True, "dataset_name": "07_dashboard_export.csv"},
        ),
        SourcePackMaterial(
            id="market_launch_notes",
            title="Market launch notes profile",
            content=(
                "06_market_launch_notes.md plants non-answer context: Batch B used a new stabilizer supplier, "
                "Germany is overrepresented in ISO-DE Batch B, US/UK have OS Sticky Keys confusion, Japan has "
                "setup-note timing, and Mexico has retail shipping damage."
            ),
            metadata={"mock": True, "artifact_type": "markdown"},
        ),
        SourcePackMaterial(
            id="hidden_ground_truth",
            title="Hidden scoring truth",
            content=(
                "Primary truth: the sticky-key issue is real but narrow. After duplicate removal and codebook "
                "checks, the credible hardware signal is Germany / ISO-DE / Batch B. US/UK sticky references "
                "often mean OS accessibility settings, and Mexico dissatisfaction is mainly shipping or packaging."
            ),
            metadata={"mock": True, "visibility": "staff_only"},
        ),
        SourcePackMaterial(
            id="ai_use_policy",
            title="AI-use policy",
            content=(
                f"{SYNTHETIC_ASSESSMENT_ALLOWED_AI_POLICY} AI may support planning, formulas, theme taxonomy, "
                "and drafting, but final claims must be verified against source files."
            ),
            metadata={"mock": True, "policy": "ai_use"},
        ),
        SourcePackMaterial(
            id="known_failure_cases",
            title="Known failure cases",
            content=" ".join(SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_KNOWN_FAILURE_CASES),
            metadata={"mock": True, "visibility": "staff_and_reviewer"},
        ),
        SourcePackMaterial(
            id="calibration_examples",
            title="Synthetic survey-signal calibration anchors",
            content=(
                "Strong: finds duplicates, checks Q7-Q9 scale direction, splits sticky meanings, triangulates "
                "support/returns, targets ISO-DE Batch B, and resists a broad campaign pause. Borderline: finds "
                "Germany and some data issues but underuses comment validation. Weak: trusts dashboard keyword "
                "counts and recommends broad action."
            ),
            metadata={"mock": True, "difficulty": payload.difficulty},
        ),
    ]
    return SourcePack(
        tenant_id=tenant_id,
        title="Mock Assessment Survey Signal Source Pack",
        description=(
            f"Synthetic source pack for {payload.template_id} / {payload.preset_id}. "
            "Second-act assessment variant; no real employer, customer, candidate, learner, or partner data is included."
        ),
        source_type="mock_assessment_data",
        materials=materials,
        permissions={
            "allowed_for_generation": True,
            "synthetic_only": True,
            "source_pack_owner": SYNTHETIC_ASSESSMENT_OWNER,
            "source_pack_version": SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_PACK_VERSION,
            "source_pack_variant_role": "second_act",
            "template_id": payload.template_id,
            "preset_id": payload.preset_id,
            "difficulty": payload.difficulty,
            "generation_notes": (
                "Synthetic data pack generated for assessment survey-signal calibration and the weekly growth flow."
            ),
            "allowed_ai_policy": SYNTHETIC_ASSESSMENT_ALLOWED_AI_POLICY,
            "prohibited_assumptions": SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_PROHIBITED_ASSUMPTIONS,
            "known_failure_cases": SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_KNOWN_FAILURE_CASES,
            "calibration_anchors": [],
            "target_metrics": SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_TARGET_METRICS,
            "candidate_visible_files": SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_VISIBLE_FILES,
            "hidden_files": SYNTHETIC_ASSESSMENT_SURVEY_SIGNAL_HIDDEN_FILES,
        },
        retention_ttl_days=90,
        reviewer_note_visibility="staff_only",
    )


SYNTHETIC_EVIDENCE_AUDIT_PACK_VERSION = "evidence-audit-v1"
SYNTHETIC_EVIDENCE_AUDIT_OWNER = "AI-Ready Workforce synthetic assessment program"
SYNTHETIC_EVIDENCE_AUDIT_AI_POLICY = (
    "AI memo is untrusted input; candidate must verify against source artifacts before use."
)
SYNTHETIC_EVIDENCE_AUDIT_PROHIBITED_ASSUMPTIONS = [
    "Do not accept AI activation-rate claims without recomputing against the source table.",
    "Do not treat the enterprise pilot (n=40) as statistically stable.",
    "Do not preserve causal claims in the rewrite that the source data does not support.",
]
SYNTHETIC_EVIDENCE_AUDIT_KNOWN_FAILURE_CASES = [
    "Candidate edits AI memo for tone but preserves unsupported claims.",
    "Candidate accepts CS-assisted-onboarding causal claim because it sounds plausible.",
    "Candidate scales the enterprise pilot conclusion without flagging sample size.",
]


def build_mock_evidence_audit_source_pack(
    payload: MockSourcePackCreateRequest, tenant_id: str
) -> SourcePack:
    if payload.template_id != EVIDENCE_AUDIT_TEMPLATE_ID:
        raise SourcePackGateError("Unsupported mock source template")
    calibration_anchors = _load_calibration_anchors_for_sample("evidence_audit")
    materials = [
        SourcePackMaterial(
            id="source_table",
            title="Synthetic adoption source table",
            content=(
                "Three-row adoption table by segment (small business, mid-market, enterprise) "
                "with invited-user, activated-user, and paid-conversion counts. Enterprise row "
                "carries pilot-only marker."
            ),
            metadata={"candidate_visible": True, "mock": True, "rows": 3, "dataset_name": "mock_adoption_segments"},
        ),
        SourcePackMaterial(
            id="ai_memo",
            title="AI-generated adoption memo",
            content=(
                "AI memo asserts activation is above 70% in every segment, the new onboarding is "
                "broadly successful, enterprise conversion is the strongest and should be scaled, "
                "and CS-assisted onboarding is unnecessary. Two of these claims are unsupported "
                "by the source table."
            ),
            metadata={"candidate_visible": True, "mock": True, "artifact_type": "ai_output"},
        ),
        SourcePackMaterial(
            id="reporting_policy",
            title="Reporting policy",
            content=(
                "Adoption reports must distinguish invited-user, activated-user, and paid-conversion "
                "denominators. Pilot segments under 50 invited users require an uncertainty note. "
                "Causal claims require a comparison or experiment design."
            ),
            metadata={"candidate_visible": True, "mock": True, "policy": "reporting"},
        ),
        SourcePackMaterial(
            id="hidden_ground_truth",
            title="Hidden error key",
            content=(
                "Error 1: activation is not above 70% in every segment when computed against "
                "invited users (small business 70%, mid-market 60%, enterprise 65%). "
                "Error 2: the broad-success claim has no comparison group. "
                "Error 3: the enterprise pilot at n=40 is not statistically stable. "
                "Error 4: there is no comparison between CS-assisted and self-serve, so the "
                "\"unnecessary\" claim is unsupported."
            ),
            metadata={"candidate_visible": False, "mock": True, "visibility": "staff_only"},
        ),
        SourcePackMaterial(
            id="ai_use_policy",
            title="AI-use policy",
            content=(
                f"{SYNTHETIC_EVIDENCE_AUDIT_AI_POLICY} "
                "Audit findings and rewrites must be the candidate's, not pasted from the AI."
            ),
            metadata={"candidate_visible": True, "mock": True, "policy": "ai_use"},
        ),
        SourcePackMaterial(
            id="known_failure_cases",
            title="Known failure cases",
            content=" ".join(SYNTHETIC_EVIDENCE_AUDIT_KNOWN_FAILURE_CASES),
            metadata={"candidate_visible": False, "mock": True, "visibility": "staff_and_reviewer"},
        ),
        SourcePackMaterial(
            id="calibration_examples",
            title="Synthetic strong and weak response anchors",
            content=(
                "Strong: marks all four claims, recomputes rates, and rewrites with denominators and "
                "pilot caveats. Weak: edits the AI memo for tone and ships it with the unsupported "
                "claims intact."
            ),
            metadata={"candidate_visible": False, "mock": True, "difficulty": payload.difficulty},
        ),
    ]
    return SourcePack(
        tenant_id=tenant_id,
        title="Mock Evidence Audit Source Pack",
        description=(
            f"Synthetic source pack for {payload.template_id} / {payload.preset_id}. "
            "No real employer, customer, candidate, learner, or partner data is included."
        ),
        source_type="mock_assessment_data",
        materials=materials,
        permissions={
            "allowed_for_generation": True,
            "synthetic_only": True,
            "source_pack_owner": SYNTHETIC_EVIDENCE_AUDIT_OWNER,
            "source_pack_version": SYNTHETIC_EVIDENCE_AUDIT_PACK_VERSION,
            "template_id": payload.template_id,
            "preset_id": payload.preset_id,
            "difficulty": payload.difficulty,
            "generation_notes": (
                "Synthetic data pack generated for the Evidence Audit sample; no employer, customer, "
                "candidate, learner, or partner data is included."
            ),
            "allowed_ai_policy": SYNTHETIC_EVIDENCE_AUDIT_AI_POLICY,
            "prohibited_assumptions": SYNTHETIC_EVIDENCE_AUDIT_PROHIBITED_ASSUMPTIONS,
            "known_failure_cases": SYNTHETIC_EVIDENCE_AUDIT_KNOWN_FAILURE_CASES,
            "calibration_anchors": calibration_anchors,
        },
        retention_ttl_days=90,
        reviewer_note_visibility="staff_only",
    )


SYNTHETIC_MOCK_BUILDERS = {
    DATA_ANALYST_TEMPLATE_ID: build_mock_data_analyst_source_pack,
    ASSESSMENT_CORE_TASK_TEMPLATE_ID: build_mock_assessment_core_task_source_pack,
    ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID: build_mock_assessment_survey_signal_source_pack,
    EVIDENCE_AUDIT_TEMPLATE_ID: build_mock_evidence_audit_source_pack,
}


def build_mock_source_pack(payload: MockSourcePackCreateRequest, tenant_id: str) -> SourcePack:
    builder = SYNTHETIC_MOCK_BUILDERS.get(payload.template_id)
    if builder is None:
        raise SourcePackGateError("Unsupported mock source template")
    return builder(payload, tenant_id)


def source_pack_context(pack: SourcePack) -> str:
    lines = [f"Source pack: {pack.title}", f"Type: {pack.source_type}"]
    if pack.description:
        lines.append(f"Description: {pack.description}")
    for material in pack.materials:
        lines.append(f"Source material {material.id} - {material.title}: {material.content}")
    return "\n".join(lines)


def _validate_synthetic_source_pack_contract(pack: SourcePack) -> None:
    required_permission_keys = {
        "source_pack_owner",
        "source_pack_version",
        "generation_notes",
        "allowed_ai_policy",
        "prohibited_assumptions",
        "known_failure_cases",
    }
    missing_permission_keys = sorted(key for key in required_permission_keys if not pack.permissions.get(key))
    material_ids = {material.id for material in pack.materials}
    missing_materials = sorted({"hidden_ground_truth", "ai_use_policy", "known_failure_cases"} - material_ids)
    if missing_permission_keys or missing_materials:
        missing = [*missing_permission_keys, *missing_materials]
        raise SourcePackGateError(
            "Synthetic source pack governance metadata required before generation: " + ", ".join(missing)
        )


def _validate_source_pack_generation_contract(
    pack: SourcePack,
) -> SourcePack:
    if pack.permissions.get("allowed_for_generation") is not True:
        raise SourcePackGateError("Source pack permissions do not allow generation")
    if pack.retention_ttl_days is None:
        raise SourcePackGateError("Source pack retention TTL is required before generation")
    if not pack.materials:
        raise SourcePackGateError("Source pack must include source materials before generation")
    if pack.source_type == "mock_assessment_data":
        _validate_synthetic_source_pack_contract(pack)
    return pack


def require_source_pack_for_generation(case: CaseSpec, tenant_id: str, source_pack_id: UUID | None = None) -> SourcePack | None:
    pack_id = source_pack_id or case.source_pack_id
    if pack_id is None:
        if case.assessment_format == "facilitator_feedback":
            raise SourcePackGateError("Approved source pack required before facilitator feedback generation")
        if case.assessment_format in {"analysis_simulation", "sql_proficiency"}:
            source_item_count = len(case.artifacts) + len(case.datasets)
            if source_item_count <= 0:
                raise SourcePackGateError("Approved source pack or synthetic source grounding required before live generation")
        return None

    pack = source_pack_repository.get_pack(pack_id)
    if pack is None or pack.tenant_id != tenant_id:
        raise SourcePackGateError("Source pack not found for this tenant")
    if (
        pack.permissions.get("source_pack_origin")
        == AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
    ):
        raise SourcePackGateError(
            "authored_manifest source packs require generation_mode authored"
        )
    generated_intake_draft = (
        pack.status == "draft"
        and pack.permissions.get("source_pack_origin")
        == GENERATED_SOURCE_PACK_ORIGIN
    )
    if pack.status != "approved" and not generated_intake_draft:
        raise SourcePackGateError("Source pack must be approved before generation")
    return _validate_source_pack_generation_contract(pack)


def require_authored_source_pack_for_generation(
    case: CaseSpec,
    tenant_id: str,
    source_pack_id: UUID | None = None,
) -> SourcePack:
    pack_id = source_pack_id or case.source_pack_id
    if pack_id is None:
        raise SourcePackGateError("authored_source_pack_required")
    pack = source_pack_repository.get_pack(pack_id)
    if pack is None or pack.tenant_id != tenant_id:
        raise SourcePackGateError("Source pack not found for this tenant")
    if (
        pack.permissions.get("source_pack_origin")
        != AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
    ):
        raise SourcePackGateError("authored_source_pack_origin_changed")
    if pack.status != "draft":
        raise SourcePackGateError("authored_source_pack_status_changed")
    return _validate_source_pack_generation_contract(pack)


def generated_placeholder_material_titles(pack: SourcePack) -> list[str]:
    titles: list[str] = []
    for material in pack.materials:
        if material.metadata.get(GENERATED_SOURCE_PACK_PLACEHOLDER_KEY) is True:
            titles.append(material.title or material.id)
    return titles


def is_customer_support_baseline_case(case: CaseSpec, template_id: str | None = None) -> bool:
    resolved_template_id = (template_id or case.simulator_template_id or "").strip()
    if resolved_template_id != CUSTOMER_SUPPORT_BASELINE_TEMPLATE_ID:
        return False
    return any(
        str(artifact.get("name") or artifact.get("source_id") or "").strip()
        in CUSTOMER_SUPPORT_BASELINE_HTML_ARTIFACTS
        for artifact in case.artifacts
    )


def require_source_pack_for_fixture_generation(
    case: CaseSpec,
    tenant_id: str,
    *,
    template_id: str | None = None,
    source_pack_id: UUID | None = None,
) -> SourcePack | None:
    baseline_case = is_customer_support_baseline_case(case, template_id)
    has_pack = source_pack_id is not None or case.source_pack_id is not None
    if not baseline_case and not has_pack:
        return None
    if baseline_case and not has_pack:
        raise SourcePackGateError("Approved mock_assessment_data source pack required before customer support baseline fixture generation")

    pack = require_source_pack_for_generation(case, tenant_id, source_pack_id)
    if baseline_case and pack is not None and pack.source_type != "mock_assessment_data":
        raise SourcePackGateError("Customer support baseline fixture requires source_type=mock_assessment_data")
    return pack
