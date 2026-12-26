from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import event
from sqlalchemy.engine import Engine

from test_assessment_invite_delivery import _configure_invites, _create_run_with_participants, _restore_invite_settings
from test_submission_finalization import (
    _submit, assessment, hold_at_mirror, launched_workspace_session, wait_for_lock_waiter, wiped,
)
from test_submission_lock_order import _participant

__all__ = ["assessment", "launched_workspace_session", "wiped"]


def test_batch_send_inserts_its_jobs_in_one_statement_after_every_token(client, admin_headers) -> None:
    run, _participants, _preview = _create_run_with_participants(
        client, admin_headers,
        [(f"Candidate {index}", f"candidate.{index}@example.test") for index in range(3)],
    )
    writes: list[str] = []

    def record(_conn, _cursor, statement, _parameters, _context, _many):
        if statement.startswith(("INSERT INTO job_runs", "UPDATE assessment_participants")):
            writes.append(statement.split()[2 if statement.startswith("INSERT") else 1])

    event.listen(Engine, "before_cursor_execute", record)
    previous = _configure_invites()
    try:
        response = client.post(f"/v1/assessment-runs/{run['id']}/send-invites", headers=admin_headers)
    finally:
        _restore_invite_settings(previous)
        event.remove(Engine, "before_cursor_execute", record)

    assert response.json()["queued_count"] == 3
    # The first job insert locks the tenant's dispatch summary row until commit.
    assert writes == ["assessment_participants", "job_runs"]


def test_single_send_locks_its_participant_before_the_job_insert(client, admin_headers) -> None:
    _run, (participant,), _preview = _create_run_with_participants(
        client, admin_headers, [("Candidate", "candidate@example.test")])
    order: list[str] = []

    def record(_conn, _cursor, statement, _parameters, _context, _many):
        if "assessment_participants" in statement and statement.endswith("FOR KEY SHARE"):
            order.append("participant lock")
        elif statement.startswith("INSERT INTO job_runs"):
            order.append("job insert")

    event.listen(Engine, "before_cursor_execute", record)
    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-participants/{participant['id']}/send-invite", headers=admin_headers)
    finally:
        _restore_invite_settings(previous)
        event.remove(Engine, "before_cursor_execute", record)

    assert response.status_code == 202, response.text
    assert order == ["participant lock", "job insert"]


def test_batch_send_and_a_submission_of_the_same_run_both_succeed(client, admin_headers, assessment, monkeypatch) -> None:
    run_id = _participant(assessment["session_id"]).run_id
    created = client.post(f"/v1/assessment-runs/{run_id}/participants", headers=admin_headers,
                          json={"participant_label": "Next", "participant_email": "next@example.test"})
    assert created.status_code == 201, created.text
    previous = _configure_invites()
    try:
        # The submission has locked the dispatch summary with its score job and locks its participant next.
        with hold_at_mirror(monkeypatch) as (held, release, holder), ThreadPoolExecutor(2) as pool:
            submitted = pool.submit(_submit, client, assessment)
            assert held.wait(timeout=30)
            sent = pool.submit(client.post, f"/v1/assessment-runs/{run_id}/send-invites", headers=admin_headers)
            wait_for_lock_waiter(holder[0])
            release.set()
            submitted, sent = submitted.result(timeout=30), sent.result(timeout=30)
    finally:
        _restore_invite_settings(previous)
    assert submitted.status_code == 200, submitted.text
    assert sent.json()["queued_count"] == 1, sent.text
