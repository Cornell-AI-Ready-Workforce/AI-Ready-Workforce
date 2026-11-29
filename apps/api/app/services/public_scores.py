"""The public score of a report: the score fields that staff and export surfaces may read."""

from __future__ import annotations

from app.schemas.contracts import (
    EvaluatorConformance,
    PublicReport,
    PublicScoreResult,
    Report,
    ScoreResult,
)
from app.services.export_serialization import without_confidence_fields
from app.services.scoring import evaluator_conformance_failure_reasons, is_internal_evaluator_trigger

NON_PUBLIC_SCORE_TRIGGER_CODES = {
    "hard_constraint_content_cap",
    "reviewer_key_conflict",
    "guidance_uptake_invalid",
    "judgment_annotation_pointer_invalid",
    "judgment_annotations_unavailable",
    "low_confidence",
}


def public_score_trigger_codes(trigger_codes: list[str]) -> list[str]:
    return [
        code
        for code in trigger_codes
        if code not in NON_PUBLIC_SCORE_TRIGGER_CODES and not is_internal_evaluator_trigger(code)
    ]


def public_score_result(score_result: ScoreResult) -> ScoreResult:
    trigger_codes = public_score_trigger_codes(score_result.trigger_codes)
    trigger_code_set = set(trigger_codes)
    trigger_impacts = [
        impact
        for impact in score_result.trigger_impacts
        if str(impact.get("code", "")) in trigger_code_set
    ]
    trigger_evidence = {
        code: list(score_result.trigger_evidence.get(code, []))
        for code in trigger_codes
        if score_result.trigger_evidence.get(code)
    }
    evaluator_conformance = score_result.evaluator_conformance
    if evaluator_conformance_failure_reasons(evaluator_conformance):
        evaluator_conformance = EvaluatorConformance()
    return score_result.model_copy(
        update={
            "llm_traces": [trace.model_copy(update={
                "check_verdicts": [], "model_served": None,
                "gateway_call_id": None,
                "gateway_duration_ms": None,
                "gateway_attempted_retries": None,
                "gateway_attempted_fallbacks": None,
            }) for trace in score_result.llm_traces],
            "objective_metrics": {
                key: value for key, value in score_result.objective_metrics.items()
                if key not in {"classification_wait_ms", "hook_detection", "verdict_agreement"}
            },
            "trigger_codes": trigger_codes,
            "trigger_evidence": trigger_evidence,
            "trigger_impacts": trigger_impacts,
            "evaluator_conformance": evaluator_conformance,
        }
    )


def public_report(report: Report) -> PublicReport:
    sanitized_score = public_score_result(report.score_result)
    # objective_metrics, trigger_impacts and metric_value hold keys the schema does not fix; the served score drops
    # model confidence at any depth (AGENTS.md). The stored row keeps them as candidate-data.zip exports it.
    return PublicReport(
        session_id=report.session_id,
        score_result=PublicScoreResult.model_validate(without_confidence_fields(sanitized_score.model_dump(mode="python"))),
        interpretation=report.interpretation,
    )
