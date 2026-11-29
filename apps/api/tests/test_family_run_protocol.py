import copy
from datetime import datetime
from uuid import UUID

import pytest

from app.repositories.runtime import case_repository
from app.repositories.store import store
from app.services import assessment_runs_lifecycle as runs
from authored_manifest_files import first_attempt_only
from test_sync_family_script import active_rows, authored_activation

__all__ = ['authored_activation']


def test_activation_rejects_protocol_shrink_referenced_by_open_runs(client, admin_headers, authored_activation):
    family, payload, _ = authored_activation
    blocking_ids = []
    for status, keys in (("draft", ["attempt_1", "attempt_2"]),
                         ("active", ["attempt_1", "attempt_2"]),
                         ("closed", ["attempt_1", "attempt_2"]),
                         ("active", ["attempt_1"])):
        run = client.post("/v1/assessment-runs", headers=admin_headers, json={
            "title": "Protocol shrink", "task_family_id": str(family.id),
            "status": status, "attempt_keys": keys,
            "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"},
        })
        assert run.status_code == 201, run.text
        if status != "closed" and "attempt_2" in keys:
            blocking_ids.append(run.json()["id"])
    first_attempt_only(family.id, payload)
    before = copy.deepcopy(active_rows(family))
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "activation_attempts_referenced_by_open_runs:" + ",".join(sorted(blocking_ids))
    assert active_rows(family) == before
    persisted = case_repository.get_task_family(family.id)
    assert persisted.version == family.version
    assert persisted.activated_at == family.activated_at
    for run_id in blocking_ids:
        closed = client.patch(f"/v1/assessment-runs/{run_id}", headers=admin_headers, json={"status": "closed"})
        assert closed.status_code == 200, closed.text
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 200, response.text

    # A run left behind by the earlier race must block even an unchanged protocol.
    run = client.post("/v1/assessment-runs", headers=admin_headers,
        json={"title": "Legacy run", "task_family_id": str(family.id), "status": "active",
              "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"}})
    assert run.status_code == 201, run.text
    run_id = UUID(run.json()["id"])
    store.assessment_runs[run_id] = {**store.assessment_runs[run_id], "attempt_keys": ["attempt_1", "already_removed"]}
    before = copy.deepcopy(active_rows(family))
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == f"activation_attempts_referenced_by_open_runs:{run_id}"
    assert active_rows(family) == before
    persisted = case_repository.get_task_family(family.id)
    assert persisted.version == before["family"]["version"]
    assert persisted.activated_at == datetime.fromisoformat(before["family"]["activated_at"])


@pytest.mark.parametrize("first_writer", ["activation", "run"])
def test_run_creation_serializes_with_activation(client, admin_headers, authored_activation, monkeypatch, first_writer):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic
    from sqlalchemy import text
    from app.api.v1.endpoints import task_families
    from app.db.session import SessionLocal

    family, payload, _ = authored_activation
    first_attempt_only(family.id, payload)
    first_paused, second_advanced, release_first = Event(), Event(), Event()
    generate = task_families.generate_from_authored_case
    select_attempts = runs._selected_attempt_keys

    def pause(writer):
        if writer == first_writer:
            first_paused.set()
            assert release_first.wait(15), "first writer was not released"
        else:
            second_advanced.set()

    def generate_after_guard(*args, **kwargs):
        pause("activation")
        return generate(*args, **kwargs)

    def select_after_family_read(*args, **kwargs):
        pause("run")
        return select_attempts(*args, **kwargs)

    monkeypatch.setattr(task_families, "generate_from_authored_case", generate_after_guard)
    monkeypatch.setattr(runs, "_selected_attempt_keys", select_after_family_read)
    requests = {
        "activation": (f"/v1/task-families/{family.id}/activate", payload),
        "run": ("/v1/assessment-runs", {"title": "Concurrent run", "task_family_id": str(family.id), "status": "active",
            "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"}}),
    }

    def send(writer):
        path, body = requests[writer]
        return client.post(path, headers=admin_headers, json=body)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(send, first_writer)
        try:
            assert first_paused.wait(15)
            second_writer = "run" if first_writer == "activation" else "activation"
            second = executor.submit(send, second_writer)
            deadline = monotonic() + 15
            while not second_advanced.is_set():
                with SessionLocal() as db:
                    blocked_on_family = db.scalar(text("""
                        SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                        WHERE datname = current_database() AND wait_event_type = 'Lock'
                        AND query LIKE '%task_families%')
                    """))
                if blocked_on_family:
                    break
                assert monotonic() < deadline, "second writer neither read nor waited on the family"
                second_advanced.wait(0.01)
        finally:
            release_first.set()
        responses = {first_writer: first.result(timeout=15), second_writer: second.result(timeout=15)}
    run = responses["run"]
    activation = responses["activation"]
    assert run.status_code == 201, run.text
    if first_writer == "activation":
        assert activation.status_code == 200, activation.text
        assert run.json()["attempt_keys"] == ["attempt_1"]
    else:
        assert activation.status_code == 409, activation.text
        assert activation.json()["detail"] == "activation_attempts_referenced_by_open_runs:" + run.json()["id"]
        assert run.json()["attempt_keys"] == ["attempt_1", "attempt_2"]
