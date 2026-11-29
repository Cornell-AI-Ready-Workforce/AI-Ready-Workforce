from __future__ import annotations

from uuid import UUID

import pytest

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.email import EmailDeliveryModel
from app.services.assessment_invites import InviteDeliveryPermanentError
from app.services.assessment_runs_tokens import _hash_token
from app.services.email_deliveries import begin_delivery_attempt
from app.repositories.store import store
from helpers import create_frozen_session


ASSESSMENT_TOKEN_PLACEHOLDER = "__AIW_ASSESSMENT_LAUNCH_TOKEN__"


def _create_participant(client, admin_headers) -> dict:
    seeded_session = create_frozen_session()
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Assessment token-at-rest test",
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


def _configure_invites() -> tuple[str | None, str | None, str | None]:
    settings = get_settings()
    previous = (
        settings.resend_api_key,
        settings.email_from,
        settings.app_base_url,
    )
    settings.resend_api_key = "re_test_key"
    settings.email_from = (
        "AI-Ready Workforce <invites@example.test>"
    )
    settings.app_base_url = "https://workforce.example.test"
    return previous


def _restore_invites(
    previous: tuple[str | None, str | None, str | None],
) -> None:
    settings = get_settings()
    (
        settings.resend_api_key,
        settings.email_from,
        settings.app_base_url,
    ) = previous


def _queue_invite(client, admin_headers, participant_id: str) -> dict:
    previous = _configure_invites()
    try:
        response = client.post(
            f"/v1/assessment-participants/{participant_id}/send-invite",
            headers=admin_headers,
        )
    finally:
        _restore_invites(previous)
    assert response.status_code == 202
    return response.json()


def _delivery_row(delivery_id: str) -> EmailDeliveryModel:
    with SessionLocal() as db:
        row = db.get(EmailDeliveryModel, delivery_id)
        assert row is not None
        db.expunge(row)
        return row


def _materialized_token(delivery: dict, *, tenant_id: str) -> str:
    payload = begin_delivery_attempt(
        tenant_id=tenant_id,
        delivery_id=UUID(delivery["id"]),
        job_id=UUID(delivery["job_id"]),
        attempt_no=1,
    )
    assert payload.text_body.count("/assessment/start?token=") == 1
    return (
        payload.text_body.split("/assessment/start?token=", 1)[1]
        .splitlines()[0]
        .strip()
    )


def test_assessment_invite_persists_only_placeholder_and_emailed_token_launches(
    client,
    admin_headers,
) -> None:
    participant = _create_participant(client, admin_headers)
    pre_send_token = participant["start_url"].split("token=", 1)[1]

    delivery = _queue_invite(client, admin_headers, participant["id"])
    row = _delivery_row(delivery["id"])

    assert row.html_body is not None
    assert row.text_body is not None
    assert row.html_body.count(ASSESSMENT_TOKEN_PLACEHOLDER) == 1
    assert row.text_body.count(ASSESSMENT_TOKEN_PLACEHOLDER) == 1
    assert pre_send_token not in row.html_body
    assert pre_send_token not in row.text_body

    emailed_token = _materialized_token(
        delivery,
        tenant_id=participant["organization_id"],
    )
    assert emailed_token
    assert emailed_token != pre_send_token
    assert (
        store.assessment_participants[participant["id"]][
            "launch_token_hash"
        ]
        == _hash_token(emailed_token)
    )

    stale = client.post(
        "/v1/assessment-launch",
        json={"token": pre_send_token},
    )
    launched = client.post(
        "/v1/assessment-launch",
        json={"token": emailed_token},
    )

    assert stale.status_code == 404
    assert launched.status_code == 201
    assert launched.json()["participant_id"] == participant["id"]


def test_latest_assessment_invite_send_invalidates_distributed_link(
    client,
    admin_headers,
) -> None:
    participant = _create_participant(client, admin_headers)
    first_delivery = _queue_invite(
        client,
        admin_headers,
        participant["id"],
    )
    first_token = _materialized_token(
        first_delivery,
        tenant_id=participant["organization_id"],
    )

    second_delivery = _queue_invite(
        client,
        admin_headers,
        participant["id"],
    )
    second_token = _materialized_token(
        second_delivery,
        tenant_id=participant["organization_id"],
    )

    assert second_token != first_token
    stale = client.post(
        "/v1/assessment-launch",
        json={"token": first_token},
    )
    assert stale.status_code == 404

    current = client.post(
        "/v1/assessment-launch",
        json={"token": second_token},
    )
    assert current.status_code == 201


@pytest.mark.parametrize("placeholder_count", [0, 2])
def test_assessment_invite_delivery_fails_closed_on_malformed_placeholder(
    client,
    admin_headers,
    placeholder_count: int,
) -> None:
    participant = _create_participant(client, admin_headers)
    delivery = _queue_invite(client, admin_headers, participant["id"])

    with SessionLocal() as db:
        row = db.get(EmailDeliveryModel, delivery["id"])
        assert row is not None
        assert row.text_body is not None
        without_placeholder = row.text_body.replace(
            ASSESSMENT_TOKEN_PLACEHOLDER,
            "",
        )
        row.text_body = (
            without_placeholder
            + ASSESSMENT_TOKEN_PLACEHOLDER * placeholder_count
        )
        db.commit()

    with pytest.raises(
        InviteDeliveryPermanentError,
        match="token placeholder is invalid",
    ) as exc_info:
        begin_delivery_attempt(
            tenant_id=participant["organization_id"],
            delivery_id=UUID(delivery["id"]),
            job_id=UUID(delivery["job_id"]),
            attempt_no=1,
        )
    assert exc_info.value.error_class == "delivery_payload_invalid"


def test_assessment_invite_delivery_fails_closed_after_token_secret_rotation(
    client,
    admin_headers,
) -> None:
    settings = get_settings()
    previous_secret = settings.assessment_token_secret
    settings.assessment_token_secret = "1" * 64
    try:
        participant = _create_participant(client, admin_headers)
        delivery = _queue_invite(
            client,
            admin_headers,
            participant["id"],
        )
        settings.assessment_token_secret = "2" * 64

        with pytest.raises(
            InviteDeliveryPermanentError,
            match="token cannot be reconstructed",
        ) as exc_info:
            begin_delivery_attempt(
                tenant_id=participant["organization_id"],
                delivery_id=UUID(delivery["id"]),
                job_id=UUID(delivery["job_id"]),
                attempt_no=1,
            )
        assert exc_info.value.error_class == "reserved_token_invalid"
    finally:
        settings.assessment_token_secret = previous_secret


def test_assessment_invite_delivery_retry_materializes_identical_payload(
    client,
    admin_headers,
) -> None:
    participant = _create_participant(client, admin_headers)
    delivery = _queue_invite(client, admin_headers, participant["id"])

    first = begin_delivery_attempt(
        tenant_id=participant["organization_id"],
        delivery_id=UUID(delivery["id"]),
        job_id=UUID(delivery["job_id"]),
        attempt_no=1,
    )
    second = begin_delivery_attempt(
        tenant_id=participant["organization_id"],
        delivery_id=UUID(delivery["id"]),
        job_id=UUID(delivery["job_id"]),
        attempt_no=2,
    )

    assert second.html_body == first.html_body
    assert second.text_body == first.text_body
    assert second.idempotency_key == first.idempotency_key
