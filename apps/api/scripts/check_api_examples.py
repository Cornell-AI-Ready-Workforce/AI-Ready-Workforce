from __future__ import annotations

from datetime import datetime
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "apps/api") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "apps/api"))

from app.schemas.document_look import DocumentLook
from app.schemas.workspace import (
    CandidateWorkspaceDeckTransactionCreate,
    CandidateWorkspaceDeckRefusalResponse,
    CandidateWorkspaceStaleRevisionResponse,
    Deliverable,
)
from app.schemas.workspace_output import (
    CandidateWorkspaceOutputRefusalResponse,
    CandidateWorkspaceOutputTransactionCreate,
)

EXAMPLES_PATH = REPO_ROOT / "apps" / "api" / "fixtures" / "api_examples.json"

REQUIRED_EXAMPLES = [
    "auth_token",
    "candidate_session_token",
    "candidate_debrief_response",
    "email_delivery_readiness",
    "email_delivery_readiness_ses",
    "generate_case_submit",
    "export_submit",
    "quality_evaluate_submit",
    "interpretation_submit",
    "report_summary_response",
    "session_events_list_response",
    "report_timeline_retrieval_warning",
    "job_result_export_completed",
    "job_status_pending",
    "job_status_running",
    "job_status_retrying",
    "job_status_completed",
]

REQUIRED_ERROR_EXAMPLES = [
    "error_missing_idempotency_key",
    "error_invalid_bootstrap_token",
    "error_forbidden",
    "error_not_found",
    "error_assistant_disabled_for_mode",
    "error_email_delivery_unavailable",
    "error_email_message_render_failed",
]


def _expect(mapping: dict, key: str) -> dict:
    item = mapping.get(key)
    if not isinstance(item, dict):
        raise RuntimeError(f"api-examples: missing object example `{key}`")
    return item


def main() -> int:
    if not EXAMPLES_PATH.exists():
        raise RuntimeError(f"api-examples: missing fixture file at {EXAMPLES_PATH}")

    payload = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("api-examples: fixture root must be a JSON object")
    DocumentLook.model_validate(_expect(payload, "document_look"))

    for key in REQUIRED_EXAMPLES:
        _expect(payload, key)

    deck = _expect(payload, "candidate_workspace_deck_transaction")
    CandidateWorkspaceDeckTransactionCreate.model_validate(_expect(_expect(deck, "request"), "body"))
    CandidateWorkspaceDeckRefusalResponse.model_validate(_expect(payload, "error_deck_html_invalid"))
    output = _expect(payload, "candidate_workspace_output_transaction")
    CandidateWorkspaceOutputTransactionCreate.model_validate(_expect(_expect(output, "request"), "body"))
    CandidateWorkspaceOutputRefusalResponse.model_validate(_expect(payload, "error_output_html_invalid"))
    CandidateWorkspaceStaleRevisionResponse.model_validate(_expect(payload, "error_stale_base_revision"))
    for key in ("employer_report_deck_deliverable", "employer_report_purged_deck_deliverable"):
        Deliverable.model_validate(_expect(payload, key))

    for key in REQUIRED_ERROR_EXAMPLES:
        error_example = _expect(payload, key)
        for required in ("detail", "error_code", "error_detail", "request_id"):
            if required not in error_example:
                raise RuntimeError(f"api-examples: `{key}` missing `{required}`")

    readiness_example = _expect(payload, "email_delivery_readiness")
    readiness_response = _expect(readiness_example, "response")
    for required in ("status", "checks", "request_id", "checked_at"):
        if required not in readiness_response:
            raise RuntimeError(
                "api-examples: email readiness response "
                f"missing `{required}`"
            )
    if readiness_response["status"] not in {
        "unconfigured",
        "degraded",
        "healthy",
    }:
        raise RuntimeError(
            "api-examples: email readiness response has invalid `status`"
        )
    readiness_checks = _expect(readiness_response, "checks")
    if readiness_checks.get("webhook") != "not_applicable":
        raise RuntimeError("api-examples: email webhooks are not supported")
    for required in ("transport", "worker"):
        if readiness_checks.get(required) not in {"ready", "unavailable"}:
            raise RuntimeError(
                "api-examples: email readiness checks "
                f"missing or invalid `{required}`"
            )
    for required in ("request_id", "checked_at"):
        value = readiness_response[required]
        if not isinstance(value, str) or not value:
            raise RuntimeError(
                "api-examples: email readiness response "
                f"has invalid `{required}`"
            )
    try:
        checked_at = datetime.fromisoformat(
            readiness_response["checked_at"]
        )
    except ValueError as exc:
        raise RuntimeError(
            "api-examples: email readiness response has invalid "
            "`checked_at`"
        ) from exc
    if checked_at.tzinfo is None:
        raise RuntimeError(
            "api-examples: email readiness response `checked_at` "
            "must include a timezone"
        )

    ses_readiness_example = _expect(
        payload,
        "email_delivery_readiness_ses",
    )
    ses_readiness_response = _expect(ses_readiness_example, "response")
    ses_readiness_checks = _expect(ses_readiness_response, "checks")
    if ses_readiness_checks.get("webhook") != "not_applicable":
        raise RuntimeError(
            "api-examples: SES email readiness webhook check must be "
            "`not_applicable`"
        )
    ses_check_reasons = _expect(ses_readiness_response, "check_reasons")
    if not isinstance(ses_check_reasons.get("webhook"), str) or not (
        ses_check_reasons["webhook"].strip()
    ):
        raise RuntimeError(
            "api-examples: SES email readiness `check_reasons.webhook` "
            "must be non-empty"
        )

    export_completed = _expect(payload, "job_result_export_completed")
    response = _expect(export_completed, "response")
    result = _expect(response, "result")
    for required in ("run_id", "schema_version", "csv_headers", "csv", "json", "tableau_schema"):
        if required not in result:
            raise RuntimeError(f"api-examples: export result missing `{required}`")
    if result.get("schema_version") != "2.0.0":
        raise RuntimeError("api-examples: export schema_version must be `2.0.0`")
    if not isinstance(result.get("csv_headers"), list) or not result["csv_headers"]:
        raise RuntimeError("api-examples: export `csv_headers` must be a non-empty list")

    for key in (
        "job_result_score_completed",
        "job_result_export_completed",
        "job_result_failed_permanent",
    ):
        job_result_response = _expect(_expect(payload, key), "response")
        if "request_id" not in job_result_response:
            raise RuntimeError(
                f"api-examples: `{key}` missing `request_id`"
            )
        if (
            not isinstance(job_result_response["request_id"], str)
            or not job_result_response["request_id"]
        ):
            raise RuntimeError(
                f"api-examples: `{key}` has invalid `request_id`"
            )

    debrief_example = _expect(payload, "candidate_debrief_response")
    debrief_response = _expect(debrief_example, "response")
    adaptive_pair = _expect(debrief_response, "adaptive_feedback_pair")
    for field in ("pre_feedback", "post_feedback"):
        value = adaptive_pair.get(field)
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not 0 <= float(value) <= 1
        ):
            raise RuntimeError(
                "api-examples: candidate debrief adaptive feedback pair "
                f"has invalid `{field}`"
            )

    summary_example = _expect(payload, "report_summary_response")
    summary_response = _expect(summary_example, "response")
    for required in (
        "session_id",
        "session_status",
        "report_available",
        "needs_human_review",
        "trigger_codes",
        "trigger_count",
        "last_scored_at",
        "scoring_version_lock",
    ):
        if required not in summary_response:
            raise RuntimeError(f"api-examples: report summary missing `{required}`")

    events_list = _expect(payload, "session_events_list_response")
    events_response = _expect(events_list, "response")
    for required in ("items", "next_cursor", "limit", "total"):
        if required not in events_response:
            raise RuntimeError(f"api-examples: session events list missing `{required}`")
    if not isinstance(events_response["items"], list):
        raise RuntimeError("api-examples: session events list `items` must be a list")

    timeline_failure = _expect(payload, "report_timeline_retrieval_warning")
    timeline_response = _expect(timeline_failure, "response")
    if timeline_response.get("timeline_source") != "unavailable":
        raise RuntimeError("api-examples: timeline retrieval warning must set `timeline_source=unavailable`")
    if "request_id=" not in str(timeline_response.get("timeline_warning", "")):
        raise RuntimeError("api-examples: timeline retrieval warning must include request_id")

    quality_signal = _expect(payload, "task_quality_signal")
    quality_response = _expect(quality_signal, "response")
    for required in ("diversity_fail_reason", "leakage_rule_hits", "grounding_coverage_score"):
        if required not in quality_response:
            raise RuntimeError(f"api-examples: task quality signal missing `{required}`")

    assistant_blocked = _expect(payload, "assistant_message_blocked")
    assistant_response = _expect(assistant_blocked, "response")
    if "policy_decision_code" not in assistant_response:
        raise RuntimeError("api-examples: assistant_message_blocked missing `policy_decision_code`")

    score_completed = _expect(payload, "job_result_score_completed")
    score_response = _expect(score_completed, "response")
    score_result = _expect(score_response, "result")
    for required in ("trigger_impacts", "scored_at"):
        if required not in score_result:
            raise RuntimeError(f"api-examples: score result missing `{required}`")

    for key in ("job_status_pending", "job_status_running", "job_status_retrying", "job_status_completed"):
        status_example = _expect(payload, key)
        status_response = _expect(status_example, "response")
        for required in (
            "job_id",
            "status",
            "job_type",
            "progress",
            "current_step",
            "attempt_count",
            "max_attempts",
            "request_id",
        ):
            if required not in status_response:
                raise RuntimeError(f"api-examples: `{key}` missing `{required}`")
        if (
            not isinstance(status_response["request_id"], str)
            or not status_response["request_id"]
        ):
            raise RuntimeError(
                f"api-examples: `{key}` has invalid `request_id`"
            )

    failed_example = _expect(payload, "job_result_failed_permanent")
    failed_response = _expect(failed_example, "response")
    failed_result = _expect(failed_response, "result")
    for required in ("error_code", "error_detail", "failed_step"):
        if required not in failed_result:
            raise RuntimeError(f"api-examples: failed result missing `{required}`")

    print("api-examples: OK")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"api-examples: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
