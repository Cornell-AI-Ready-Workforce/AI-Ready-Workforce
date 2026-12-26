"""The scale gate must reach dashboard reads with a real invitation and portal identity."""

from app.core.config import get_settings
from scale_seed_fixture import synthetic_manifest
from scripts import scale_workload as workload
from scripts.scale_dashboard import prepare_dashboard


def test_scale_dashboard_measures_a_linked_arrival(client, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    monkeypatch.setattr(get_settings(), "git_sha", "a" * 40)
    tenant = "scale-0"
    catalog = workload.create_catalog(client, tenant, synthetic_manifest(tmp_path / "pack"))
    row = workload.launch(client, workload.create_participant(client, catalog))
    headers = prepare_dashboard(tenant, row["session_id"])
    dashboard = workload.request(client, "GET", "/v1/org-portal/dashboard", headers=headers)
    assert dashboard["totals"]["invited"] == 1
    assert dashboard["scenario_task_count"] == 2
