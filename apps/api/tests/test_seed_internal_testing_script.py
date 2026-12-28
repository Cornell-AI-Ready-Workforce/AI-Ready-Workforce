from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import inspect, select

from app.db.session import SessionLocal
from app.models.score_reports import ReportModel, ScoreResultModel
from app.models.score_runs import ScoreRunModel
from app.models.sessions import SessionModel
from app.repositories.runtime import session_repository
from app.schemas.contracts import Interpretation, Report
from app.services.cohort_report import build_cohort_report
from app.services.org_directory import ensure_organization
from helpers import create_candidate_workspace_family, persist_scored_result, steps_score
from session_fixture_writes import save_session_in_status


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "apps" / "api" / "scripts" / "seed_internal_testing.py"


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "seed_internal_testing",
        SCRIPT_PATH,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("runtime_env", [None, "", "production"])
def test_internal_testing_seed_refuses_implicit_or_production_environment(
    runtime_env: str | None,
) -> None:
    module = _load_module()
    environ = {} if runtime_env is None else {"AIW_RUNTIME_ENV": runtime_env}

    with pytest.raises(RuntimeError, match="explicit non-production"):
        module.require_non_production_environment(environ)


def test_internal_testing_seed_accepts_explicit_non_production_environment() -> None:
    module = _load_module()

    assert (
        module.require_non_production_environment(
            {"AIW_RUNTIME_ENV": "staging"}
        )
        == "staging"
    )


def test_internal_testing_fixture_is_idempotent_with_safe_manifest_and_cohort_shape(
    client,
    operator_headers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from seed_test_client import connect_seed

    module = _load_module()
    connect_seed(monkeypatch, module, client, operator_headers)
    monkeypatch.setenv("AIW_RUNTIME_ENV", "test")
    args = module._parser().parse_args([])
    first = module.seed_internal_testing(args)
    second = module.seed_internal_testing(args)
    assigned = client.get("/v1/operator/organizations/it_alpha/scenarios", headers=operator_headers)
    [assignment] = assigned.json()["items"]
    assert first["task_family"] == second["task_family"] == {
        "id": assignment["task_family_id"],
        "version": str(assignment["source_version"]),
        "status": "published",
    }
    assert second["organizations"] == first["organizations"]
    assert second["runs"] == first["runs"]
    assert second["participants"] == first["participants"]
    assert first["expected_aggregates"]["funnel"] == {
        "invited": 15,
        "started": 13,
        "submitted": 12,
        "scored": 0,
    }
    assert first["expected_aggregates"]["group_sizes"] == {
        "by_unit": {"unspecified": 0},
        "by_role": {"unspecified": 0},
    }
    statuses = [item["status"] for item in first["participants"]]
    # L539: the seed writes no scores (step 10 seeds steps_v1 units through bundles).
    assert statuses.count("scored") == 0
    assert statuses.count("not_launched") == 1
    assert statuses.count("active") == 1
    assert statuses.count("submitted") == 12
    assert statuses.count("revoked") == 1

    cohort = build_cohort_report("it_alpha").response
    assert cohort.funnel.model_dump() == first["expected_aggregates"]["funnel"]
    assert [(group.key, group.scored_participant_count, group.suppressed) for group in cohort.by_unit] == [
        ("unspecified", None, True),
    ]

    manifest = first
    assert manifest["schema_version"] == "1.0.0"
    assert manifest["seed_version"] == "2026-08-13.r1"
    assert "score_coverage" not in manifest
    assert manifest["human_reviews"]["review_count"] == 2
    assert manifest["human_reviews"]["reviewer_ids"] == [
        "it_alpha_reviewer_a",
        "it_alpha_reviewer_b",
    ]
    assert manifest["role_matrix"] == [
        {
            "identity": "it_alpha_admin",
            "organization_id": "it_alpha",
            "role": "admin",
            "status": "seeded",
        },
        {
            "identity": "it_alpha_manager",
            "organization_id": "it_alpha",
            "role": "hiring_manager",
            "status": "seeded",
        },
        {
            "identity": "it_alpha_reviewer_a",
            "organization_id": "it_alpha",
            "role": "hiring_specialist",
            "status": "seeded",
        },
        {
            "identity": "it_alpha_reviewer_b",
            "organization_id": "it_alpha",
            "role": "hiring_specialist",
            "status": "seeded",
        },
        {
            "identity": "it_beta_admin",
            "organization_id": "it_beta",
            "role": "admin",
            "status": "seeded",
        },
    ]
    assert manifest["expected_aggregates"]["exports"] == {
        "participant_rows": 15,
        "event_rows": 62,
    }
    assert manifest["expected_aggregates"]["spend"] == {
        "priced_records": 1,
        "spend_usd": "1.2500000000",
        "unpriced_records": 1,
        "missing_attribution_rejections": 1,
    }
    assert manifest["expected_aggregates"]["email_display_states"] == {
        "bounced": 1,
        "complained": 1,
        "delayed": 1,
        "delivered": 1,
        "failed": 1,
        "opened": 1,
        "queued": 1,
        "sent": 1,
        "suppressed": 1,
    }
    assert len(manifest["operator_spend"]["by_model_day_org"]) == 1
    assert manifest["operator_spend"]["by_model_day_org"][0][
        "organization_id"
    ] == "it_alpha"

    encoded = json.dumps(manifest, sort_keys=True).lower()
    for forbidden in (
        "@",
        "bearer",
        "http://",
        "https://",
        "start_url",
        "message_body",
        "confidence",
    ):
        assert forbidden not in encoded


def test_internal_testing_seed_keeps_a_session_scored_by_hand(
    client,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_module()
    ensure_organization("it_alpha", slug="it-alpha", name="IT Alpha Synthetic")
    family = create_candidate_workspace_family(tenant_id="it_alpha")
    seed = dict(family_id=family.id, family_version=family.version, environment="test", git_sha="815e0769")
    first = module.seed_fixture_records(**seed)
    session_id = UUID(next(item["session_id"] for item in first["participants"] if item["key"] == "scored_02"))
    save_session_in_status(session_repository.get_session(session_id).model_copy(update={"status": "scored"}))
    score = steps_score(session_id)
    report = Report(session_id=session_id, score_result=score, interpretation=Interpretation(summary="Synthetic summary."))
    persist_scored_result(session_id, score, report=report, tenant_id="it_alpha")

    def stored(model):
        with SessionLocal() as db:
            rows = db.scalars(select(model).where((model.id if model is SessionModel else model.session_id) == str(session_id)))
            return [{attr.key: getattr(row, attr.key) for attr in inspect(model).column_attrs} for row in rows]

    before = {model: stored(model) for model in (SessionModel, ScoreResultModel, ScoreRunModel, ReportModel)}
    capsys.readouterr()
    second = module.seed_fixture_records(**seed)

    assert {model: stored(model) for model in before} == before
    assert before[SessionModel][0]["status"] == "scored"
    assert len(before[ScoreResultModel]) == len(before[ReportModel]) == 1
    assert [row["status"] for row in before[ScoreRunModel]] == ["completed"]
    assert capsys.readouterr().err.splitlines() == [
        f"seed-internal-testing: kept session {session_id} in status scored",
    ]
    statuses = [item["status"] for item in second["participants"]]
    assert statuses.count("submitted") == 11
    assert [item["key"] for item in second["participants"]] == [item["key"] for item in first["participants"]]


def test_old_internal_run_names_the_local_database_reset(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    module = _load_module()
    old = SimpleNamespace(title="IT-Populated", task_family_id=uuid4())
    monkeypatch.setattr(module, "list_assessment_runs", lambda **kwargs: [old])
    with pytest.raises(RuntimeError, match="IT-Populated.*reset the local database"):
        module._get_or_create_run(title=old.title, family_id=uuid4(), findings=True)


@pytest.mark.parametrize("failure", ["remote", "owner", "production", "unknown", "wrong_org", "wrong_role"])
def test_target_refusal_preserves_both_organizations(monkeypatch, failure):
    from unittest.mock import Mock
    from app.db import session

    module = _load_module()
    monkeypatch.setenv("AIW_RUNTIME_ENV", "dev")
    local = "postgresql+psycopg://localhost:5433/aiw_demo"
    remote = "postgresql+psycopg://remote.test:5433/aiw_demo"
    monkeypatch.setattr(session.engine, "url", remote if failure == "remote" else local)
    monkeypatch.setattr(session.settings, "database_owner_url", remote if failure == "owner" else None)
    organizations = {"it_alpha": "Original Alpha", "it_beta": "Original Beta"}
    before = organizations.copy()
    monkeypatch.setattr(module, "ensure_organization", lambda key, **kw: organizations.update({key: kw["name"]}))
    operator = Mock(base_url="http://testserver")
    admin = Mock(base_url=operator.base_url)
    admin.get.side_effect = operator.get.side_effect = lambda path, **kwargs: {
        "/health": {"status": "ok"},
        "/v1/meta/version": {} if failure == "unknown" else {"production": failure == "production"},
        "/v1/auth/session": {
            "role": "hiring_manager" if failure == "wrong_role" else "admin",
            "organization_id": "it_beta" if failure == "wrong_org" else "it_alpha",
        },
    }[path]
    monkeypatch.setattr(module, "operator_client", Mock(return_value=operator))
    monkeypatch.setattr(module, "client_from_args", Mock(return_value=admin))
    auth = ["--bootstrap-token", "bootstrap"] if failure == "production" else ["--token", "staff"]
    args = module._parser().parse_args(["--base-url", operator.base_url, *auth])
    with pytest.raises((ValueError, RuntimeError), match="local|database|non-production|admin"):
        module.seed_internal_testing(args)
    assert organizations == before
    if failure == "production":
        module.client_from_args.assert_not_called()
    operator.post.assert_not_called()
