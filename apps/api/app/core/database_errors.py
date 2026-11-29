from psycopg import OperationalError as PsycopgOperationalError
from sqlalchemy.exc import DBAPIError, DisconnectionError, TimeoutError as PoolTimeoutError


def database_failure(exc: BaseException | None) -> tuple[str, str, str] | None:
    if isinstance(exc, PoolTimeoutError):
        return "database_pool_timeout", "database_pool_timeout", "TimeoutError"
    original = exc.orig if isinstance(exc, DBAPIError) else exc
    if isinstance(exc, (DBAPIError, PsycopgOperationalError)) and getattr(original, "sqlstate", None) == "57014":
        return "database_statement_timeout", "database_query_canceled", "QueryCanceled"
    if isinstance(exc, (DBAPIError, PsycopgOperationalError)) and getattr(original, "sqlstate", None) == "55P03":
        return "database_lock_timeout", "database_lock_timeout", "LockNotAvailable"
    return None


def is_transient_database_error(exc: BaseException) -> bool:
    if database_failure(exc) is not None or isinstance(exc, DisconnectionError):
        return True
    original = exc.orig if isinstance(exc, DBAPIError) else exc
    if not isinstance(original, PsycopgOperationalError):
        return False
    # Server errors must match connection loss, shutdown, or capacity. libpq
    # connection failures can lack SQLSTATE, including non-retryable bad auth.
    state = original.sqlstate
    if state is not None:
        # libpq connect failures omit 57P03/53300; those need the message checks
        # below. Retain these codes for drivers that supply server diagnostics.
        return state.startswith("08") or state in {"57P01", "57P02", "57P03", "53300"}
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    message = str(original).lower()
    return any(marker in message for marker in (
        "connection refused", "server closed the connection", "ssl error: unexpected eof",
        "database system is shutting down", "database system is starting up",
        "connection reset by peer", "connection timed out", "connection timeout expired",
        "too many clients", "remaining connection slots are reserved",
        "in recovery mode", "not yet accepting connections",
    ))
