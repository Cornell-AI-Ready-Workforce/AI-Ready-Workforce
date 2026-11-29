import yaml

from scripts import check_openapi_sync


def test_contract_sync_rejects_snapshot_drift(tmp_path, monkeypatch):
    runtime_payload = check_openapi_sync._load_contract_openapi()
    payload = check_openapi_sync._load_contract_openapi()
    del payload["paths"]["/v1/sessions/{session_id}/events"]
    snapshot = tmp_path / "openapi.yaml"
    snapshot.write_text(yaml.safe_dump(payload))
    monkeypatch.setattr(check_openapi_sync, "OPENAPI_PATH", snapshot)
    monkeypatch.setattr(check_openapi_sync, "_load_runtime_openapi", lambda: runtime_payload)

    assert check_openapi_sync.main() == 1
