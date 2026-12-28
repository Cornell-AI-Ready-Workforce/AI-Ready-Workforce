from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "apps" / "api" / "scripts" / "seed_demo.py"


def _load_seed_demo_module():
    spec = importlib.util.spec_from_file_location("seed_demo", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module




def test_default_sample_seeds_without_a_generation_provider(client, operator_headers, monkeypatch):
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentRunModel
    from app.services import generation
    from seed_test_client import connect_seed

    module = _load_seed_demo_module()

    def reject_provider(**kwargs):
        raise AssertionError("the public authored sample must not resolve a generation provider")

    monkeypatch.setattr(generation, "get_codesign_provider", reject_provider)
    connect_seed(monkeypatch, module, client, operator_headers)

    args = module._parser().parse_args(["--tenant-id", "tenant_a"])
    result = module.seed_demo(args)

    assert result["status"] == "seeded"
    assert result["scenario_slug"] == "seed-generator-smoke"
    assert result["task_family_status"] == "published"
    assert result["assessment_run_status"] == "active"
    assert module.seed_demo(args)["assessment_run_id"] == result["assessment_run_id"]
    with SessionLocal() as db:
        policy = db.get(AssessmentRunModel, result["assessment_run_id"]).policy
    assert (policy["condition_assignment"], policy["feedback_condition"], policy["oral_defense_required"]) == (
        "fixed", "ai_feedback", False)
    with SessionLocal.begin() as db:
        db.get(AssessmentRunModel, result["assessment_run_id"]).status = "closed"
    with pytest.raises(RuntimeError, match="active run"):
        module.seed_demo(args)
