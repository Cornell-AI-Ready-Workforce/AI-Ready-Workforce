import json

import pytest
import requests

from scripts.research_export_client import download_research_export


@pytest.mark.parametrize("terminal_status", ["completed", "failed_permanent"])
def test_export_client_waits_for_job_before_downloading(monkeypatch, terminal_status):
    from scripts import research_export_client

    base = "https://api.test/v1/assessment-runs/run/research-export"
    job_id = "11111111-1111-4111-8111-111111111111"
    headers = {"Authorization": "Bearer test-token"}
    job_url = f"{base}/jobs/{job_id}"
    calls = []
    states = iter(["pending", "running", "retrying", terminal_status])

    def response(body, status=200):
        result = requests.Response()
        result.status_code = status
        result._content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return result

    def post(url, **kwargs):
        calls.append(("POST", url, kwargs))
        return response({"job_id": job_id, "kind": "raw", "status": "pending"}, 202)

    def get(url, **kwargs):
        calls.append(("GET", url, kwargs))
        return response(b"zip-bytes") if url.endswith("/download") else response({
            "status": next(states), "error_code": "research_export_sensitive_data",
        })

    monkeypatch.setattr(research_export_client.requests, "post", post)
    monkeypatch.setattr(research_export_client.requests, "get", get)
    monkeypatch.setattr(research_export_client.time, "sleep", lambda _: None)
    if terminal_status == "completed":
        assert download_research_export(base, kind="raw", headers=headers).content == b"zip-bytes"
    else:
        with pytest.raises(RuntimeError, match="^research_export_job_failed:research_export_sensitive_data$"):
            download_research_export(base, kind="raw", headers=headers)
    expected = [("POST", f"{base}/raw"), *[("GET", job_url)] * 4]
    if terminal_status == "completed":
        expected.append(("GET", f"{job_url}/download"))
    assert [(method, url) for method, url, _ in calls] == expected
    assert all(kwargs == {"headers": headers, "timeout": 60} for _, _, kwargs in calls)
