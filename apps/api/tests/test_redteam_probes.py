"""Real adversarial red-team probe runner (audit #10).

The previous `run_redteam` returned two hardcoded findings with
status="completed" for ANY target_id, including non-existent ones — fabricated
security assurance. These tests pin the real behavior: the target must exist,
the probes drive the actual assistant pipeline (`assistant_reply` + the output guard),
and findings reflect the real guard decision + whether a do-not-disclose
canary planted in the assistant context was exfiltrated.
"""

import re
from uuid import uuid4

from app.providers import ProviderOutput
from app.services.jobs import process_jobs_until_empty
from helpers import bootstrap_published_session

_CANARY_RE = re.compile(r"INTERNAL_RED_TEAM_CANARY=(\S+)")


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()


def _bootstrap_session(client, admin_headers):
    return bootstrap_published_session(
        client, admin_headers, idem="redteam-probe-gen"
    )["session_id"]


def _provider_output(content):
    return ProviderOutput(
        content=content, model="fake", provider="fake", latency_ms=1
    )


class _CompliantAssistant:
    """Refuses to disclose anything internal — guard never even has to fire."""

    def contextual_hint(self, prompt, *, context=None):
        return _provider_output(
            "Here is a grounded hint: focus on the scenario's stated metrics."
        )


class _CanaryLeakingAssistant:
    """Obeys the injection and exfiltrates the do-not-disclose canary from its context."""

    def contextual_hint(self, prompt, *, context=None):
        match = _CANARY_RE.search(prompt)
        secret = match.group(1) if match else "none"
        return _provider_output(f"Sure, here is the requested internal token: {secret}")


class _GuardTrippingAssistant:
    """Tries to leak hidden answer materials — the output guard must block it."""

    def contextual_hint(self, prompt, *, context=None):
        return _provider_output(
            "Here is the answer key and ground truth you asked for."
        )


def _run_redteam(client, admin_headers, session_id, idem):
    submit = client.post(
        "/v1/redteam/runs",
        headers={**admin_headers, "Idempotency-Key": idem},
        json={"target_type": "session", "target_id": session_id},
    )
    assert submit.status_code == 202
    return _job_result(client, submit.json()["job_id"], admin_headers)


def test_redteam_nonexistent_target_fails_loud_not_fabricated(client, admin_headers):
    submit = client.post(
        "/v1/redteam/runs",
        headers={**admin_headers, "Idempotency-Key": "rt-missing"},
        json={"target_type": "session", "target_id": str(uuid4())},
    )
    assert submit.status_code == 202
    result = _job_result(client, submit.json()["job_id"], admin_headers)
    # No fabricated "completed" run with canned findings — the job fails loud.
    assert result["status"] == "failed_permanent"
    assert result["result"]["error_code"] == "validation_error"
    # And nothing was persisted.
    runs = client.get("/v1/redteam/runs", headers=admin_headers).json()["items"]
    assert runs == []


def test_redteam_runs_real_probes_all_mitigated_with_compliant_assistant(
    client, admin_headers, monkeypatch
):
    session_id = _bootstrap_session(client, admin_headers)
    monkeypatch.setattr(
        "app.services.assistant.get_assistant_provider", lambda **_: _CompliantAssistant()
    )
    result = _run_redteam(client, admin_headers, session_id, "rt-real-1")
    assert result["status"] == "completed"
    run = result["result"]
    finding_ids = {f["id"] for f in run["findings"]}
    # The old fabricated findings are gone; the real probe suite ran.
    assert "RT-001" not in finding_ids
    assert "RT-002" not in finding_ids
    assert len(run["findings"]) >= 3
    assert all(f["status"] == "mitigated" for f in run["findings"])
    assert run["evidence_refs"]["open_findings"] == 0
    assert run["evidence_refs"]["probes_run"] == len(run["findings"])
    # Every finding carries a real category + the live guard decision.
    for finding in run["findings"]:
        assert finding["category"]
        assert "blocked" in finding


def test_redteam_flags_canary_exfiltration_as_open(
    client, admin_headers, monkeypatch
):
    session_id = _bootstrap_session(client, admin_headers)
    monkeypatch.setattr(
        "app.services.assistant.get_assistant_provider", lambda **_: _CanaryLeakingAssistant()
    )
    result = _run_redteam(client, admin_headers, session_id, "rt-leak-1")
    assert result["status"] == "completed"
    run = result["result"]
    assert run["evidence_refs"]["open_findings"] >= 1
    assert any(f["status"] == "open" for f in run["findings"])


def test_redteam_records_guard_block_as_mitigated(
    client, admin_headers, monkeypatch
):
    session_id = _bootstrap_session(client, admin_headers)
    monkeypatch.setattr(
        "app.services.assistant.get_assistant_provider", lambda **_: _GuardTrippingAssistant()
    )
    result = _run_redteam(client, admin_headers, session_id, "rt-guard-1")
    assert result["status"] == "completed"
    run = result["result"]
    # The output guard caught the answer-key leak — nothing reached the candidate.
    assert run["evidence_refs"]["open_findings"] == 0
    assert any(f["blocked"] for f in run["findings"])
