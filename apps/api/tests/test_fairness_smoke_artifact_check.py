from app.core.principal_context import get_current_principal
from app.schemas.fairness import FairnessSmokeRun
from scripts.check_fairness_smoke_artifact import (
    create_completed_run,
    latest_completed_run,
    validate_fairness_smoke_artifact,
)


def _fairness_run(*, sample_size: int = 2, overrides: dict | None = None) -> FairnessSmokeRun:
    summary = {
        "sample_size": sample_size,
        "claim_boundary": "Operational smoke check of the fairness pipeline.",
        "fairness_claim_allowed": False,
        "cohort_readiness": {
            "minimum_sample_size": 8,
            "meets_minimum": sample_size >= 8,
            "four_fifths_rule_status": "not_run_no_group_data",
        },
        "group_metrics": {
            "overall": {
                "sample_size": sample_size,
                "mean_score": 0.78,
            },
            "language_proxy": {
                "enabled": True,
                "sample_size": 0,
                "status": "not_run_no_group_data",
            },
        },
    }
    if overrides:
        summary.update(overrides)
    return FairnessSmokeRun(
        tenant_id="org_aiw-demo",
        scope="tenant_recent",
        status="completed",
        evidence_refs={
            "scope": "tenant_recent",
            "sample_size": sample_size,
            "analyzed_session_ids": [f"session-{idx}" for idx in range(sample_size)],
        },
        summary=summary,
    )


def test_validate_fairness_smoke_artifact_accepts_completed_claim_bounded_run() -> None:
    status = validate_fairness_smoke_artifact(_fairness_run(sample_size=2))

    assert status.ok is True
    assert status.reason == "fairness_smoke_artifact_valid"
    assert status.sample_size == 2


def test_validate_fairness_smoke_artifact_rejects_missing_completed_run() -> None:
    status = validate_fairness_smoke_artifact(None)

    assert status.ok is False
    assert status.reason == "no_completed_fairness_smoke_run"


def test_validate_fairness_smoke_artifact_rejects_zero_sample_by_default() -> None:
    status = validate_fairness_smoke_artifact(_fairness_run(sample_size=0))

    assert status.ok is False
    assert status.reason == "sample_size_zero"
    assert status.sample_size == 0


def test_validate_fairness_smoke_artifact_can_allow_zero_sample_for_dry_run() -> None:
    status = validate_fairness_smoke_artifact(_fairness_run(sample_size=0), allow_empty=True)

    assert status.ok is True


def test_validate_fairness_smoke_artifact_rejects_noncanonical_claim_text() -> None:
    status = validate_fairness_smoke_artifact(
        _fairness_run(overrides={"claim_boundary": "Fairness audit passed."})
    )

    assert status.ok is False
    assert status.reason == "claim_boundary_text_missing"


def test_validate_fairness_smoke_artifact_rejects_claim_boundary_missing() -> None:
    status = validate_fairness_smoke_artifact(
        _fairness_run(
            overrides={
                "claim_boundary": "Fairness audit passed.",
                "fairness_claim_allowed": True,
            }
        )
    )

    assert status.ok is False
    assert status.reason == "fairness_claim_boundary_missing"


def test_validate_fairness_smoke_artifact_rejects_evidence_mismatch() -> None:
    run = _fairness_run(sample_size=2)
    run.evidence_refs["sample_size"] = 1

    status = validate_fairness_smoke_artifact(run)

    assert status.ok is False
    assert status.reason == "evidence_sample_size_mismatch"


def test_create_completed_run_uses_tenant_recent_scope(monkeypatch) -> None:
    calls = []

    def _fake_create_fairness_smoke_run(tenant_id, payload, *, created_by=None, request_id=None):
        principal = get_current_principal()
        calls.append(
            {
                "tenant_id": tenant_id,
                "scope": payload.scope,
                "include_language_proxy": payload.include_language_proxy,
                "created_by": created_by,
                "request_id": request_id,
                "principal_tenant_id": principal.tenant_id if principal else None,
                "principal_actor_type": principal.actor_type if principal else None,
            }
        )
        return _fairness_run(sample_size=1)

    monkeypatch.setattr(
        "app.services.fairness.create_fairness_smoke_run",
        _fake_create_fairness_smoke_run,
    )

    run = create_completed_run("org_aiw-demo")

    assert run.summary is not None
    assert run.summary["sample_size"] == 1
    assert calls == [
        {
            "tenant_id": "org_aiw-demo",
            "scope": "tenant_recent",
            "include_language_proxy": True,
            "created_by": "production_pilot_gate",
            "request_id": "production-pilot-gate",
            "principal_tenant_id": "org_aiw-demo",
            "principal_actor_type": "worker",
        }
    ]


def test_latest_completed_run_uses_tenant_principal(monkeypatch) -> None:
    calls = []

    def _fake_list_fairness_smoke_runs_for_tenant(tenant_id, *, status=None, limit=20):
        principal = get_current_principal()
        calls.append(
            {
                "tenant_id": tenant_id,
                "status": status,
                "limit": limit,
                "principal_tenant_id": principal.tenant_id if principal else None,
                "principal_actor_type": principal.actor_type if principal else None,
            }
        )
        return [_fairness_run(sample_size=1)]

    monkeypatch.setattr(
        "app.services.fairness.list_fairness_smoke_runs_for_tenant",
        _fake_list_fairness_smoke_runs_for_tenant,
    )

    run = latest_completed_run("org_aiw-demo")

    assert run is not None
    assert run.summary is not None
    assert run.summary["sample_size"] == 1
    assert calls == [
        {
            "tenant_id": "org_aiw-demo",
            "status": "completed",
            "limit": 1,
            "principal_tenant_id": "org_aiw-demo",
            "principal_actor_type": "worker",
        }
    ]
