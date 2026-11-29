"""The public html-formats-demo sample imports into the library, is assigned, and seeds its HTML formats."""

from __future__ import annotations

from pathlib import Path
import shutil
from uuid import UUID

from app.content.output_slots import output_deliverable_profiles
from app.core.output_html import canonicalize_output
from app.repositories.runtime import session_repository, source_pack_repository
from app.services.candidate_workspace import workspace_service
from scripts.seed_bundles import seed_bundle
from test_authored_manifest_generation import _TestPipelineClient

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "examples/assessments/mint-manifests/html-formats-demo"


def test_public_html_formats_demo_imports_publishes_and_seeds(client, admin_headers, operator_headers, monkeypatch,
                                                               tmp_path):
    from app.services import generation

    def no_provider(**_kwargs):
        raise AssertionError("authored import must not call a model")

    monkeypatch.setattr(generation, "get_codesign_provider", no_provider)
    authored = tmp_path / "html-formats-demo"
    shutil.copytree(EXAMPLE, authored)
    manifest = authored / "manifest.yaml"
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    family_id = seed_bundle(operator, manifest, "tenant_a", admin=admin)["task_family_id"]
    family = client.get(f"/v1/task-families/{family_id}", headers=admin_headers).json()
    assert family["status"] == "published"
    pack = source_pack_repository.get_pack(family["flow_config"]["attempts"][0]["source_pack_id"])
    outputs = [material for material in pack.materials if material.metadata.get("content_mode") == "output_html_v1"]
    assert {material.metadata["deliverable"] for material in outputs} == {"sales_memo", "reply_email", None}
    for material in outputs:
        disk = authored / "materials/attempt_1/outputs" / material.metadata["path"]
        assert material.content == canonicalize_output(disk.read_bytes()).decode("utf-8")

    session = client.post("/v1/sessions", headers=admin_headers, json={
        "task_family_id": family_id, "candidate_id": "candidate_1",
        "policy": {"workspace_runtime": "candidate_workspace", "raw_content_opt_in": False},
    })
    assert session.status_code == 201, session.text
    snapshot = session_repository.get_session(UUID(session.json()["id"])).instrument_snapshot
    assert output_deliverable_profiles(snapshot) == {"sales_memo": "document", "reply_email": "email"}
    seeded = {artifact["latest_revision"]["metadata"]["path"]: (artifact["latest_revision"]["format"], artifact["status"])
              for artifact in workspace_service.list_artifacts(session.json()["id"])}
    assert seeded == {
        "fwd-q3-west-from-dana.html": ("source_html_v1", "source"),
        "q3-regional-dashboard.html": ("source_html_v1", "source"),
        "regional-sales-q3.csv": ("csv", "source"),
        "q3-sales-memo.html": ("output_html_v1", "active"),
        "reply-to-dana.html": ("output_html_v1", "active"),
        "q3-review-deck.html": ("output_html_v1", "active"),
    }
