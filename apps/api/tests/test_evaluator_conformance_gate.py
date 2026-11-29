from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from helpers import ensure_session, steps_score
from app.db.session import SessionLocal
from app.core.principal_context import get_current_principal
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.schemas.contracts import Interpretation, Report
from app.services.org_directory import ensure_organization
from app.services.scoring import EvaluatorSchemaInvalid
from app.repositories.runtime import scoring_repository

# Importing these scripts runs load_local_runtime_env() at module scope, which
# seeds os.environ from apps/api/.env.local for the whole pytest process (e.g.
# a short dev AIW_JWT_SIGNING_KEYS that later tests pick up after a
# get_settings.cache_clear()). Snapshot the env, import, then drop whatever
# the imports added.
_ENV_BEFORE_SCRIPT_IMPORTS = dict(os.environ)
from scripts.check_evaluator_conformance_artifacts import (
    find_score_evaluator_conformance_violations,
    scan_score_evaluator_conformance_artifacts,
)
_ENV_KEYS_ADDED_BY_SCRIPT_IMPORTS = set(os.environ) - set(_ENV_BEFORE_SCRIPT_IMPORTS)
for _key in _ENV_KEYS_ADDED_BY_SCRIPT_IMPORTS:
    del os.environ[_key]
for _key, _value in _ENV_BEFORE_SCRIPT_IMPORTS.items():
    os.environ[_key] = _value
_ENV_DRIFT_AFTER_RESTORE = {
    key: (value, os.environ.get(key))
    for key, value in _ENV_BEFORE_SCRIPT_IMPORTS.items()
    if os.environ.get(key) != value
}


def test_script_imports_do_not_leak_local_env() -> None:
    """Env keys seeded by the script imports must not persist into the suite."""
    leaked = _ENV_KEYS_ADDED_BY_SCRIPT_IMPORTS & set(os.environ)
    assert not leaked, f"script imports leaked env keys: {sorted(leaked)}"
    assert not _ENV_DRIFT_AFTER_RESTORE


def _dimension_evidence(key: str = "diligence") -> dict:
    return {
        key: {
            "key": key,
            "score": 0.82,
            "rationale": "Test dimension is linked to session evidence.",
            "failure_modes_matched": [],
            "confidence": 0.86,
            "weight": 1.0,
            "evidence_refs": [
                {
                    "source": "session_event",
                    "detail": "Synthetic score references a scored session event.",
                    "metric_name": None,
                    "metric_value": None,
                    "dimension_key": key,
                    "event_type": "sql_query_run",
                }
            ],
        }
    }


def _insert_score(
    *,
    tenant_id: str = "tenant_a",
    trigger_codes: list[str] | None = None,
    trigger_impacts: list[dict] | None = None,
    trigger_evidence: dict | None = None,
    dimension_evidence: dict | None = None,
    evaluator_conformance: dict | None = None,
    scorer_version: str = "0.2.0",
    rubric_version: str = "0.2.0",
    task_family_version: str = "task-family-v1",
    model_id: str = "test-model",
    score_id: str | None = None,
    session_id: str | None = None,
) -> str:
    resolved_trigger_codes = trigger_codes or ["verified_ai_use"]
    session_id = session_id or str(uuid4())
    # SQLite now enforces the composite FKs on score_results (-> sessions and
    # -> score_runs). Seed a real session and a real run so the fabricated
    # references resolve. is_current=False keeps the one-current-run-per-session
    # invariant satisfied when a test inserts two results for the same session.
    ensure_session(session_id, tenant_id=tenant_id, status="scored")
    score_run_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            ScoreRunModel(
                id=score_run_id,
                tenant_id=tenant_id,
                session_id=session_id,
                scorer_version=scorer_version,
                rubric_record_id="rubric-seed",
                rubric_version=rubric_version,
                status="completed",
                is_current=False,
            )
        )
        db.flush()
        db.add(
            ScoreResultModel(
                id=score_id or str(uuid4()),
                tenant_id=tenant_id,
                session_id=session_id,
                score_run_id=score_run_id,
                scoring_protocol="steps_v1",
                objective_metrics={},
                overall_score=0.82,
                dimension_scores={"diligence": 0.82},
                confidence=0.86,
                needs_human_review=False,
                scorer_version=scorer_version,
                rubric_version=rubric_version,
                task_family_version=task_family_version,
                model_id=model_id,
                llm_traces=[],
                evaluator_conformance=evaluator_conformance
                or {
                    "status": "valid",
                    "evaluator_used": True,
                    "schema_valid": True,
                    "dimension_outputs_expected": 1,
                    "dimension_outputs_valid": 1,
                    "dimension_unrepaired_failures": 0,
                    "holistic_output_valid": True,
                    "budget_exceeded": False,
                },
                dimension_evidence=dimension_evidence
                if dimension_evidence is not None
                else _dimension_evidence(),
                trigger_codes=resolved_trigger_codes,
                trigger_evidence=trigger_evidence
                if trigger_evidence is not None
                else {
                    code: [
                        {
                            "source": "scoring_artifact",
                            "detail": "Test score trigger evidence.",
                            "metric_name": None,
                            "metric_value": None,
                            "dimension_key": None,
                            "event_type": None,
                        }
                    ]
                    for code in resolved_trigger_codes
                    if not code.startswith("llm_parse_failure:") and code != "holistic_parse_failure"
                },
                trigger_impacts=trigger_impacts or [],
                scored_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    return session_id


def _insert_report(
    *,
    tenant_id: str = "tenant_a",
    session_id: str,
    trigger_codes: list[str],
    trigger_impacts: list[dict] | None = None,
    trigger_evidence: dict | None = None,
    dimension_evidence: dict | None = None,
    evaluator_conformance: dict | None = None,
    scorer_version: str = "0.2.0",
    rubric_version: str = "0.2.0",
    task_family_version: str = "task-family-v1",
    model_id: str = "test-model",
    score_result_id: str | None = None,
) -> None:
    with SessionLocal() as db:
        db.add(
            ReportModel(
                session_id=session_id,
                tenant_id=tenant_id,
                payload={
                    "session_id": session_id,
                    "score_result": {
                        "id": score_result_id or str(uuid4()),
                        "session_id": session_id,
                        "scoring_protocol": "steps_v1",
                        "objective_metrics": {},
                        "overall_score": 0.82,
                        "dimension_scores": {"diligence": 0.82},
                        "dimension_evidence": dimension_evidence
                        if dimension_evidence is not None
                        else _dimension_evidence(),
                        "confidence": 0.86,
                        "needs_human_review": False,
                        "scorer_version": scorer_version,
                        "rubric_version": rubric_version,
                        "task_family_version": task_family_version,
                        "model_id": model_id,
                        "llm_traces": [],
                        "evaluator_conformance": evaluator_conformance or {},
                        "trigger_codes": trigger_codes,
                        "trigger_evidence": trigger_evidence or {},
                        "trigger_impacts": trigger_impacts or [],
                    },
                    "interpretation": {
                        "summary": "Test report.",
                        "suggestions": [],
                    },
                },
            )
        )
        db.commit()


def test_evaluator_conformance_gate_accepts_clean_score_artifacts(client) -> None:
    _insert_score()

    assert find_score_evaluator_conformance_violations() == []


def test_evaluator_conformance_gate_rejects_internal_trigger_artifacts(client) -> None:
    _insert_score(
        trigger_codes=["verified_ai_use", "llm_parse_failure:description"],
        trigger_impacts=[{"code": "holistic_parse_failure", "delta": -0.5}],
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 1
    assert "llm_parse_failure:description" in violations[0].reasons
    assert "trigger_impact:holistic_parse_failure" in violations[0].reasons


def test_evaluator_conformance_gate_rejects_internal_report_payload_artifacts(client) -> None:
    session_id = _insert_score(trigger_codes=["verified_ai_use"])
    _insert_report(
        session_id=session_id,
        trigger_codes=["verified_ai_use", "llm_parse_failure:discernment"],
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 1
    assert violations[0].artifact_type == "report"
    assert "llm_parse_failure:discernment" in violations[0].reasons


def test_evaluator_conformance_gate_rejects_invalid_conformance_metadata(client) -> None:
    _insert_score(
        evaluator_conformance={
            "status": "valid",
            "evaluator_used": True,
            "schema_valid": False,
            "dimension_outputs_expected": 2,
            "dimension_outputs_valid": 1,
            "dimension_unrepaired_failures": 1,
            "holistic_output_valid": False,
            "budget_exceeded": True,
        },
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 1
    assert "schema_valid_false" in violations[0].reasons
    assert "dimension_unrepaired_failures:1" in violations[0].reasons
    assert "holistic_output_invalid" in violations[0].reasons
    assert "budget_exceeded" in violations[0].reasons


def test_evaluator_conformance_gate_rejects_impossible_repair_lineage(client) -> None:
    _insert_score(
        evaluator_conformance={
            "status": "valid",
            "evaluator_used": True,
            "schema_valid": True,
            "dimension_outputs_expected": 1,
            "dimension_outputs_valid": 1,
            "dimension_repair_attempts": 0,
            "dimension_repair_successes": 1,
            "dimension_unrepaired_failures": 0,
            "holistic_output_valid": False,
            "holistic_repair_attempted": False,
            "holistic_repair_succeeded": True,
            "budget_exceeded": False,
        },
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 1
    assert "dimension_repair_successes_exceed_attempts:1/0" in violations[0].reasons
    assert "holistic_repair_success_without_attempt" in violations[0].reasons
    assert "holistic_repair_success_invalid_output" in violations[0].reasons


def test_evaluator_conformance_gate_rejects_invalid_report_conformance_metadata(client) -> None:
    session_id = _insert_score(trigger_codes=["verified_ai_use"])
    _insert_report(
        session_id=session_id,
        trigger_codes=["verified_ai_use"],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Report evidence exists.",
                }
            ],
        },
        evaluator_conformance={
            "status": "valid",
            "evaluator_used": True,
            "schema_valid": False,
            "dimension_outputs_expected": 1,
            "dimension_outputs_valid": 0,
            "dimension_unrepaired_failures": 1,
            "holistic_output_valid": False,
            "budget_exceeded": True,
        },
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 1
    assert violations[0].artifact_type == "report"
    assert "schema_valid_false" in violations[0].reasons
    assert "dimension_outputs_incomplete:0/1" in violations[0].reasons
    assert "dimension_unrepaired_failures:1" in violations[0].reasons
    assert "holistic_output_invalid" in violations[0].reasons
    assert "budget_exceeded" in violations[0].reasons


def test_evaluator_conformance_gate_rejects_hidden_invalid_metadata(client) -> None:
    hidden_invalid_metadata = {
        "status": "not_applicable",
        "evaluator_used": False,
        "schema_valid": False,
        "dimension_outputs_expected": 2,
        "dimension_outputs_valid": 1,
        "dimension_unrepaired_failures": 1,
        "holistic_output_valid": False,
        "budget_exceeded": True,
    }
    session_id = _insert_score(evaluator_conformance=hidden_invalid_metadata)
    _insert_report(
        session_id=session_id,
        trigger_codes=["verified_ai_use"],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Report evidence exists.",
                }
            ],
        },
        evaluator_conformance=hidden_invalid_metadata,
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 2
    reasons_by_type = {violation.artifact_type: violation.reasons for violation in violations}
    for reasons in reasons_by_type.values():
        assert "evaluator_metadata_without_evaluator_used" in reasons
        assert "schema_valid_false" in reasons
        assert "dimension_outputs_incomplete:1/2" in reasons
        assert "dimension_unrepaired_failures:1" in reasons
        assert "holistic_output_invalid" in reasons
        assert "budget_exceeded" in reasons


def test_evaluator_conformance_gate_rejects_internal_diagnostic_text_in_conformance_metadata(client) -> None:
    conformance_with_diagnostics = {
        "status": "valid",
        "evaluator_used": True,
        "schema_valid": True,
        "dimension_outputs_expected": 1,
        "dimension_outputs_valid": 1,
        "dimension_unrepaired_failures": 0,
        "holistic_output_valid": True,
        "budget_exceeded": False,
        "repair_diagnostics": ["Dimension repair included llm_parse_failure:description."],
    }
    session_id = _insert_score(evaluator_conformance=conformance_with_diagnostics)
    _insert_report(
        session_id=session_id,
        trigger_codes=["verified_ai_use"],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Report evidence exists.",
                }
            ],
        },
        evaluator_conformance=conformance_with_diagnostics,
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 2
    reasons_by_type = {violation.artifact_type: violation.reasons for violation in violations}
    assert (
        "internal_diagnostic:score_result.evaluator_conformance.repair_diagnostics.0:"
        "llm_parse_failure:description"
    ) in reasons_by_type["score_result"]
    assert (
        "internal_diagnostic:score_result.evaluator_conformance.repair_diagnostics.0:"
        "llm_parse_failure:description"
    ) in reasons_by_type["report"]


def test_evaluator_conformance_gate_rejects_public_trigger_without_evidence(client) -> None:
    _insert_score(
        trigger_codes=["verified_ai_use", "ai_verification_missing"],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Verified AI-use evidence exists.",
                }
            ]
        },
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 1
    assert "trigger_evidence_missing:ai_verification_missing" in violations[0].reasons


def test_evaluator_conformance_gate_rejects_missing_score_lineage(client) -> None:
    _insert_score(
        scorer_version="",
        rubric_version=" ",
        task_family_version="",
        model_id="",
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 1
    assert violations[0].artifact_type == "score_result"
    assert "scorer_version_missing" in violations[0].reasons
    assert "rubric_version_missing" in violations[0].reasons
    assert "task_family_version_missing" in violations[0].reasons
    assert "model_id_missing" in violations[0].reasons


def test_evaluator_conformance_gate_rejects_missing_report_score_lineage(client) -> None:
    session_id = _insert_score(trigger_codes=["verified_ai_use"])
    _insert_report(
        session_id=session_id,
        trigger_codes=["verified_ai_use"],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Report evidence exists.",
                }
            ],
        },
        scorer_version="",
        rubric_version="",
        task_family_version=" ",
        model_id="",
    )

    violations = find_score_evaluator_conformance_violations()

    assert len(violations) == 1
    assert violations[0].artifact_type == "report"
    assert "scorer_version_missing" in violations[0].reasons
    assert "rubric_version_missing" in violations[0].reasons
    assert "task_family_version_missing" in violations[0].reasons
    assert "model_id_missing" in violations[0].reasons


def test_evaluator_conformance_gate_rejects_internal_trigger_evidence_keys(client) -> None:
    session_id = _insert_score(
        trigger_codes=["verified_ai_use"],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Public trigger evidence exists.",
                }
            ],
            "holistic_parse_failure": [
                {
                    "source": "scoring_artifact",
                    "detail": "Internal parser diagnostic must not persist.",
                }
            ],
        },
    )
    _insert_report(
        session_id=session_id,
        trigger_codes=["verified_ai_use"],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Report evidence exists.",
                }
            ],
            "llm_parse_failure:delegation": [
                {
                    "source": "scoring_artifact",
                    "detail": "Internal parser diagnostic must not persist.",
                }
            ],
        },
    )

    scan = scan_score_evaluator_conformance_artifacts(tenant_id="tenant_a")

    reasons_by_type = {violation.artifact_type: violation.reasons for violation in scan.violations}
    assert "trigger_evidence:holistic_parse_failure" in reasons_by_type["score_result"]
    assert "trigger_evidence:llm_parse_failure:delegation" in reasons_by_type["report"]


def test_evaluator_conformance_gate_rejects_internal_diagnostic_text_in_artifacts(client) -> None:
    dimension_evidence = _dimension_evidence()
    dimension_evidence["diligence"]["rationale"] = (
        "Evaluator rationale accidentally exposed llm_parse_failure:description."
    )
    session_id = _insert_score(
        dimension_evidence=dimension_evidence,
        trigger_impacts=[
            {
                "code": "verified_ai_use",
                "dimension": "diligence",
                "delta": 0.05,
                "detail": "Score impact accidentally exposed llm_parse_failure:diligence.",
            }
        ],
    )
    _insert_report(
        session_id=session_id,
        trigger_codes=["verified_ai_use"],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Report evidence accidentally exposed holistic_parse_failure.",
                }
            ]
        },
        trigger_impacts=[
            {
                "code": "verified_ai_use",
                "dimension": "diligence",
                "delta": 0.05,
                "detail": "Report impact accidentally exposed llm_parse_failure:delegation.",
            }
        ],
    )

    scan = scan_score_evaluator_conformance_artifacts(tenant_id="tenant_a")
    reasons_by_type = {violation.artifact_type: violation.reasons for violation in scan.violations}

    assert (
        "internal_diagnostic:score_result.dimension_evidence.diligence.rationale:"
        "llm_parse_failure:description"
    ) in reasons_by_type["score_result"]
    assert (
        "internal_diagnostic:score_result.trigger_impacts.0.detail:"
        "llm_parse_failure:diligence"
    ) in reasons_by_type["score_result"]
    assert (
        "internal_diagnostic:score_result.trigger_evidence.verified_ai_use.0.detail:"
        "holistic_parse_failure"
    ) in reasons_by_type["report"]
    assert (
        "internal_diagnostic:score_result.trigger_impacts.0.detail:"
        "llm_parse_failure:delegation"
    ) in reasons_by_type["report"]


def test_scoring_repository_rejects_report_internal_diagnostic_text(client) -> None:
    session_id = uuid4()
    ensure_session(session_id, candidate_id="candidate_1")

    report = Report(
        session_id=session_id,
        score_result=steps_score(session_id),
        interpretation=Interpretation(
            summary="This report leaked llm_parse_failure:delegation.",
            suggestions=[],
        ),
    )

    with pytest.raises(EvaluatorSchemaInvalid) as excinfo:
        scoring_repository.save_report(report)

    assert "internal_diagnostic:report.interpretation.summary:llm_parse_failure:delegation" in str(excinfo.value)


def test_evaluator_conformance_scan_filters_to_tenant(client) -> None:
    ensure_organization("tenant_b")
    _insert_score(tenant_id="tenant_a")
    _insert_score(tenant_id="tenant_b", trigger_codes=["llm_parse_failure:description"])

    tenant_a_scan = scan_score_evaluator_conformance_artifacts(tenant_id="tenant_a")
    tenant_b_scan = scan_score_evaluator_conformance_artifacts(tenant_id="tenant_b")

    assert tenant_a_scan.score_result_count == 1
    assert tenant_a_scan.violations == []
    assert tenant_b_scan.score_result_count == 1
    assert len(tenant_b_scan.violations) == 1
    assert "llm_parse_failure:description" in tenant_b_scan.violations[0].reasons


def test_evaluator_conformance_scan_sets_worker_principal(monkeypatch) -> None:
    calls = []

    def _fake_load_score_result_rows(*, limit: int, tenant_id: str | None):
        principal = get_current_principal()
        calls.append(
            {
                "limit": limit,
                "tenant_id": tenant_id,
                "principal_tenant_id": principal.tenant_id if principal else None,
                "principal_actor_type": principal.actor_type if principal else None,
            }
        )
        return []

    monkeypatch.setattr(
        "app.services.evaluator_conformance_artifacts._load_score_result_rows",
        _fake_load_score_result_rows,
    )
    monkeypatch.setattr(
        "app.services.evaluator_conformance_artifacts._load_report_rows",
        lambda **kwargs: [],
    )

    scan = scan_score_evaluator_conformance_artifacts(tenant_id="org_aiw-demo", limit=25)

    assert scan.score_result_count == 0
    assert calls == [
        {
            "limit": 25,
            "tenant_id": "org_aiw-demo",
            "principal_tenant_id": "org_aiw-demo",
            "principal_actor_type": "worker",
        }
    ]
    assert get_current_principal() is None


def test_tenant_evaluator_scan_uses_requested_tenant_sessions_and_cleans_up(monkeypatch) -> None:
    calls: list[tuple[str, str | None]] = []

    class _Rows:
        def scalars(self):
            return self

        def all(self):
            return []

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def execute(self, stmt):
            return _Rows()

    def _routed_session(tenant_id: str):
        principal = get_current_principal()
        calls.append((tenant_id, principal.tenant_id if principal else None))
        return _Session()

    monkeypatch.setattr(
        "app.services.evaluator_conformance_artifacts.get_session_for_tenant",
        _routed_session,
        raising=False,
    )

    scan = scan_score_evaluator_conformance_artifacts(tenant_id="tenant_isolated")

    assert scan.score_result_count == 0
    assert scan.report_count == 0
    assert calls == [
        ("tenant_isolated", "tenant_isolated"),
        ("tenant_isolated", "tenant_isolated"),
    ]
    assert get_current_principal() is None
