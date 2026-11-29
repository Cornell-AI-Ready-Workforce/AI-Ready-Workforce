from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import exists, select

from app.db.router import get_session_for_tenant
from app.db.session import SessionLocal
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.schemas.score_protocols import retired_protocol_clause
from app.services.public_scores import public_score_trigger_codes
from app.services.scoring import (
    internal_evaluator_diagnostics_in_payload,
    is_internal_evaluator_trigger,
)


@dataclass(frozen=True)
class EvaluatorConformanceViolation:
    score_result_id: str
    session_id: str
    reasons: list[str]
    artifact_type: str = "score_result"


@dataclass(frozen=True)
class EvaluatorConformanceScan:
    score_result_count: int
    violations: list[EvaluatorConformanceViolation]
    report_count: int = 0


def find_score_evaluator_conformance_violations(
    *,
    limit: int = 1000,
    tenant_id: str | None = None,
) -> list[EvaluatorConformanceViolation]:
    return scan_score_evaluator_conformance_artifacts(limit=limit, tenant_id=tenant_id).violations


def scan_score_evaluator_conformance_artifacts(
    *,
    limit: int = 1000,
    tenant_id: str | None = None,
) -> EvaluatorConformanceScan:
    if tenant_id:
        from app.core.principal_context import PrincipalContext, with_principal

        principal = PrincipalContext(
            tenant_id=tenant_id,
            user_id="evaluator_conformance_scan",
            actor_type="worker",
            roles=("worker",),
        )
        with with_principal(principal):
            score_rows = _load_score_result_rows(limit=limit, tenant_id=tenant_id)
            report_rows = _load_report_rows(limit=limit, tenant_id=tenant_id)
    else:
        score_rows = _load_score_result_rows(limit=limit, tenant_id=None)
        report_rows = _load_report_rows(limit=limit, tenant_id=None)

    violations: list[EvaluatorConformanceViolation] = []
    for score_row in score_rows:
        reasons = _score_row_violation_reasons(score_row)
        if reasons:
            violations.append(
                EvaluatorConformanceViolation(
                    score_result_id=score_row.id,
                    session_id=score_row.session_id,
                    reasons=reasons,
                )
            )
    for report_row in report_rows:
        reasons = _report_row_violation_reasons(report_row)
        if reasons:
            violations.append(
                EvaluatorConformanceViolation(
                    score_result_id=_report_score_result_id(report_row),
                    session_id=report_row.session_id,
                    reasons=reasons,
                    artifact_type="report",
                )
            )
    return EvaluatorConformanceScan(
        score_result_count=len(score_rows),
        report_count=len(report_rows),
        violations=violations,
    )


def _load_score_result_rows(
    *,
    limit: int,
    tenant_id: str | None,
) -> list[ScoreResultModel]:
    session = get_session_for_tenant(tenant_id) if tenant_id else SessionLocal()
    with session as db:
        # An imported score version (a non-current lab_import run) is never served. Leave it out
        # before the limit, so imports never push served rows out of the scan window.
        # A retired-protocol row (L539) is never served either; its readers refuse it.
        stmt = select(ScoreResultModel).where(
            ~exists().where(
                ScoreRunModel.tenant_id == ScoreResultModel.tenant_id,
                ScoreRunModel.id == ScoreResultModel.score_run_id,
                ScoreRunModel.mode == "lab_import",
                ScoreRunModel.is_current.is_(False),
            ),
            ~retired_protocol_clause(ScoreResultModel.scoring_protocol),
        )
        if tenant_id:
            stmt = stmt.where(ScoreResultModel.tenant_id == tenant_id)
        return list(
            db.execute(
                stmt.order_by(ScoreResultModel.scored_at.desc()).limit(max(1, limit))
            )
            .scalars()
            .all()
        )


def _load_report_rows(
    *,
    limit: int,
    tenant_id: str | None,
) -> list[ReportModel]:
    session = get_session_for_tenant(tenant_id) if tenant_id else SessionLocal()
    with session as db:
        # A report of a retired-protocol result (L539) is never served; leave it out before the limit.
        stmt = select(ReportModel).where(
            ~exists().where(
                ScoreResultModel.tenant_id == ReportModel.tenant_id,
                ScoreResultModel.id == ReportModel.score_result_id,
                retired_protocol_clause(ScoreResultModel.scoring_protocol),
            )
        )
        if tenant_id:
            stmt = stmt.where(ReportModel.tenant_id == tenant_id)
        return list(
            db.execute(
                stmt.order_by(ReportModel.updated_at.desc()).limit(max(1, limit))
            )
            .scalars()
            .all()
        )


def _score_row_violation_reasons(row: ScoreResultModel) -> list[str]:
    return _score_artifact_violation_reasons(
        objective_metrics=row.objective_metrics,
        scorer_version=row.scorer_version,
        rubric_version=row.rubric_version,
        task_family_version=row.task_family_version,
        model_id=row.model_id,
        llm_traces=row.llm_traces,
        dimension_evidence=row.dimension_evidence,
        trigger_codes=row.trigger_codes,
        trigger_evidence=row.trigger_evidence,
        trigger_impacts=row.trigger_impacts,
        evaluator_conformance=row.evaluator_conformance,
    )


def _report_row_violation_reasons(row: ReportModel) -> list[str]:
    payload = row.payload if isinstance(row.payload, dict) else {}
    score_result = payload.get("score_result")
    if not isinstance(score_result, dict):
        return ["score_result_missing"]
    reasons = _score_artifact_violation_reasons(
        objective_metrics=score_result.get("objective_metrics"),
        scorer_version=score_result.get("scorer_version"),
        rubric_version=score_result.get("rubric_version"),
        task_family_version=score_result.get("task_family_version"),
        model_id=score_result.get("model_id"),
        llm_traces=score_result.get("llm_traces"),
        dimension_evidence=score_result.get("dimension_evidence"),
        trigger_codes=score_result.get("trigger_codes"),
        trigger_evidence=score_result.get("trigger_evidence"),
        trigger_impacts=score_result.get("trigger_impacts"),
        evaluator_conformance=score_result.get("evaluator_conformance"),
    )
    report_payload = {key: value for key, value in payload.items() if key != "score_result"}
    reasons.extend(_internal_diagnostic_reasons(report_payload, path="report"))
    return reasons


def _report_score_result_id(row: ReportModel) -> str:
    payload = row.payload if isinstance(row.payload, dict) else {}
    score_result = payload.get("score_result")
    if isinstance(score_result, dict):
        score_result_id = str(score_result.get("id", "")).strip()
        if score_result_id:
            return score_result_id
    return f"report:{row.session_id}"


def _score_artifact_violation_reasons(
    *,
    objective_metrics: object,
    scorer_version: object,
    rubric_version: object,
    task_family_version: object,
    model_id: object,
    llm_traces: object,
    dimension_evidence: object,
    trigger_codes: object,
    trigger_evidence: object,
    trigger_impacts: object,
    evaluator_conformance: object,
) -> list[str]:
    reasons: list[str] = []
    reasons.extend(
        _score_lineage_violation_reasons(
            scorer_version=scorer_version,
            rubric_version=rubric_version,
            task_family_version=task_family_version,
            model_id=model_id,
        )
    )
    for code in _string_list(trigger_codes):
        if is_internal_evaluator_trigger(code):
            reasons.append(code)

    evidence = trigger_evidence if isinstance(trigger_evidence, dict) else {}
    for code in evidence:
        code_text = str(code).strip()
        if code_text and is_internal_evaluator_trigger(code_text):
            reasons.append(f"trigger_evidence:{code_text}")
    for code in public_score_trigger_codes(_string_list(trigger_codes)):
        entries = evidence.get(code)
        if not isinstance(entries, list) or not entries:
            reasons.append(f"trigger_evidence_missing:{code}")

    for item in trigger_impacts if isinstance(trigger_impacts, list) else []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code", "")).strip()
        if code and is_internal_evaluator_trigger(code):
            reasons.append(f"trigger_impact:{code}")

    conformance = evaluator_conformance if isinstance(evaluator_conformance, dict) else {}
    reasons.extend(_conformance_violation_reasons(conformance))
    reasons.extend(
        _internal_diagnostic_reasons(
            {
                "objective_metrics": objective_metrics if isinstance(objective_metrics, dict) else {},
                "dimension_evidence": dimension_evidence if isinstance(dimension_evidence, dict) else {},
                "trigger_evidence": trigger_evidence if isinstance(trigger_evidence, dict) else {},
                "trigger_impacts": trigger_impacts if isinstance(trigger_impacts, list) else [],
                "llm_traces": llm_traces if isinstance(llm_traces, list) else [],
                "evaluator_conformance": conformance,
            },
            path="score_result",
        )
    )

    return reasons


def _internal_diagnostic_reasons(payload: object, *, path: str) -> list[str]:
    return [
        f"internal_diagnostic:{finding}"
        for finding in internal_evaluator_diagnostics_in_payload(payload, path=path)
    ]


def _score_lineage_violation_reasons(
    *,
    scorer_version: object,
    rubric_version: object,
    task_family_version: object,
    model_id: object,
) -> list[str]:
    reasons: list[str] = []
    required_fields = {
        "scorer_version": scorer_version,
        "rubric_version": rubric_version,
        "task_family_version": task_family_version,
        "model_id": model_id,
    }
    for field, value in required_fields.items():
        if not isinstance(value, str) or not value.strip():
            reasons.append(f"{field}_missing")
    return reasons


def _conformance_violation_reasons(conformance: dict) -> list[str]:
    reasons: list[str] = []
    evaluator_used = bool(conformance.get("evaluator_used"))
    status = str(conformance.get("status") or "not_applicable").strip()
    schema_valid = conformance.get("schema_valid")
    holistic_output_valid = conformance.get("holistic_output_valid")
    expected = _int(conformance.get("dimension_outputs_expected"))
    valid = _int(conformance.get("dimension_outputs_valid"))
    repair_attempts = _int(conformance.get("dimension_repair_attempts"))
    repair_successes = _int(conformance.get("dimension_repair_successes"))
    unrepaired = _int(conformance.get("dimension_unrepaired_failures"))
    calls_used = _int(conformance.get("llm_calls_used"))
    call_budget = _int(conformance.get("llm_call_budget"))
    metadata_present = (
        status != "not_applicable"
        or schema_valid is not None
        or expected > 0
        or valid > 0
        or repair_attempts > 0
        or repair_successes > 0
        or unrepaired > 0
        or holistic_output_valid is not None
        or conformance.get("holistic_repair_attempted") is True
        or conformance.get("holistic_repair_succeeded") is True
        or conformance.get("budget_exceeded") is True
        or calls_used > 0
        or call_budget > 0
    )

    if status not in {"not_applicable", "valid"}:
        reasons.append(f"status:{status}")
    if not evaluator_used and metadata_present:
        reasons.append("evaluator_metadata_without_evaluator_used")
    if evaluator_used and status != "valid" and f"status:{status}" not in reasons:
        reasons.append(f"status:{status}")
    if evaluator_used:
        if schema_valid is not True:
            reasons.append("schema_valid_false")
        if holistic_output_valid is not True:
            reasons.append("holistic_output_invalid")
    elif schema_valid not in {None, True}:
        reasons.append("schema_valid_false")
    if not evaluator_used and holistic_output_valid not in {None, True}:
        reasons.append("holistic_output_invalid")
    if expected > valid:
        reasons.append(f"dimension_outputs_incomplete:{valid}/{expected}")
    if unrepaired > 0:
        reasons.append(f"dimension_unrepaired_failures:{unrepaired}")
    if repair_successes > repair_attempts:
        reasons.append(f"dimension_repair_successes_exceed_attempts:{repair_successes}/{repair_attempts}")
    if conformance.get("holistic_repair_succeeded") is True and conformance.get("holistic_repair_attempted") is not True:
        reasons.append("holistic_repair_success_without_attempt")
    if conformance.get("holistic_repair_succeeded") is True and holistic_output_valid is not True:
        reasons.append("holistic_repair_success_invalid_output")
    if conformance.get("budget_exceeded") is True:
        reasons.append("budget_exceeded")
    return reasons


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if not isinstance(value, int | float | str | bytes | bytearray):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
