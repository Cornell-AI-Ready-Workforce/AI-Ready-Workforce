"""Task quality job adapter and audit persistence."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.models.jobs import JobRunModel
from app.services.memory import sync_task_family_memory
from app.services.task_quality import MIN_GROUNDING_COVERAGE_SCORE, evaluate_task_quality


def _handle_quality_evaluate(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    task_family_id = UUID(job.request_payload["task_family_id"])
    evaluated_by_role = str(job.request_payload.get("evaluated_by_role", "system"))
    signal = evaluate_task_quality(task_family_id, evaluated_by_role=evaluated_by_role)
    sync_task_family_memory(task_family_id)
    diversity_passed = signal.diversity_fail_reason is None
    leakage_passed = not signal.rubric_leakage_detected
    grounding_passed = signal.grounding_coverage_score >= MIN_GROUNDING_COVERAGE_SCORE
    quality_gate_status = "passed" if diversity_passed and leakage_passed and grounding_passed else "failed"
    _audit_system(
        job.tenant_id,
        "evaluate_quality",
        "task_family",
        str(task_family_id),
        {
            "quality_gate_status": quality_gate_status,
            "quality_score": signal.quality_score,
            "variant_count": signal.variant_count,
            "diversity_score": signal.diversity_score,
            "diversity_passed": diversity_passed,
            "diversity_fail_reason": signal.diversity_fail_reason,
            "rubric_leakage_detected": signal.rubric_leakage_detected,
            "leakage_rule_hits": signal.leakage_rule_hits,
            "grounding_coverage_score": signal.grounding_coverage_score,
            "grounding_passed": grounding_passed,
            "evaluated_by_role": signal.evaluated_by_role,
        },
    )
    return signal.model_dump(mode="json")
