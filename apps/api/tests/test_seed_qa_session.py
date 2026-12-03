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


def test_document_bootstrap_does_not_reuse_an_unrelated_family(monkeypatch, tmp_path):
    monkeypatch.setenv("AIW_DATABASE_URL", "sqlite:///:memory:")
    from scripts import mint_variant, seed_units

    manifest = tmp_path / "manifest.yaml"
    manifest.touch()
    monkeypatch.setattr(mint_variant, "load_manifest", lambda path: {"name": "Recovery day", "materials_dir": "materials"})
    curate = Mock()
    publish = Mock(return_value={"publish_status": "published"})
    monkeypatch.setattr(seed, "curate_family", curate)
    monkeypatch.setattr(seed, "publish_family", publish)
    flow = {"attempts": [{"key": "attempt_1", "source_pack_id": "document"}]}
    unrelated = {"id": "other", "case_id": "other-case", "status": "published", "flow_config": flow}
    recovery = {"id": "recovery", "case_id": "recovery-case", "status": "published", "flow_config": flow}
    mint = Mock(return_value=("recovery", {**recovery, "status": "generated"}))
    monkeypatch.setattr(seed_units, "mint_family", mint)
    client = Mock()
    def get(path, *, step):
        if path == "/v1/task-families?limit=500":
            return {"items": [unrelated, recovery] if publish.called else [unrelated]}
        if path == "/v1/source-packs":
            return {"items": [{"id": "document", "materials": [{"metadata": {
                "candidate_visible": True, "deliverable": "plan",
                "ai_draft": True, "content_mode": "output_html_v1",
            }}]}]}
        if path == "/v1/cases":
            return {"items": [{"id": "other-case", "title": "Other task"},
                              {"id": "recovery-case", "title": "Recovery day"}]}
        if path == "/v1/workers/health":
            return {"overall_status": "ok"}
        if path == "/v1/task-families/recovery" and publish.called:
            return recovery
        raise AssertionError(f"Unexpected GET {path}")

    client.get.side_effect = get
    messages = []
    for _ in range(2):
        assert seed.ensure_document_family(
            client, manifest_path=manifest, tenant_id="tenant_a",
            progress=messages.append, poll_deadline_seconds=10, poll_interval=0.1,
        ) == recovery
    assert mint.call_count == curate.call_count == publish.call_count == 1
    assert (mint.call_args.kwargs["manifest_path"], mint.call_args.kwargs["tenant_id"]) == (manifest, "tenant_a")
    assert publish.call_args.kwargs["manifest_path"] == manifest
    assert len(messages) == 2
    assert "Created" in messages[0] and "exists" in messages[1]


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


@pytest.mark.parametrize("content_mode", [None, "deck_html_v1", "output_html_v1"])
def test_family_selection_uses_the_pack_materials(content_mode):
    pack = {"id": "pack", "materials": [{"metadata": {
        "candidate_visible": True, "deliverable": "memo", "ai_draft": True, "content_mode": content_mode}}]}
    family = {"id": "family", "status": "published", "flow_config": {
        "attempts": [{"key": "attempt_1", "source_pack_id": "pack"}]}}
    assert seed.select_published_document_family([family], {"pack": pack}) == family


@pytest.mark.parametrize("retired_metadata", [
    {"content_mode": "document_v1"},
    {"presentation_type": "email"},
    {"presentation_type": "document", "content_mode": "text"},
])
def test_family_selection_skips_a_retired_deliverable_even_with_a_live_draft(retired_metadata):
    draft = {"candidate_visible": True, "deliverable": "plan", "ai_draft": True}
    pack = {"id": "pack", "materials": [
        {"metadata": {**draft, "content_mode": "output_html_v1"}},
        {"metadata": {**draft, "deliverable": "email", **retired_metadata}},
    ]}
    family = {"id": "family", "case_id": "case", "status": "published", "flow_config": {
        "attempts": [{"key": "attempt_1", "source_pack_id": "pack"}]}}
    assert seed.select_published_document_family(
        [family], {"pack": pack}, preferred_title="Recovery day", case_titles_by_id={"case": "Recovery day"},
    ) is None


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
