"""The job adapter interface, including failure ordering and transaction ownership.

Each adapter runs ``run(job) -> dict``. Catalog construction must not capture
provider factories. Scoring handlers resolve get_evaluator_provider through
jobs.py at call time; scoring summaries create their own providers.

Execution sequence:
* Claim and commit, detach inputs, release the read transaction, start heartbeat.
* Beyond the crash-recovery limit, run before_retry_exhausted before raising.
  Score orphan terminalization owns its transaction. Otherwise run the handler.
* Reset runtime/ownership context, then stop heartbeat before finalization.
* Success reloads rows and checks ownership under the JOB lock. A superseded
  result calls cleanup_uncommitted_result after rollback. Otherwise
  before_success_write receives the job transaction before completed fields.
  Research export tenant audits use it; operator audits commit separately.
* A database_timeout during the success write rolls back and retries the write
  after 1, 2 and 4 s. Each retry reloads rows, rechecks ownership and reruns
  before_success_write, so it must be transactional or idempotent. A completed
  row found on retry is a lost acknowledgement and counts as success.
* Failure rolls back. If a result exists, cleanup_uncommitted_result runs before
  classification; True means completion committed despite a lost
  acknowledgement, so failure writes are skipped. A result whose write still
  fails with a transient database error then propagates without failure
  writes; lease expiry recovers the job. Otherwise the runner reloads
  job/attempt, classifies and computes safe detail.
  Classification checks sensitive research export, runtime-cap, retry-exhausted,
  and database errors first;
  ordered scope rules follow, then TimeoutError/PermissionError/ValueError and
  message rules. Scope rules apply across job types, as the original classifier
  did.
  Safe detail adds scope diagnostics after error_class, before provider fields.
* record_failure_diagnostics runs before lock_scope_before_ownership. Score
  takes SESSION before the ownership CAS takes JOB, in the same transaction.
* Superseded attempts roll back and retain diagnostics in the existing logs.
  They write neither terminal job/attempt fields nor scope terminal state.
* Compute permanence (including detail and authored generation mode), then
  grant_retry_before_failure_write. The email grant persists in the job write.
  Retry backoff uses max_attempts captured before the grant, so a granted
  attempt does not lengthen the backoff (email keeps delays [2, 4, 8]).
* Compute terminal failure, then before_failure_write. Email marks delivery
  failure here in its OWN committed transaction, before any terminal job fields.
* Write terminal status/completion/retry/result fields, then after_terminal_fields.
  Score clears pending input here, inside the job transaction. A retry instead
  writes retry status/time and clears the result. Error, update, lease and attempt
  fields follow; commit once, then emit the existing failure log.

Requeue calls before_requeue before reading the attempt floor or updating the
job. Score locks SESSION and refuses missing input there. All job types retain
both score-run and job-attempt floor queries in the requeue transaction.

Optional callbacks represent existing scope behavior at named positions. They
must not combine steps with different transaction ownership. Metadata defaults
preserve historical reads for unknown types; execution still refuses unknowns.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.models.jobs import JobRunModel


@dataclass(frozen=True)
class JobFailureDiagnostics:
    """Correlation values shared by failure callbacks and job event logging."""

    request_id: str | None = None
    delivery_id: str | None = None


@dataclass(frozen=True)
class JobType:
    name: str
    run: Callable[[JobRunModel], dict[str, Any]]
    steps: tuple[str, str, str] = ("queued", "execute", "finalize")
    progress: tuple[int, int] = (50, 25)
    candidate_stages: tuple[str, ...] = ()
    max_attempts: int | None = None
    suppress_log_detail: bool = False
    log_failure_detail: bool = False
    error_detail_filter: Callable[..., str | None] | None = None
    operator_result_filter: Callable[..., dict[str, Any]] | None = None
    # Also clears status error_detail and last_error_detail when sensitive output is excluded.
    candidate_result_filter: Callable[[JobRunModel, dict[str, Any]], dict[str, Any]] | None = None
    operational_result: Callable[[JobRunModel, dict[str, Any]], dict[str, Any]] | None = None
    permanent_error: Callable[[str, str, dict[str, Any] | None], bool | None] | None = None
    failed_step: Callable[[str, str], str | None] | None = None
    before_requeue: Callable[[Any, JobRunModel], None] | None = None
    before_retry_exhausted: Callable[[JobRunModel], None] | None = None
    before_success_write: Callable[[Any, JobRunModel, dict[str, Any]], None] | None = None
    # Receives tenant ID, job ID, and result; True means the archive already committed.
    cleanup_uncommitted_result: Callable[[str, str, dict[str, Any]], bool] | None = None
    # The runner passes this value unchanged to before_failure_write and event logging.
    # Without a producer, both receive JobFailureDiagnostics() with no correlation values.
    record_failure_diagnostics: Callable[[JobRunModel, Exception], JobFailureDiagnostics] | None = None
    lock_scope_before_ownership: Callable[[Any, JobRunModel], str | None] | None = None
    grant_retry_before_failure_write: Callable[[JobRunModel, Exception], None] | None = None
    before_failure_write: Callable[[JobRunModel, Exception, str, str, bool, JobFailureDiagnostics], None] | None = None
    after_terminal_fields: Callable[[Any, JobRunModel, datetime], None] | None = None
