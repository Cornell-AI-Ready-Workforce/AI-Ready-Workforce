"""The bench uses the product's save contracts for document and email outputs."""
import asyncio
import os
import subprocess

import httpx
import pytest

from app.core.deck_html import flatten_text
from app.core.output_html import parse_output
from scale_artifact_fixture import OutputWorkspace
from scripts import scale_workload, workspace_load


@pytest.fixture
def outputs(monkeypatch):
    monkeypatch.setattr(scale_workload, "candidate_headers", lambda *args: {"Authorization": "Bearer synthetic"})
    return OutputWorkspace()


def test_prepare_saves_document_and_email_outputs(outputs):
    with outputs.client() as client:
        result = scale_workload.prepare(client, outputs.row)
    assert [profile for profile, _payload in outputs.saved] == ["document", "email"]
    assert result["artifact_id"] == outputs.artifacts["email"]["artifact_id"]
    assert all(payload["schema_version"] == "output_transaction_v1" for _profile, payload in outputs.saved)


@pytest.mark.parametrize("profile", ["document", "email"])
def test_save_uses_output_ops_and_preserves_other_fields(outputs, profile):
    artifact = outputs.artifacts[profile]
    headers = {node.get("data-field"): flatten_text(node) for node in parse_output(artifact["latest_revision"]["content"])
               .xpath('//*[@data-field]')}
    text = "a < b & c > d"
    with outputs.client() as client:
        scale_workload.save(client, {**outputs.row, "artifact_id": artifact["artifact_id"]}, content=text)
    _profile, payload = outputs.saved[0]
    [operation] = payload["ops"]
    root = parse_output(artifact["latest_revision"]["content"])
    assert flatten_text(root.xpath(f'//*[@data-id="{operation["id"]}"]')[0]) == text
    assert {node.get("data-field"): flatten_text(node) for node in root.xpath('//*[@data-field]')} == headers
    assert "content" not in payload and "base_content_hash" not in payload


def test_unknown_save_format_fails_before_post_and_names_only_the_type(outputs):
    artifact = outputs.artifacts["document"]
    artifact["format"] = "workbook"
    with outputs.client() as client, pytest.raises(ValueError, match="^scale_artifact_format_unsupported:workbook$"):
        scale_workload.save(client, {**outputs.row, "artifact_id": artifact["artifact_id"]})
    assert outputs.posts == []




@pytest.mark.parametrize("format_id", ["text", "csv", "json", "html_text"])
def test_text_save_uses_the_text_contract(format_id):
    from scripts.scale_artifacts import revision_payload
    payload = revision_payload({"format": format_id, "latest_revision": {
        "content": "before", "revision_id": "revision", "content_hash": "hash"}}, content="after")
    assert payload["content"] == "after" and payload["base_content_hash"] == "hash"
    assert "ops" not in payload and "document_transaction" not in payload


@pytest.mark.parametrize("profile", ["document", "email"])
@pytest.mark.parametrize("mode", ["batch", "score-burst"])
def test_load_saves_both_output_profiles_with_the_same_payload_contract(outputs, monkeypatch, profile, mode):
    artifact = outputs.artifacts[profile]
    participant = dict(session_id=outputs.session_id, token="synthetic", artifact_id=artifact["artifact_id"],
                       save_contents=["a < b", "c & d"])
    with outputs.client() as client:
        if mode == "score-burst":
            monkeypatch.setattr(workspace_load.requests.Session, "request", lambda session, method, url, **kwargs:
                                client.request(method, url, headers=dict(session.headers), **kwargs))
            report = workspace_load.run_load("http://localhost", [participant], active_seconds=0, interval_seconds=.001)
            assert report["passed"], report
        else:
            original = httpx.AsyncClient
            monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(
                transport=httpx.MockTransport(outputs.respond), **kwargs))
            report = asyncio.run(workspace_load.run_batch_load("http://localhost", [participant], active_seconds=.02,
                                                              launch_seconds=0, idle_poll_seconds=.005,
                                                              active_poll_seconds=.005, save_interval_seconds=.005))
            assert not report["failures"], report
    assert outputs.saved and all(saved_profile == profile for saved_profile, _payload in outputs.saved)


def test_batch_launch_prepares_both_profiles_and_repeats_default_saves(outputs, monkeypatch):
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(outputs.respond), **kwargs))
    report = asyncio.run(workspace_load.run_batch_load(
        "http://localhost", [{"launch_token": "synthetic"}], active_seconds=.02, launch_seconds=0,
        idle_poll_seconds=.005, active_poll_seconds=.005, save_interval_seconds=.005))
    assert report["active_completed"] == 1 and not report["failures"]
    assert [profile for profile, _payload in outputs.saved[:2]] == ["document", "email"]
    assert len(outputs.saved) > 2
    for _profile, payload in outputs.saved:
        [operation] = payload["ops"]
        assert operation["html"] != operation["expected_text"]


@pytest.mark.parametrize("profile", ["document", "email"])
def test_replay_packet_reads_the_same_output_text_as_the_product(outputs, profile):
    from aiw_scoring.packets import content_lines
    from app.content.formats import format_spec
    revision = outputs.artifacts[profile]["latest_revision"]
    assert content_lines(revision["content"], revision["metadata"]) == (
        format_spec("output_html_v1").scoring_text(revision["content"]).split("\n"))


@pytest.mark.parametrize("mode", ["batch", "score-burst"])
def test_load_unknown_format_fails_without_posting_content(outputs, monkeypatch, mode):
    artifact = outputs.artifacts["document"]
    artifact["format"] = "workbook"
    participant = dict(session_id=outputs.session_id, token="synthetic", artifact_id=artifact["artifact_id"],
                       save_contents=["a", "b"])
    with outputs.client() as client:
        if mode == "score-burst":
            monkeypatch.setattr(workspace_load.requests.Session, "request", lambda session, method, url, **kwargs:
                                client.request(method, url, headers=dict(session.headers), **kwargs))
            report = workspace_load.run_load("http://localhost", [participant], active_seconds=0, interval_seconds=.001)
            assert report["errors"] == {"scale_artifact_format_unsupported:workbook": 1}
        else:
            original = httpx.AsyncClient
            monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(
                transport=httpx.MockTransport(outputs.respond), **kwargs))
            with pytest.raises(ValueError, match="^scale_artifact_format_unsupported:workbook$"):
                asyncio.run(workspace_load.run_batch_load("http://localhost", [participant], active_seconds=.02,
                                                         launch_seconds=0, idle_poll_seconds=.005))
    assert not any(path.endswith("/revisions") for path in outputs.posts)


@pytest.mark.parametrize("profile", ["document", "email"])
def test_bench_tool_turn_reads_either_output_profile(outputs, monkeypatch, profile, caplog):
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    monkeypatch.setenv("AIW_DATABASE_URL", os.environ.get(
        "AIW_DATABASE_URL", "postgresql+psycopg://synthetic:synthetic@localhost:1/synthetic"))
    from app.providers import registry
    from app.providers.contracts import AssistantToolExchange
    artifact = outputs.artifacts[profile]
    monkeypatch.setattr(registry, "SmokeProvider", registry.SmokeProvider)
    monkeypatch.setattr("app.providers.smoke_provider._smoke_workspace_context", lambda _prompt: {"artifacts": [artifact]})
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    scale_workload.install_provider(0)
    provider = registry.SmokeProvider(agent_type="assistant")
    import json
    caplog.set_level("INFO", logger="aiw.scale")
    seed = scale_workload.TURN_SEED.set(42)
    delays = scale_workload.MODEL_DELAYS.set([])
    try:
        read = provider.workspace_turn("")
    finally:
        scale_workload.TURN_SEED.reset(seed)
        scale_workload.MODEL_DELAYS.reset(delays)
    assert [json.loads(r.message) for r in caplog.records if r.name == "aiw.scale"] == [
        {"event": "scale_model_call", "seed": 42, "delay_ms": 0},
    ]
    assert read.tool_name == "read" and read.arguments == {"artifact_id": artifact["artifact_id"]}
    exchange = AssistantToolExchange(tool_call_id=read.tool_call_id, tool_name="read", arguments=read.arguments,
                                     output={"content": artifact["latest_revision"]["content"]})
    assert provider.workspace_turn("", tool_history=(exchange,)).kind == "assistant_message"
    assert len(sleeps) == 2


def test_manifest_path_is_not_logged_on_command_failure(tmp_path, monkeypatch, capsys):
    from scripts import scale_gate
    manifest = str(tmp_path / "synthetic-pack/manifest.yaml")
    command = ["example", "--family-manifest", manifest]
    received = []

    def popen(args, **kwargs):
        received.append(args)
        return type("Process", (), {"returncode": 1, "communicate": lambda self: (None, None)})()

    monkeypatch.setattr(scale_gate.subprocess, "Popen", popen)
    with pytest.raises(subprocess.CalledProcessError) as error:
        scale_gate.run(command)
    assert received == [command]
    assert manifest not in capsys.readouterr().out and manifest not in str(error.value)
