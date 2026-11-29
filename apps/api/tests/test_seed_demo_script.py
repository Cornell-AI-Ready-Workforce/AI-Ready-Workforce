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




def test_default_sample_seeds_without_a_generation_provider(client, admin_headers, operator_headers, monkeypatch):
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentRunModel
    from app.services import generation
    from scripts.seed_qa_session import select_published_document_family
    from test_authored_manifest_generation import _TestPipelineClient

    module = _load_seed_demo_module()

    class SeedClient(_TestPipelineClient):
        def get(self, path, *, step):
            if path == "/health":
                return {"status": "ok"}
            return super().get(path, step=step)

    def reject_provider(**kwargs):
        raise AssertionError("the public authored sample must not resolve a generation provider")

    monkeypatch.setattr(generation, "get_codesign_provider", reject_provider)
    monkeypatch.setattr(module, "client_from_args", lambda args: SeedClient(client, admin_headers))
    monkeypatch.setattr(module, "operator_client", lambda base_url: _TestPipelineClient(client, operator_headers))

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
    family = client.get(f"/v1/task-families/{result['task_family_id']}", headers=admin_headers).json()
    pack_id = family["flow_config"]["attempts"][0]["source_pack_id"]
    pack = client.get(f"/v1/source-packs/{pack_id}", headers=admin_headers).json()
    assert select_published_document_family([family], {pack_id: pack}) == family




def test_seed_demo_requires_deterministic_provider_unless_explicitly_live() -> None:
    module = _load_seed_demo_module()
    smoke_family = {
        "generation_diagnostics": {"model_provider": "smoke"}
    }
    live_family = {
        "generation_diagnostics": {"model_provider": "litellm"}
    }

    module.require_seed_provider(smoke_family, live_provider=False)
    module.require_seed_provider(live_family, live_provider=True)

    with pytest.raises(RuntimeError, match="deterministic demo seed requires"):
        module.require_seed_provider(live_family, live_provider=False)
