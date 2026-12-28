"""The identity and analytics files of candidate-data.zip: one set for all organizations in the archive."""

from __future__ import annotations

from app.models.entities import (
    AnalyticsAICallSummaryModel,
    AnalyticsDeliveryEventModel,
    AnalyticsReviewOverrideModel,
    AnalyticsScoreCompletionModel,
    AnalyticsSessionSubmissionModel,
)
from app.models.identity import (
    MembershipModel,
    UserIdentityModel,
    UserModel,
)
from app.repositories.store import store
from app.services.export_serialization import (
    mapping_jsonl as _mapping_jsonl,
)


def candidate_identity_files(candidate_ids: set[str]) -> dict[str, bytes]:
    payloads = store.identity_payloads_for_user_ids(candidate_ids)
    return {
        "identity/users.jsonl": _mapping_jsonl(UserModel, payloads["users"]),
        "identity/user_identities.jsonl": _mapping_jsonl(
            UserIdentityModel,
            payloads["user_identities"],
        ),
        "identity/memberships.jsonl": _mapping_jsonl(
            MembershipModel,
            payloads["memberships"],
            excluded_columns=frozenset({"password_hash", "password_set_at", "last_signed_in_at", "auth_version"}),
        ),
    }


def candidate_analytics_files(cohort_ids: set[str]) -> dict[str, bytes]:
    models = (
        AnalyticsScoreCompletionModel,
        AnalyticsSessionSubmissionModel,
        AnalyticsReviewOverrideModel,
        AnalyticsAICallSummaryModel,
        AnalyticsDeliveryEventModel,
    )
    payloads = store.analytics_payloads_for_cohort_ids(cohort_ids)
    return {
        f"analytics/{model.__tablename__}.jsonl": _mapping_jsonl(
            model,
            payloads[model.__tablename__],
        )
        for model in models
    }
