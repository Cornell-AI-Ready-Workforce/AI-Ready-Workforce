"""Register the job adapters and ordered scope-owned error rules.

The catalog is the only core composition module that imports job scopes.
Shared runner helpers and the evaluator provider patch seam resolve at call time.
"""

from collections.abc import Callable

from app.services import (
    candidate_memory_jobs,
    research_export_adapter,
    session_timebox_sweep_job,
    evaluation_jobs,
    score_job_lifecycle,
    evaluation_job_errors,
    score_job,
    private_feedback,
    assessment_autorevoke_job,
    generate_job,
    quality_evaluate_job,
    send_email_job,
)
from app.services.candidate_debrief_summary import CANDIDATE_DEBRIEF_SUMMARY_JOB_TYPE, fail_retired_summary_job
from app.services.job_defaults import JOB_MAX_ATTEMPTS
from app.services.job_types import JobType
from app.schemas.tenancy import TENANT_AI_POLICY_INVALID, TenantAIPolicyInvalidError


def build_job_catalog() -> dict[str, JobType]:
    records = (
        JobType("feedback_chat_reply", evaluation_jobs._handle_feedback_chat_reply,
                ("load_reply", "generate_reply", "persist_reply"),
                max_attempts=JOB_MAX_ATTEMPTS["feedback_chat_reply"], suppress_log_detail=True),
        JobType("generate", generate_job._handle_generate_case,
                ("load_case", "generate_content", "persist_outputs"), (35, 20),
                candidate_result_filter=generate_job._candidate_safe_generation_result,
                failed_step=generate_job._generation_failed_step),
        JobType("score", score_job._handle_score_session,
                ("load_session", "evaluate_session", "persist_report"), (45, 25),
                candidate_stages=("evaluating", "summarizing", "reviewing"), suppress_log_detail=True,
                operator_result_filter=score_job_lifecycle._score_job_served_result,
                operational_result=score_job_lifecycle._score_job_operational_metadata,
                before_requeue=score_job_lifecycle._check_score_input_before_requeue,
                before_retry_exhausted=score_job_lifecycle._terminalize_score_runs_before_retry_exhausted,
                lock_scope_before_ownership=score_job_lifecycle._lock_score_session_for_job,
                after_terminal_fields=score_job_lifecycle._clear_score_input_after_terminal_fields),
        JobType(private_feedback.JOB_TYPE, private_feedback.write,
                ("load_score", "write_private_feedback", "retain_feedback"),
                max_attempts=JOB_MAX_ATTEMPTS[private_feedback.JOB_TYPE], suppress_log_detail=True,
                before_requeue=private_feedback.refuse_requeue,
                before_success_write=private_feedback.discard, after_terminal_fields=private_feedback.discard),
        JobType("annotate_segments", evaluation_jobs._handle_annotate_segments,
                max_attempts=JOB_MAX_ATTEMPTS["annotate_segments"], log_failure_detail=True,
                permanent_error=evaluation_job_errors._segments_permanent_error),
        # The red-team and fairness runs were removed. A registered type is claimed and fails; the steps serve stored rows.
        JobType("redteam", evaluation_jobs._fail_retired_job,
                ("load_target", "run_redteam_checks", "persist_redteam_run"), (40, 25)),
        JobType("export", evaluation_jobs._handle_export_session,
                ("load_report", "transform_export_bundle", "persist_export"), (55, 30)),
        JobType("research_export", research_export_adapter._handle_research_export,
                operator_result_filter=research_export_adapter._operator_safe_research_export_result,
                before_success_write=research_export_adapter._audit_research_export_before_success_write,
                cleanup_uncommitted_result=research_export_adapter._cleanup_research_export_job_result),
        JobType("evidence_packet", evaluation_jobs._handle_evidence_packet,
                ("load_session", "validate_evidence_continuity", "persist_evidence_packet"), (60, 35)),
        JobType("quality_evaluate", quality_evaluate_job._handle_quality_evaluate,
                ("load_task_family", "compute_quality_signal", "persist_quality_signal"), (40, 25)),
        JobType("interpretation_generate", evaluation_jobs._handle_interpretation_generate,
                ("load_report", "build_interpretation_view", "persist_interpretation_view"), (50, 30)),
        # L539: a summary job that the legacy scorer left pending fails with the retired protocol.
        JobType(CANDIDATE_DEBRIEF_SUMMARY_JOB_TYPE, fail_retired_summary_job),
        JobType("fairness_smoke_run", evaluation_jobs._fail_retired_job,
                ("load_scope", "run_fairness_checks", "persist_fairness_run"), (45, 25)),
        JobType("memory_reindex", candidate_memory_jobs._handle_memory_reindex,
                ("load_memory_scope", "reindex_memory", "persist_memory_index"), (35, 20)),
        JobType("session_digest_refresh", candidate_memory_jobs._handle_session_digest_refresh,
                ("load_session", "refresh_session_digest", "persist_session_digest"), (35, 20)),
        JobType("send_email", send_email_job._handle_send_email,
                ("load_delivery", "send_provider", "persist_delivery"),
                error_detail_filter=send_email_job.operator_safe_email_error_detail,
                operator_result_filter=send_email_job._operator_safe_email_job_result,
                record_failure_diagnostics=send_email_job._record_email_failure_diagnostics,
                grant_retry_before_failure_write=send_email_job._grant_email_state_retry_before_failure_write,
                before_failure_write=send_email_job._mark_email_delivery_before_failure_write),
        JobType("assessment_autorevoke", assessment_autorevoke_job._handle_assessment_autorevoke),
        JobType("session_timebox_sweep", session_timebox_sweep_job._handle_session_timebox_sweep),
    )
    return {record.name: record for record in records}


def _classify_tenant_ai_policy_error(exc: Exception) -> str | None:
    # A bad stored ai_policy keeps its own code on the job row instead of internal_error.
    return TENANT_AI_POLICY_INVALID if isinstance(exc, TenantAIPolicyInvalidError) else None


def build_scope_error_classifiers() -> tuple[Callable[[Exception], str | None], ...]:
    # This order is independent of dispatch order and applies to every job type.
    return (send_email_job._classify_email_error, evaluation_job_errors._classify_scoring_error,
            _classify_tenant_ai_policy_error)


def build_scope_error_detail_rules() -> tuple[Callable[[Exception], list[str]], ...]:
    return (evaluation_job_errors._scoring_error_detail,)
