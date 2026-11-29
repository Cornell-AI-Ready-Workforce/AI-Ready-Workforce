"""The identity and analytics files of candidate-data.zip: one set for all organizations in the archive."""

from __future__ import annotations

import json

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


def candidate_ids_from_files(files: dict[str, bytes]) -> set[str]:
    candidate_ids: set[str] = set()
    for line in files.get("tables/sessions.jsonl", b"").decode("utf-8").splitlines():
        row = json.loads(line)
        candidate_id = row.get("candidate_id")
        if isinstance(candidate_id, str) and candidate_id:
            candidate_ids.add(candidate_id)
    manifest_body = files.get("manifest.json")
    if manifest_body:
        manifest = json.loads(manifest_body)
        candidate_ids.update(
            candidate_id
            for candidate_id in manifest.get("candidate_ids", [])
            if isinstance(candidate_id, str) and candidate_id
        )
    return candidate_ids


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
