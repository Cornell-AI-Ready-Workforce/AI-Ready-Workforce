from __future__ import annotations

from sqlalchemy import CheckConstraint, UniqueConstraint

from app.models.email import EmailDeliveryEventModel, EmailDeliveryModel
from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind


DELIVERY_STATUSES = {
    "queued",
    "sent",
    "delivered",
    "delivery_delayed",
    "bounced",
    "failed",
    "suppressed",
    "opened",
    "complained",
}


def _unique_column_sets(model: type) -> set[tuple[str, ...]]:
    return {
        tuple(column.name for column in constraint.columns)
        for constraint in model.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    }


def _foreign_key_shapes(model: type) -> set[tuple[tuple[str, ...], str, tuple[str, ...]]]:
    return {
        (
            tuple(column.name for column in constraint.columns),
            constraint.referred_table.name,
            tuple(element.column.name for element in constraint.elements),
        )
        for constraint in model.__table__.foreign_key_constraints
    }


def test_email_delivery_models_are_tenant_owned_with_required_columns() -> None:
    assert EmailDeliveryModel.__tablename__ == "email_deliveries"
    assert EmailDeliveryEventModel.__tablename__ == "email_delivery_events"
    assert MODEL_TENANCY["EmailDeliveryModel"] is TenancyKind.TENANT_OWNED
    assert MODEL_TENANCY["EmailDeliveryEventModel"] is TenancyKind.TENANT_OWNED

    delivery_columns = EmailDeliveryModel.__table__.columns
    assert set(delivery_columns.keys()) == {
        "id",
        "tenant_id",
        "kind",
        "assessment_participant_id",
        "org_invite_id",
        "recipient_email",
        "subject",
        "html_body",
        "text_body",
        "status",
        "provider_message_id",
        "idempotency_key",
        "job_id",
        "reserved_token_hash",
        "reserved_token_expires_at",
        "attempts",
        "last_error_class",
        "last_error_detail",
        "queued_at",
        "sent_at",
        "delivered_at",
        "created_at",
        "updated_at",
    }
    assert delivery_columns["tenant_id"].nullable is False
    assert delivery_columns["recipient_email"].nullable is False
    assert delivery_columns["idempotency_key"].nullable is False
    assert delivery_columns["reserved_token_hash"].nullable is False
    assert delivery_columns["attempts"].nullable is False
    assert delivery_columns["queued_at"].nullable is False
    assert delivery_columns["subject"].nullable is True
    assert delivery_columns["html_body"].nullable is True
    assert delivery_columns["text_body"].nullable is True

    event_columns = EmailDeliveryEventModel.__table__.columns
    assert set(event_columns.keys()) == {
        "id",
        "tenant_id",
        "delivery_id",
        "event_type",
        "occurred_at",
        "svix_id",
        "payload",
        "created_at",
    }
    assert all(column.nullable is False for column in event_columns)


def test_delivery_status_and_kind_checks_are_closed_sets() -> None:
    checks = {
        constraint.name: str(constraint.sqltext)
        for constraint in EmailDeliveryModel.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    status_check = checks["ck_email_deliveries_status"]
    assert {
        status
        for status in DELIVERY_STATUSES
        if f"'{status}'" in status_check
    } == DELIVERY_STATUSES
    assert "'assessment_invite'" in checks["ck_email_deliveries_kind"]
    assert "'org_invite'" in checks["ck_email_deliveries_kind"]
    assert "assessment_participant_id" in checks["ck_email_deliveries_target"]
    assert "org_invite_id" in checks["ck_email_deliveries_target"]


def test_delivery_uniques_and_tenant_composite_foreign_keys_are_declared() -> None:
    assert {
        ("tenant_id", "id"),
        ("provider_message_id",),
        ("idempotency_key",),
        ("job_id",),
    }.issubset(_unique_column_sets(EmailDeliveryModel))
    assert {("svix_id",)}.issubset(_unique_column_sets(EmailDeliveryEventModel))

    delivery_fks = _foreign_key_shapes(EmailDeliveryModel)
    assert (
        ("tenant_id", "assessment_participant_id"),
        "assessment_participants",
        ("tenant_id", "id"),
    ) in delivery_fks
    assert (
        ("tenant_id", "job_id"),
        "job_runs",
        ("tenant_id", "id"),
    ) in delivery_fks
    assert (
        ("org_invite_id",),
        "org_invites",
        ("id",),
    ) not in delivery_fks
    assert "ix_email_deliveries_tenant_org_invite" in {
        index.name for index in EmailDeliveryModel.__table__.indexes
    }
    assert (
        ("tenant_id", "delivery_id"),
        "email_deliveries",
        ("tenant_id", "id"),
    ) in _foreign_key_shapes(EmailDeliveryEventModel)

