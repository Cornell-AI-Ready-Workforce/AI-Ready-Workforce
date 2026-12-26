from __future__ import annotations

from unittest.mock import Mock

import pytest

from scripts import seed_qa_session as seed

from scripts.seed_qa_session import (
    event_batches_for_state,
    events_for_state,
)


def test_post_tour_events_are_split_after_preflight_acknowledgement() -> None:
    events = events_for_state("post-tour")

    assert event_batches_for_state("post-tour") == [
        {"events": events[:2]},
        {"events": events[2:]},
    ]


@pytest.mark.parametrize("state", ["fresh", "post-tour", "submitted"])
def test_bundle_seed_reaches_requested_session_state(client, admin_headers, operator_headers, monkeypatch, state):
    from app.services.workers import touch_worker_heartbeat
    from scenario_bundle_fixtures import SMOKE
    from seed_test_client import connect_seed

    connect_seed(monkeypatch, seed, client, operator_headers)
    if state == "submitted":
        touch_worker_heartbeat("qa-test-worker")
    args = seed._parser().parse_args([
        "--tenant-id", "tenant_a",
        "--manifest", str(SMOKE / "manifest.yaml"), "--state", state,
    ])
    result = seed.seed_qa_session(args, progress=Mock())
    events = client.get(f"/v1/sessions/{result['session_id']}/events", headers=admin_headers)
    types = {event["event_type"] for event in events.json()["items"]}
    assert {"candidate_preflight_acknowledged", "preflight_completed"} <= types
    assert ("cowork_tour_terminated" in types) == (state != "fresh")
    assert ("session_submitted" in types) == (state == "submitted")
    assert seed.extract_launch_token(result["url"])


def test_a_passed_operator_token_replaces_the_operator_sign_in(monkeypatch):
    def no_sign_in(*args, **kwargs):
        raise AssertionError("the seed requested an operator token")

    monkeypatch.setattr(seed, "operator_client", no_sign_in)
    monkeypatch.setenv("AIW_QA_OPERATOR_TOKEN", "shared-run-token")
    assert seed.seed_operator("http://local.test").headers == {"Authorization": "Bearer shared-run-token"}

    monkeypatch.delenv("AIW_QA_OPERATOR_TOKEN")
    signed_in = Mock()
    monkeypatch.setattr(seed, "operator_client", signed_in)
    assert seed.seed_operator("http://local.test") is signed_in.return_value
    signed_in.assert_called_once_with("http://local.test")


def test_a_missing_manifest_fails_before_any_api_call(monkeypatch, tmp_path):
    def no_api(*args, **kwargs):
        raise AssertionError("the seed called the API")

    monkeypatch.setattr(seed, "client_from_args", no_api)
    monkeypatch.setattr(seed, "operator_client", no_api)
    absent = tmp_path / "absent" / "manifest.yaml"
    with pytest.raises(ValueError, match="AIW_QA_FAMILY_MANIFEST") as error:
        seed.seed_qa_session(seed._parser().parse_args(["--manifest", str(absent)]), progress=Mock())
    assert f"QA family manifest missing: {absent}." in str(error.value)
    assert "examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/manifest.yaml" in str(error.value)
    assert "examples/assessments/mint-manifests/generator-smoke/manifest.yaml" in str(error.value)
    assert "Other pilot packs are private" in str(error.value)


@pytest.mark.parametrize(("environment", "explicit", "expected"), [
    (None, None, "default"),
    ("private/recovery/manifest.yaml", None, "private/recovery/manifest.yaml"),
    (None, "html", "html"),
    ("private/recovery/manifest.yaml", "html", "html"),
])
def test_manifest_precedence(monkeypatch, environment, explicit, expected):
    from pathlib import Path

    html = seed.REPO_ROOT / "examples/assessments/mint-manifests/html-formats-demo/manifest.yaml"
    monkeypatch.delenv("AIW_QA_FAMILY_MANIFEST", raising=False)
    if environment is not None:
        monkeypatch.setenv("AIW_QA_FAMILY_MANIFEST", environment)
    argv = ["--manifest", str(html)] if explicit == "html" else []
    manifests = {"default": seed.DEFAULT_MANIFEST, "html": html}
    assert seed.qa_manifest(seed._parser().parse_args(argv)) == manifests.get(expected, Path(expected))


def test_removed_format_option_is_rejected(capsys):
    with pytest.raises(SystemExit) as error:
        seed._parser().parse_args(["--format", "output_html_v1"])
    assert error.value.code == 2
    assert "unrecognized arguments: --format" in capsys.readouterr().err


@pytest.mark.parametrize("format_id", ["text", "output_html_v1"])
def test_submitted_seed_uses_the_artifact_format(format_id):
    from uuid import uuid4
    from app.content.candidate_workspace_identity import workspace_content_hash
    from app.schemas.workspace import CandidateWorkspaceArtifactRevisionCreate
    from app.schemas.workspace_output import CandidateWorkspaceOutputTransactionCreate
    from app.core.output_html_operations import apply_ops
    from html_format_helpers import DOCUMENT

    content = DOCUMENT if format_id == "output_html_v1" else "Plain draft"
    artifact_id = str(uuid4())
    artifact = {"artifact_id": artifact_id, "format": format_id, "latest_revision": {
        "revision_id": str(uuid4()), "content_hash": workspace_content_hash(content), "content": content}}
    candidate = Mock()
    candidate.get.side_effect = [
        {"deliverables": [{"key": "memo", "eligible_artifact_ids": [artifact_id]}]},
        artifact, {"status": "ready"},
    ]
    candidate.post.side_effect = [{}, {"score_job_id": "score-job"}]
    candidate.request.return_value = {"selected_artifact_id": artifact_id}
    assert seed._prepare_submitted_session(candidate, session_id="session", progress=Mock()) == "score-job"
    save = candidate.post.call_args_list[0].kwargs["json_payload"]
    if format_id == "output_html_v1":
        transaction = CandidateWorkspaceOutputTransactionCreate.model_validate(save)
        updated = apply_ops(content, [op.model_dump() for op in transaction.ops]).decode()
        assert seed.SYNTHETIC_QA_BODY in updated
    else:
        revision = CandidateWorkspaceArtifactRevisionCreate.model_validate(save)
        assert revision.content == seed.SYNTHETIC_QA_BODY
    assert save["base_revision_id"] == artifact["latest_revision"]["revision_id"]
