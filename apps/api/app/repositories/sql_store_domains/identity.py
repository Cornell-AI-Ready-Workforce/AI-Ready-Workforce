from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.models.identity import (
    MembershipModel,
    UserIdentityModel,
    UserModel,
)


class SQLIdentityMixin:
    def identity_payloads_for_user_ids(
        self,
        user_ids: set[str],
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch-read shared identity rows for an explicit set of user ids."""

        if not user_ids:
            return {"users": [], "user_identities": [], "memberships": []}
        with self._session_factory() as db:
            users = list(
                db.execute(
                    select(UserModel.__table__)
                    .where(UserModel.id.in_(user_ids))
                    .order_by(UserModel.id)
                )
                .mappings()
            )
            identities = list(
                db.execute(
                    select(UserIdentityModel.__table__)
                    .where(UserIdentityModel.user_id.in_(user_ids))
                    .order_by(UserIdentityModel.id)
                )
                .mappings()
            )
            memberships = list(
                db.execute(
                    select(MembershipModel.__table__)
                    .where(MembershipModel.user_id.in_(user_ids))
                    .order_by(MembershipModel.id)
                )
                .mappings()
            )
            return {
                "users": [dict(row) for row in users],
                "user_identities": [dict(row) for row in identities],
                "memberships": [dict(row) for row in memberships],
            }
