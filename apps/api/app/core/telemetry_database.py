"""SQLAlchemy transaction lifetime and driver commit timing, without SQL or identifiers."""

from time import perf_counter

from opentelemetry import trace
from opentelemetry.trace import StatusCode
from sqlalchemy import event
from sqlalchemy.pool import PoolProxiedConnection

from app.core import telemetry

_STATE = "aiw_transaction_timing"


class TransactionTiming:
    def __init__(self, runtime):
        self.runtime = runtime
        self.started = perf_counter()
        self.outcome = "ok"
        self.attributes = {"operation": "db.transaction"}
        job_type = telemetry._job_type.get()
        if job_type is not None:
            self.attributes["job.type"] = job_type if job_type in telemetry._JOB_TYPES else "other"
        parent = trace.get_current_span()
        # The span is never made current: queries keep their request/job parent,
        # and cleanup can safely occur in a different copied thread context.
        self.span = runtime.tracer.start_span("db.transaction", attributes=self.attributes) if (
            parent.get_span_context().is_valid and parent.is_recording()
        ) else None

    def finish(self):
        self.runtime.duration.record(perf_counter() - self.started, {**self.attributes, "outcome": self.outcome})
        if self.span is not None:
            self.span.set_attribute("outcome", self.outcome)
            if self.outcome == "error":
                self.span.set_status(StatusCode.ERROR)
            self.span.end()


def _finish(info, *, failed=False):
    timing = info.pop(_STATE, None)
    if timing is not None:
        if failed:
            timing.outcome = "error"
        timing.finish()


def _discarded(_dbapi_connection, connection_record, *_args):
    # Invalidation and checkin also cover failed commits whose inactive
    # SQLAlchemy transaction no longer invokes a driver rollback on close.
    _finish(connection_record.info, failed=True)


def _connection_info(connection):
    # SQLAlchemy's first-connect probe uses an ad-hoc PoolProxiedConnection
    # whose public info property raises NotImplementedError. It has no timing.
    if not isinstance(connection, PoolProxiedConnection):
        return {}
    try:
        return connection.info
    except NotImplementedError:
        return {}


def instrument_transactions(engine):
    """Wrap documented Dialect methods; commit events run before the driver call."""
    begin = engine.dialect.do_begin
    commit = engine.dialect.do_commit
    rollback = engine.dialect.do_rollback

    def measured_begin(connection):
        runtime = telemetry._runtime
        if runtime is None or not runtime.enabled:
            return begin(connection)
        info = _connection_info(connection)
        # A failed commit can be followed by a new transaction before checkin.
        _finish(info, failed=True)
        info[_STATE] = TransactionTiming(runtime)
        try:
            return begin(connection)
        except BaseException:
            _finish(info, failed=True)
            raise

    def measured_commit(connection):
        info = _connection_info(connection)
        timing = info.get(_STATE)
        if timing is None:
            return commit(connection)
        try:
            with telemetry.database_operation("db.commit"):
                result = commit(connection)
        except BaseException:
            timing.outcome = "error"
            raise
        else:
            _finish(info)
            return result

    def measured_rollback(connection):
        info = _connection_info(connection)
        failed = False
        try:
            return rollback(connection)
        except BaseException:
            failed = True
            raise
        finally:
            _finish(info, failed=failed)

    engine.dialect.do_begin = measured_begin
    engine.dialect.do_commit = measured_commit
    engine.dialect.do_rollback = measured_rollback
    event.listen(engine, "invalidate", _discarded)
    event.listen(engine, "checkin", _discarded)
