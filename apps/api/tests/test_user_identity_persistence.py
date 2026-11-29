from __future__ import annotations

from sqlalchemy import inspect

from app.models.events import AuditLogModel
from app.models.identity import UserIdentityModel
from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind


def test_user_identity_model_is_identity_scoped_and_points_to_users() -> None:
    table = inspect(UserIdentityModel).local_table

    assert table.name == "user_identities"
    assert set(table.columns.keys()) == {
        "id",
        "user_id",
        "provider_identity",
        "created_at",
    }
    assert table.c.id.primary_key is True
    assert table.c.provider_identity.unique is True
    assert table.c.user_id.nullable is False
    assert table.c.provider_identity.nullable is False
    assert table.c.created_at.nullable is False
    assert {foreign_key.target_fullname for foreign_key in table.c.user_id.foreign_keys} == {
        "users.id"
    }
    assert MODEL_TENANCY["UserIdentityModel"] is TenancyKind.IDENTITY


def test_account_link_audit_resource_id_fits_invite_user_id() -> None:
    assert AuditLogModel.__table__.c.resource_id.type.length >= 71
