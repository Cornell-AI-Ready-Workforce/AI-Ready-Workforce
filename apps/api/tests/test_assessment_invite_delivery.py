from __future__ import annotations

from error_log_helpers import SENTINEL, error_logs as error_logs

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.db.session import SessionLocal
from app.models.assessments import (
    AssessmentParticipantModel,
)
from app.models.email import (
    EmailDeliveryModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.services.email_templates import EmailTemplateError
from app.services.assessment_invites import InviteDeliveryConfigError
from app.services.assessment_runs import _private_debrief_path
from app.services.org_directory import ensure_organization
from app.repositories.store import store
from app.repositories import audit
from app.repositories.runtime import governance_repository
from helpers import create_frozen_session
from app.services import assessment_runs_invites as invites


def _create_participant(client, admin_headers) -> dict:
    seeded_session = create_frozen_session()
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Invite delivery test",
            "task_family_id": str(seeded_session.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run_response.status_code == 201
    participant_response = client.post(
        f"/v1/assessment-runs/{run_response.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Candidate One",
            "participant_email": "candidate.one@example.test",
        },
    )
    assert participant_response.status_code == 201
    return participant_response.json()


def _create_run_with_participants(
    client,
    admin_headers,
    participants: list[tuple[str, str]],
) -> tuple[dict, list[dict], dict]:
    seeded_session = create_frozen_session()
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Batch invite delivery test",
            "task_family_id": str(seeded_session.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run_response.status_code == 201
    run = run_response.json()
    created: list[dict] = []
    for participant_label, participant_email in participants:
        response = client.post(
            f"/v1/assessment-runs/{run['id']}/participants",
            headers=admin_headers,
            json={
                "participant_label": participant_label,
                "participant_email": participant_email,
            },
        )
        assert response.status_code == 201
        created.append(response.json())
    preview_response = client.post(
        f"/v1/assessment-runs/{run['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Preview Candidate",
            "participant_email": "preview.candidate@example.test",
        },
    )
    assert preview_response.status_code == 201
    preview = preview_response.json()
    preview_payload = store.assessment_participants[preview["id"]]
    store.assessment_participants[preview["id"]] = {
        **preview_payload,
        "is_preview": True,
    }
    preview["is_preview"] = True
    return run, created, preview


def _configure_invites() -> tuple[str | None, str | None, str | None]:
    settings = get_settings()
    previous = (
        settings.resend_api_key,
        settings.email_from,
        settings.app_base_url,
    )
    settings.resend_api_key = "re_test_key"
    settings.email_from = "AI-Ready Workforce <invites@example.test>"
    settings.app_base_url = "https://workforce.example.test/"
    return previous


def _restore_invite_settings(previous: tuple[str | None, str | None, str | None]) -> None:
    settings = get_settings()
    settings.resend_api_key, settings.email_from, settings.app_base_url = previous


def test_batch_send_replay_is_a_no_op_without_token_rotation(
    client,
    admin_headers,
) -> None:
    run, participants, preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [
            ("Candidate One", "candidate.one@example.test"),
            ("Candidate Two", "candidate.two@example.test"),
        ],
    )
    original_token_hashes = {
        participant["id"]: store.assessment_participants[
            participant["id"]
        ]["launch_token_hash"]
        for participant in participants
    }
    previous = _configure_invites()
    try:
        first = client.post(
            f"/v1/assessment-runs/{run['id']}/send-invites",
            headers=admin_headers,
        )
        token_hashes_after_first = {
            participant["id"]: store.assessment_participants[
                participant["id"]
            ]["launch_token_hash"]
            for participant in participants
        }
        second = client.post(
            f"/v1/assessment-runs/{run['id']}/send-invites",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert first.status_code == 202
    assert first.json()["queued_count"] == 2
    assert first.json()["skipped_count"] == 0
    assert first.json()["failed_count"] == 0
    assert {
        (result["participant_label"], result["participant_email"])
        for result in first.json()["results"]
    } == {
        ("Candidate One", "candidate.one@example.test"),
        ("Candidate Two", "candidate.two@example.test"),
    }
    assert preview_participant["id"] not in {
        result["participant_id"] for result in first.json()["results"]
    }
    assert all(
        result["outcome"] == "queued"
        and result["reason"] is None
        and result["delivery"]["status"] == "queued"
        for result in first.json()["results"]
    )
    assert token_hashes_after_first != original_token_hashes

    assert second.status_code == 202
    assert second.json()["queued_count"] == 0
    assert second.json()["skipped_count"] == 2
    assert second.json()["failed_count"] == 0
    assert all(
        result["outcome"] == "skipped"
        and result["reason"] == "existing_delivery"
        and result["delivery"] is None
        for result in second.json()["results"]
    )
    assert {
        participant["id"]: store.assessment_participants[
            participant["id"]
        ]["launch_token_hash"]
        for participant in participants
    } == token_hashes_after_first

    with SessionLocal() as db:
        deliveries = db.scalars(
            select(EmailDeliveryModel).order_by(
                EmailDeliveryModel.assessment_participant_id
            )
        ).all()
        jobs = db.scalars(
            select(JobRunModel).where(
                JobRunModel.job_type == "send_email"
            )
        ).all()
    assert len(deliveries) == 2
    assert len(jobs) == 2
    assert all(
        row.idempotency_key == f"assessment_invite/{row.id}"
        for row in deliveries
    )
    assert all(
        row.html_body is not None
        and row.html_body.count(
            "__AIW_ASSESSMENT_LAUNCH_TOKEN__"
        )
        == 1
        and row.text_body is not None
        and row.text_body.count(
            "__AIW_ASSESSMENT_LAUNCH_TOKEN__"
        )
        == 1
        for row in deliveries
    )


def test_batch_send_eligibility_excludes_every_existing_delivery_state(
    client,
    admin_headers,
) -> None:
    delivery_statuses = (
        "queued",
        "sent",
        "delivered",
        "delivery_delayed",
        "bounced",
        "failed",
        "suppressed",
        "opened",
        "complained",
    )
    run, participants, _preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [
            ("Zero Delivery", "zero@example.test"),
            *[
                (
                    f"Existing {delivery_status}",
                    f"{delivery_status}@example.test",
                )
                for delivery_status in delivery_statuses
            ],
        ],
    )
    previous = _configure_invites()
    try:
        delivery_ids: dict[str, str] = {}
        for participant, delivery_status in zip(
            participants[1:],
            delivery_statuses,
            strict=True,
        ):
            response = client.post(
                f"/v1/assessment-participants/{participant['id']}/send-invite",
                headers=admin_headers,
            )
            assert response.status_code == 202
            delivery_ids[delivery_status] = response.json()["id"]
        with SessionLocal() as db:
            for delivery_status, delivery_id in delivery_ids.items():
                delivery = db.get(EmailDeliveryModel, delivery_id)
                assert delivery is not None
                delivery.status = delivery_status
            db.commit()

        response = client.post(
            f"/v1/assessment-runs/{run['id']}/send-invites",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 202
    payload = response.json()
    assert payload["queued_count"] == 1
    assert payload["skipped_count"] == len(delivery_statuses)
    assert payload["failed_count"] == 0
    result_by_label = {
        result["participant_label"]: result
        for result in payload["results"]
    }
    assert result_by_label["Zero Delivery"]["outcome"] == "queued"
    for delivery_status in delivery_statuses:
        result = result_by_label[f"Existing {delivery_status}"]
        assert result["outcome"] == "skipped"
        assert result["reason"] == "existing_delivery"


def test_batch_send_failures_include_every_participant_label_and_email(
    client,
    admin_headers,
) -> None:
    run, participants, _preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [
            ("Revoked Candidate", "revoked@example.test"),
            ("Launched Candidate", "launched@example.test"),
            ("Eligible Candidate", "eligible@example.test"),
        ],
    )
    revoked, launched, _eligible = participants
    revoked_response = client.post(
        (
            f"/v1/assessment-runs/{run['id']}/participants/"
            f"{revoked['id']}/revoke"
        ),
        headers=admin_headers,
        json={"reason": "Candidate withdrew"},
    )
    assert revoked_response.status_code == 200
    launch_token = launched["start_url"].split("token=", 1)[1]
    launched_response = client.post(
        "/v1/assessment-launch",
        json={"token": launch_token},
    )
    assert launched_response.status_code == 201

    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-runs/{run['id']}/send-invites",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 202
    payload = response.json()
    assert payload["queued_count"] == 1
    assert payload["skipped_count"] == 0
    assert payload["failed_count"] == 2
    failures = {
        result["reason"]: result
        for result in payload["results"]
        if result["outcome"] == "failed"
    }
    assert failures == {
        "participant_revoked": {
            "participant_id": revoked["id"],
            "participant_label": "Revoked Candidate",
            "participant_email": "revoked@example.test",
            "outcome": "failed",
            "reason": "participant_revoked",
            "detail": (
                "Participant invite cannot be queued because access was "
                "revoked."
            ),
            "delivery": None,
        },
        "assessment_already_launched": {
            "participant_id": launched["id"],
            "participant_label": "Launched Candidate",
            "participant_email": "launched@example.test",
            "outcome": "failed",
            "reason": "assessment_already_launched",
            "detail": (
                "Participant invite cannot be queued because the assessment "
                "was already launched."
            ),
            "delivery": None,
        },
    }


def test_batch_send_render_failure_is_safe_and_correlated(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    run, participants, _preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [("Render Failure", "render.failure@example.test")],
    )
    participant = participants[0]
    with SessionLocal() as db:
        participant_row = db.get(
            AssessmentParticipantModel,
            participant["id"],
        )
        assert participant_row is not None
        before_token_hash = participant_row.launch_token_hash
        before_expires_at = participant_row.launch_expires_at
    request_id = "opt-009-render-failure"
    previous = _configure_invites()

    def _fail_render(**_kwargs):
        raise EmailTemplateError(
            "template path /srv/private/templates/invite.html is unreadable"
        )

    monkeypatch.setattr(
        invites, "build_invite_message",
        _fail_render,
    )
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                f"/v1/assessment-runs/{run['id']}/send-invites",
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 202
    assert response.json()["request_id"] == request_id
    assert response.json()["results"] == [
        {
            "participant_id": participant["id"],
            "participant_label": "Render Failure",
            "participant_email": "render.failure@example.test",
            "outcome": "failed",
            "reason": "message_render_failed",
            "detail": (
                "Participant invite could not be rendered. "
                "Inspect the server logs for this participant before retrying."
            ),
            "delivery": None,
        }
    ]
    assert "/srv/private" not in response.text
    assert '"error_detail": "error_class=EmailTemplateError"' in caplog.text
    assert request_id in caplog.text
    with SessionLocal() as db:
        participant_row = db.get(
            AssessmentParticipantModel,
            participant["id"],
        )
        assert participant_row is not None
        assert participant_row.launch_token_hash == before_token_hash
        assert participant_row.launch_expires_at == before_expires_at
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 0
        )


def test_batch_send_queue_failure_rolls_back_every_delivery_and_token(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, participants, _preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [
            ("Rollback One", "rollback.one@example.test"),
            ("Rollback Two", "rollback.two@example.test"),
        ],
    )
    original_token_hashes = {
        participant["id"]: store.assessment_participants[
            participant["id"]
        ]["launch_token_hash"]
        for participant in participants
    }

    original_stage = invites.stage_email_delivery
    stage_calls = 0

    def _fail_second_stage(**kwargs):
        nonlocal stage_calls
        stage_calls += 1
        if stage_calls == 2:
            raise RuntimeError("job queue unavailable")
        return original_stage(**kwargs)

    monkeypatch.setattr(
        invites,
        "stage_email_delivery",
        _fail_second_stage,
    )
    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-runs/{run['id']}/send-invites",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "No batch invites were queued and no participant links were rotated "
        "because email queueing failed atomically. Retry the batch."
    )
    assert {
        participant["id"]: store.assessment_participants[
            participant["id"]
        ]["launch_token_hash"]
        for participant in participants
    } == original_token_hashes
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 0
        )
    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_invite_batch_failed"
        and item.get("resource_type") == "assessment_run"
        and item.get("resource_id") == run["id"]
    ]
    assert len(failures) == 1
    assert failures[0]["metadata"] == {
        "provider": "resend",
        "error_class": "RuntimeError",
    }


def test_batch_send_run_lookup_failure_is_audited_with_provider_label(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, _participants, _preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [],
    )

    def _fail_run_lookup(*_args, **_kwargs):
        raise RuntimeError("run lookup unavailable")

    monkeypatch.setattr(
        invites, "_get_run_payload",
        _fail_run_lookup,
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "email_provider", "ses")
    monkeypatch.setattr(settings, "ses_region", "us-east-1")
    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-runs/{run['id']}/send-invites",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_invite_batch_failed"
        and item.get("resource_type") == "assessment_run"
        and item.get("resource_id") == run["id"]
    ]
    assert len(failures) == 1
    assert failures[0]["metadata"] == {
        "provider": "ses",
        "error_class": "RuntimeError",
    }


def test_batch_send_configuration_failure_is_explicit_without_token_rotation(
    client,
    admin_headers,
    caplog,
) -> None:
    run, participants, _preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [("Configuration Candidate", "configuration@example.test")],
    )
    participant = participants[0]
    original_token_hash = store.assessment_participants[
        participant["id"]
    ]["launch_token_hash"]
    previous = _configure_invites()
    get_settings().resend_api_key = None
    request_id = "opt-009-batch-config"
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                f"/v1/assessment-runs/{run['id']}/send-invites",
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    assert response.json() == {
        "detail": (
            "Email delivery is currently unavailable. "
            "Check the email delivery configuration and retry."
        ),
        "error_code": "email_delivery_unavailable",
        "error_detail": (
            "Email delivery is currently unavailable. "
            "Check the email delivery configuration and retry."
        ),
        "request_id": request_id,
    }
    assert "AIW_RESEND_API_KEY" not in response.text
    assert '"error_detail": "error_class=InviteDeliveryConfigError; email_check=AIW_RESEND_API_KEY_missing"' in caplog.text
    assert request_id in caplog.text
    assert (
        store.assessment_participants[participant["id"]][
            "launch_token_hash"
        ]
        == original_token_hash
    )
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )


def test_batch_send_closed_run_queues_nothing(
    client,
    admin_headers,
) -> None:
    run, participants, _preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [("Closed Run Candidate", "closed.run@example.test")],
    )
    participant = participants[0]
    original_token_hash = store.assessment_participants[
        participant["id"]
    ]["launch_token_hash"]
    closed = client.patch(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200

    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-runs/{run['id']}/send-invites",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 409
    assert response.json()["detail"] == "assessment run is closed"
    assert (
        store.assessment_participants[participant["id"]][
            "launch_token_hash"
        ]
        == original_token_hash
    )
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 0
        )


def test_batch_send_is_staff_and_tenant_gated(
    client,
    admin_headers,
    candidate_headers,
) -> None:
    run, _participants, _preview_participant = _create_run_with_participants(
        client,
        admin_headers,
        [("Tenant Candidate", "tenant.candidate@example.test")],
    )
    candidate_response = client.post(
        f"/v1/assessment-runs/{run['id']}/send-invites",
        headers=candidate_headers,
    )
    ensure_organization("tenant_b")
    other_tenant_token = provisioned_access_token(
        role="admin",
        user_id="other-admin",
        tenant_id="tenant_b",
    ).access_token
    other_tenant_response = client.post(
        f"/v1/assessment-runs/{run['id']}/send-invites",
        headers={"Authorization": f"Bearer {other_tenant_token}"},
    )

    assert candidate_response.status_code == 403
    assert other_tenant_response.status_code == 404


@pytest.mark.parametrize(
    ("setting_name", "setting_value", "expected_detail"),
    [
        ("resend_api_key", None, "AIW_RESEND_API_KEY"),
        ("email_from", None, "AIW_EMAIL_FROM"),
        (
            "email_from",
            "not-an-address",
            "AIW_EMAIL_FROM",
        ),
        ("app_base_url", None, "AIW_APP_BASE_URL"),
        ("app_base_url", "workforce.example.test", "absolute HTTP"),
        ("app_base_url", "http://[invalid", "Invalid IPv6 URL"),
        (
            "assessment_token_secret",
            "not-64-hex",
            "assessment_launch_token_secret_invalid",
        ),
    ],
)
def test_send_invite_fails_explicitly_when_configuration_is_invalid(
    client,
    admin_headers,
    monkeypatch,
    setting_name: str,
    setting_value: str | None,
    expected_detail: str,
    caplog,
) -> None:
    participant = _create_participant(client, admin_headers)
    previous = _configure_invites()
    request_id = f"opt-009-{setting_name}"
    try:
        # Restore the invalid value before restoring the invite configuration;
        # fixture teardown would otherwise reinstate the temporary base URL.
        with monkeypatch.context() as patch:
            patch.setattr(get_settings(), setting_name, setting_value)
            with caplog.at_level("ERROR", logger="aiw.email_delivery"):
                response = client.post(
                    f"/v1/assessment-participants/{participant['id']}/send-invite",
                    headers={**admin_headers, "X-Request-ID": request_id},
                )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    assert response.json() == {
        "detail": (
            "Email delivery is currently unavailable. "
            "Check the email delivery configuration and retry."
        ),
        "error_code": "email_delivery_unavailable",
        "error_detail": (
            "Email delivery is currently unavailable. "
            "Check the email delivery configuration and retry."
        ),
        "request_id": request_id,
    }
    assert expected_detail not in response.text
    assert ('"error_detail": "error_class=InviteDeliveryConfigError; email_check=' + {
        ("resend_api_key", None): "AIW_RESEND_API_KEY_missing",
        ("email_from", None): "AIW_EMAIL_FROM_missing",
        ("email_from", "not-an-address"): "AIW_EMAIL_FROM_invalid",
        ("app_base_url", None): "AIW_APP_BASE_URL_missing",
        ("app_base_url", "workforce.example.test"): "AIW_APP_BASE_URL_invalid",
        ("app_base_url", "http://[invalid"): "AIW_APP_BASE_URL_invalid",
        ("assessment_token_secret", "not-64-hex"): "assessment_launch_token_secret_invalid",
    }[(setting_name, setting_value)] + '"') in caplog.text
    assert request_id in caplog.text


def test_configuration_failure_audit_write_does_not_replace_stable_response(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    participant = _create_participant(client, admin_headers)
    previous = _configure_invites()
    get_settings().resend_api_key = None
    request_id = "opt-009-audit-write-failure"

    def _fail_audit(_entry):
        raise RuntimeError("audit backend unavailable")

    monkeypatch.setattr(
        governance_repository, "append_audit_log",
        _fail_audit,
    )
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                (
                    "/v1/assessment-participants/"
                    f"{participant['id']}/send-invite"
                ),
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    assert response.json()["error_code"] == "email_delivery_unavailable"
    assert "AIW_RESEND_API_KEY" not in response.text
    assert "audit backend unavailable" not in response.text
    assert "email_delivery_failure_audit_failed" in caplog.text
    assert '"error_detail": "error_class=RuntimeError"' in caplog.text
    assert request_id in caplog.text
    assert "start_url" not in response.text


def test_single_invite_success_audit_failure_returns_committed_202(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    participant = _create_participant(client, admin_headers)
    previous = _configure_invites()
    request_id = "opt-009-single-success-audit"

    def _fail_audit(_entry):
        raise RuntimeError("audit backend unavailable")

    monkeypatch.setattr(
        governance_repository, "append_audit_log",
        _fail_audit,
    )
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                (
                    "/v1/assessment-participants/"
                    f"{participant['id']}/send-invite"
                ),
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 202
    delivery = response.json()
    assert delivery["status"] == "queued"
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 1
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 1
        )
    assert '"event": "email_delivery_success_audit_failed"' in caplog.text
    assert request_id in caplog.text
    assert delivery["id"] in caplog.text
    assert delivery["job_id"] in caplog.text
    assert '"error_detail": "error_class=RuntimeError"' in caplog.text


def test_batch_invite_success_audit_failure_returns_committed_202(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    run, _participants, _preview = _create_run_with_participants(
        client,
        admin_headers,
        [("Candidate One", "candidate.one@example.test")],
    )
    previous = _configure_invites()
    request_id = "opt-009-batch-success-audit"

    def _fail_audit(_entry):
        raise RuntimeError("audit backend unavailable")

    monkeypatch.setattr(
        governance_repository, "append_audit_log",
        _fail_audit,
    )
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                f"/v1/assessment-runs/{run['id']}/send-invites",
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 202
    assert response.json()["queued_count"] == 1
    assert response.json()["request_id"] == request_id
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 1
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 1
        )
    assert '"event": "email_delivery_success_audit_failed"' in caplog.text
    assert request_id in caplog.text
    assert run["id"] in caplog.text
    assert '"error_detail": "error_class=RuntimeError"' in caplog.text


def test_single_invite_enqueue_has_no_fallible_post_commit_read(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    participant = _create_participant(client, admin_headers)
    previous = _configure_invites()
    original_refresh = Session.refresh
    delivery_refreshes = 0

    def _fail_delivery_refresh(self, instance, *args, **kwargs):
        nonlocal delivery_refreshes
        if isinstance(instance, EmailDeliveryModel):
            delivery_refreshes += 1
            raise OperationalError(
                "SELECT email_deliveries",
                {},
                RuntimeError("connection dropped after commit"),
            )
        return original_refresh(self, instance, *args, **kwargs)

    monkeypatch.setattr(Session, "refresh", _fail_delivery_refresh)
    try:
        response = client.post(
            (
                "/v1/assessment-participants/"
                f"{participant['id']}/send-invite"
            ),
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    assert delivery_refreshes == 0
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 1
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 1
        )


def test_single_invite_rejects_recipient_change_during_token_reservation(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    from app.services import assessment_runs_records as run_records

    participant = _create_participant(client, admin_headers)
    original_update = run_records._update_active_participant

    def _edit_recipient_before_reservation(participant_id, **kwargs):
        with SessionLocal() as db:
            participant_row = db.get(
                AssessmentParticipantModel,
                str(participant_id),
            )
            assert participant_row is not None
            participant_row.participant_email = "edited@example.test"
            db.commit()
        return original_update(participant_id, **kwargs)

    monkeypatch.setattr(
        invites,
        "_update_active_participant",
        _edit_recipient_before_reservation,
    )
    previous = _configure_invites()
    try:
        with pytest.raises(
            RuntimeError,
            match=(
                "assessment participant email changed during invite "
                "reservation"
            ),
        ):
            client.post(
                (
                    "/v1/assessment-participants/"
                    f"{participant['id']}/send-invite"
                ),
                headers=admin_headers,
            )
    finally:
        _restore_invite_settings(previous)

    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )


def test_batch_invite_enqueue_has_no_fallible_post_commit_read(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, _participants, _preview = _create_run_with_participants(
        client,
        admin_headers,
        [("Candidate One", "candidate.one@example.test")],
    )
    previous = _configure_invites()
    original_refresh = Session.refresh
    delivery_refreshes = 0

    def _fail_delivery_refresh(self, instance, *args, **kwargs):
        nonlocal delivery_refreshes
        if isinstance(instance, EmailDeliveryModel):
            delivery_refreshes += 1
            raise OperationalError(
                "SELECT email_deliveries",
                {},
                RuntimeError("connection dropped after commit"),
            )
        return original_refresh(self, instance, *args, **kwargs)

    monkeypatch.setattr(Session, "refresh", _fail_delivery_refresh)
    try:
        response = client.post(
            f"/v1/assessment-runs/{run['id']}/send-invites",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 202
    assert response.json()["queued_count"] == 1
    assert delivery_refreshes == 0
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 1
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 1
        )


def test_single_invite_render_failure_is_safe_and_does_not_rotate_link(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    participant = _create_participant(client, admin_headers)
    with SessionLocal() as db:
        participant_row = db.get(
            AssessmentParticipantModel,
            participant["id"],
        )
        assert participant_row is not None
        before_token_hash = participant_row.launch_token_hash
        before_expires_at = participant_row.launch_expires_at
    request_id = "opt-009-single-render-failure"

    def _fail_render(**_kwargs):
        raise EmailTemplateError(
            "template path /srv/private/templates/invite.html is unreadable"
        )

    monkeypatch.setattr(
        invites, "build_invite_message",
        _fail_render,
    )
    previous = _configure_invites()
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                (
                    "/v1/assessment-participants/"
                    f"{participant['id']}/send-invite"
                ),
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    assert response.json() == {
        "detail": (
            "Email delivery did not complete. "
            "Use the request ID to investigate the server logs."
        ),
        "error_code": "email_message_render_failed",
        "error_detail": (
            "Email delivery did not complete. "
            "Use the request ID to investigate the server logs."
        ),
        "request_id": request_id,
    }
    assert "/srv/private" not in response.text
    assert '"error_detail": "error_class=EmailTemplateError"' in caplog.text
    assert request_id in caplog.text
    with SessionLocal() as db:
        participant_row = db.get(
            AssessmentParticipantModel,
            participant["id"],
        )
        assert participant_row is not None
        assert participant_row.launch_token_hash == before_token_hash
        assert participant_row.launch_expires_at == before_expires_at
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 0
        )


def test_assessment_invite_enqueue_failure_explains_rotated_link_and_is_audited(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    participant = _create_participant(client, admin_headers)
    original_token_hash = store.assessment_participants[
        participant["id"]
    ]["launch_token_hash"]

    def _fail_enqueue(**_kwargs):
        raise RuntimeError("tenant plane unavailable")

    monkeypatch.setattr(
        invites, "enqueue_email_delivery",
        _fail_enqueue,
    )
    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-participants/{participant['id']}/send-invite",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "The invite link was regenerated and the previously distributed "
        "link was invalidated, but email queueing failed. Retry the send."
    )
    assert (
        store.assessment_participants[participant["id"]][
            "launch_token_hash"
        ]
        != original_token_hash
    )
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )
    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_invite_failed"
        and item.get("resource_id") == participant["id"]
    ]
    assert len(failures) == 1
    assert failures[0]["metadata"] == {
        "provider": "resend",
        "error_class": "enqueue_failed",
    }


def test_assessment_invite_rejects_unsupported_routing_before_rotating_link(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    participant = _create_participant(client, admin_headers)
    original_token_hash = store.assessment_participants[
        participant["id"]
    ]["launch_token_hash"]

    def _reject_routing(_tenant_id, _provider):
        raise InviteDeliveryConfigError(
            "Resend webhook routing is unavailable for isolated-data tenants"
        )

    monkeypatch.setattr(
        invites, "ensure_invite_delivery_routing_supported",
        _reject_routing,
    )
    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-participants/{participant['id']}/send-invite",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    assert store.assessment_participants[participant["id"]][
        "launch_token_hash"
    ] == original_token_hash
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )


def test_assessment_invite_enqueue_failure_still_returns_503_when_audit_fails(
    client,
    admin_headers,
    monkeypatch,
    error_logs,
) -> None:
    participant = _create_participant(client, admin_headers)

    def _fail_enqueue(**_kwargs):
        raise RuntimeError(SENTINEL)

    def _fail_audit(*_args, **_kwargs):
        raise RuntimeError(SENTINEL)

    monkeypatch.setattr(
        invites, "enqueue_email_delivery",
        _fail_enqueue,
    )
    monkeypatch.setattr(audit, "audit", _fail_audit)
    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-participants/{participant['id']}/send-invite",
            headers=admin_headers,
        )
    finally:
        _restore_invite_settings(previous)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "The invite link was regenerated and the previously distributed "
        "link was invalidated, but email queueing failed. Retry the send."
    )
    error_logs("RuntimeError", frames=True)


def test_send_invite_is_staff_gated(client, admin_headers, candidate_headers) -> None:
    participant = _create_participant(client, admin_headers)
    response = client.post(
        f"/v1/assessment-participants/{participant['id']}/send-invite",
        headers=candidate_headers,
    )
    assert response.status_code == 403


def test_all_assessment_debrief_paths_use_workspace_feedback_route() -> None:
    session_id = "86cf9d18-4e8d-4d4f-bb18-95d126c5e256"

    assert _private_debrief_path(session_id) == f"/session/{session_id}/feedback"
