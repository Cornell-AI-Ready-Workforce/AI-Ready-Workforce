"""A real v3 feedback handoff, with every queued job drained in-process."""

import asyncio
from collections import Counter
from urllib.parse import urlsplit

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import engine
from app.models.jobs import JobRunModel
from app.providers import registry
from scale_seed_fixture import synthetic_manifest
from scripts import scale_workload as workload
from scripts.scale_post_submit import debrief_state, post_submit


@pytest.mark.postgres
@pytest.mark.parametrize("condition", ["ai_feedback", "ai_feedback_chat"])
def test_real_v3_post_submit_reaches_reflection_reaction_and_task2(client, monkeypatch, tmp_path, condition):
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    monkeypatch.setattr(get_settings(), "git_sha", "a" * 40)
    monkeypatch.setattr(registry, "SmokeProvider", registry.SmokeProvider)
    workload.install_provider(0)
    catalog = workload.create_catalog(client, "scale-0", synthetic_manifest(tmp_path / "pack"),
                                      feedback_condition=condition)
    row = workload.prepare(client, workload.launch(client, workload.create_participant(client, catalog)))
    failures, replies, order = Counter(), {}, []

    async def request(method, path, route, headers, *, expected=200, conditional=False, waiting=False, **kwargs):
        response = client.request(method, urlsplit(path).path, headers=headers, **kwargs)
        assert response.status_code == expected, (route, response.status_code)
        replies[route] = response.json()
        order.append(route)
        if route in {"submit", "feedback_chat_post"}:
            # Match scale_workload.score: execute due work before trying to poll its result.
            workload.score(row)
            with engine.connect() as conn:
                unfinished = conn.execute(select(JobRunModel.id).where(
                    JobRunModel.target_id == row["session_id"],
                    JobRunModel.status.in_(["pending", "running", "retrying"]),
                )).first()
            assert unfinished is None, "test cannot poll without a worker for unfinished work"
        return replies[route]

    root = f"http://localhost/v1/sessions/{row['session_id']}"
    completed = asyncio.run(asyncio.wait_for(post_submit(
        "http://localhost", root, row["headers"], row, request=request, lifecycle_failures=failures,
        score_deadline_seconds=5, post_poll_seconds=.01, chat_poll_seconds=.01,
    ), timeout=30))
    assert completed and not failures
    feedback = replies["debrief"]
    assert feedback["scoring_protocol"] == "steps_v1" and feedback.get("summary_strip") is None
    assert debrief_state(feedback) == "ready"
    assert replies["scoring_job"]["status"] == "completed"
    assert replies["self_assessment_get"]["recorded"]
    assert not replies["self_assessment_get"]["required"]
    assert feedback["feedback_condition"] == condition
    if condition == "ai_feedback_chat":
        chat = replies["feedback_chat"]
        assert chat["available"] and chat["suggestion_chips"]
        reply = replies["feedback_chat_post"]["reply"]
        assert reply["status"] == "pending"
        assert next(message for message in chat["messages"] if message["id"] == reply["id"])["status"] == "delivered"
    else:
        assert "feedback_chat" not in replies and "feedback_chat_post" not in replies
    assert replies["self_reflection"]["recorded"] and replies["self_reflection"]["score_state"] == "ready"
    assert replies["feedback_reaction"]["recorded"]
    assert order.index("self_reflection") < order.index("feedback_reaction") < order.index("task_2_launch")
    # The same cached link the frontend uses survives reflection and reaction.
    task2 = replies["task_2_launch"]
    assert task2["session_id"] != row["session_id"] and task2["access_token"] and task2["candidate_id"]
    task2_root = f"/v1/sessions/{task2['session_id']}/workspace"
    headers = {"Authorization": "Bearer " + task2["access_token"]}
    assert replies["task_2_pause"]["timebox_state"] == "paused"
    resumed = client.post(f"/v1/sessions/{task2['session_id']}/timebox/resume", headers=headers)
    assert resumed.status_code == 200
    progress = client.get(task2_root + "/progress", headers=headers)
    assert progress.status_code == 200
    slots = progress.json()["deliverables"]
    assert len(slots) == 2
    for slot in slots:
        artifact = client.get(task2_root + "/artifacts/" + slot["eligible_artifact_ids"][0], headers=headers)
        assert artifact.status_code == 200
        assert artifact.json()["format"] == "output_html_v1"
        assert isinstance(artifact.json()["latest_revision"]["content"], str)
    workload.prepare(client, {**task2, "tenant_id": row["tenant_id"]})
