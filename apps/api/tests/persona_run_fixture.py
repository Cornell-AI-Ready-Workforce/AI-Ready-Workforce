"""Synthetic workspace, assessment exports and local stack substitutes for persona runs."""

import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx

from scripts.persona_run import command, player


def stored_exports(client, admin_headers):
    from app.core.principal_context import PrincipalContext, with_principal
    from app.schemas.contracts import Interpretation, Report
    from app.services.research_exports import build_derived_research_export, build_raw_research_export
    from helpers import persist_scored_result, steps_score
    from test_ws19_research_exports import _seed_attempt_pair

    run, ids = _seed_attempt_pair(client, admin_headers)
    sid = UUID(ids[0])
    persist_scored_result(sid, steps_score(sid, levels={"description": 5}))
    score = steps_score(sid, levels={"description": 1})
    score.session_record.dimensions["description"].item_statuses = {"blocked": "no"}
    persist_scored_result(sid, score, report=Report(
        session_id=sid, score_result=score, interpretation=Interpretation(summary="Synthetic"),
    ))
    with with_principal(PrincipalContext(tenant_id="tenant_a", user_id="export-test", actor_type="staff")):
        derived = build_derived_research_export(run_id=UUID(run["id"]), tenant_id="tenant_a")
        with build_raw_research_export(run_id=UUID(run["id"]), tenant_id="tenant_a") as raw:
            return ids[0], run["id"], {"derived": derived, "raw": raw.read()}


def workspace_client(sid, run, aid, rev, job, message, slot, source_id, saved_rev):
    artifact = {"artifact_id": aid, "status": "output", "format": "output_html_v1", "read_only": False,
                "title": "synthetic", "latest_revision": {"revision_id": rev, "content": "old"}}
    source = {"artifact_id": source_id, "status": "source", "format": "text", "read_only": True,
              "title": "synthetic source"}
    conversation = {"items": []}
    policy = {"preflight_acknowledged": True, "feedback_condition": "ai_feedback_chat"}
    routes = {
        "assessment-launch": {"session_id": sid, "access_token": "private-token"},
        sid: {"id": sid, "status": "active", "policy": policy},
        "events": {},
        "progress": {"deliverables": [slot], "timebox_state": "running", "timebox_remaining_seconds": 143},
        "artifacts": {"items": [artifact, source]},
        "conversation": conversation,
        "messages": {"message_id": message},
        "turn": {},
        aid: artifact,
        "score-preflight": {"status": "ready"},
        "submit": {"score_job_id": job},
        "self-assessment": {"required": False},
        "scoring-job": {"status": "completed", "job_id": job},
        "debrief": {"session_id": sid, "run_id": run, "scoring_protocol": "steps_v1",
                    "feedback_condition": "ai_feedback_chat",
                    "card_check": {"status": "ok"}, "fluency_sections": [{"line": "synthetic card"}],
                    "participant_email": "private@example.test"},
        "feedback-chat": {"suggestion_chips": ["synthetic"], "messages": [
            {"id": "reply", "status": "delivered", "role": "assistant", "text": "synthetic reply"}]},
        "feedback-reaction": {},
    }

    def respond(request):
        path = request.url.path
        key = path.split("/")[-1]
        if path.endswith("/workspace/messages"):
            assert json.loads(request.content)["attached_artifact_ids"] == [source_id]
        if key == "turn":
            conversation["items"].append({"kind": "assistant_turn", "request_message_id": message,
                                           "outcome": "completed"})
        if key == aid:
            assert request.url.params["open_trigger"] == "candidate"
        if key == "selection":
            assert request.method == "PUT" and path.endswith("/deliverables/memo/selection")
            assert slot["selected_artifact_id"] != aid
            slot["selected_artifact_id"] = json.loads(request.content)["artifact_id"]
            return httpx.Response(200, json=slot)
        if key == "submit":
            assert slot["selected_artifact_id"] == aid
        if key == "revisions":
            payload = json.loads(request.content)
            assert payload["base_revision_id"] == rev and payload["schema_version"] == "output_transaction_v1"
            assert payload["ops"] == [{"id": "p1", "kind": "set_text", "html": "new", "expected_text": "old"}]
            artifact["latest_revision"] = {"content": "new", "revision_id": saved_rev}
            return httpx.Response(201, json={"artifact": artifact})
        if path.endswith("/feedback-chat/messages"):
            return httpx.Response(202, json={"reply": {"id": "reply"}})
        return httpx.Response(200, json=routes[key])

    client = httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(respond))
    return client


def stub_runs(monkeypatch, tmp_path):
    from scripts import generation_tooling, research_export_client, seed_qa_session

    task = player.Task(1, {}, {"item": "test"}, {"item": "hard"}, {"item": "description"}, {})
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    data = {"scoring": {}}
    monkeypatch.setattr(command, "read_folder", lambda folder: data.copy())
    monkeypatch.setattr(command, "tasks", lambda unit: [task])
    monkeypatch.setattr(seed_qa_session, "load_local_runtime_env", lambda: None)
    monkeypatch.setattr(generation_tooling, "client_from_args", lambda args: SimpleNamespace(headers={}))
    monkeypatch.setattr(player.Player, "load", lambda *args: SimpleNamespace(model="stub"))
    monkeypatch.setattr(research_export_client, "download_research_export",
                        lambda *args, **kwargs: SimpleNamespace(content=b""))
    monkeypatch.setattr(command, "scores", lambda *args: [{"judged": {"item": "no"}}])
    attempts = []

    def seed(*args, **kwargs):
        attempts.append(str(uuid4()))
        return {"run_id": attempts[-1]}

    monkeypatch.setattr(seed_qa_session, "seed_qa_session", seed)
    args = [str(bundle), "--model", "stub", "--base-url", "http://localhost"]
    return args, data, attempts
