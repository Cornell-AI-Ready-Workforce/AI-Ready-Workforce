"""Keep exception frames without exporting exception text or source lines."""

import logging
import sys
import threading
import traceback


def sanitized_exception_text(exc: BaseException, tb=None, *, job_error_detail) -> str:
    def render(exc, tb, ancestors, path=""):
        blocks, seen = [], set(ancestors)
        while exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            frames = traceback.StackSummary.extract(
                traceback.walk_tb(tb if tb is not None else exc.__traceback__), lookup_lines=False,
            )
            try:
                detail = job_error_detail(exc)
            except BaseException:  # Logging must survive a broken exception formatter.
                detail = f"error_class={type(exc).__name__}"
            block = "Traceback (most recent call last):\n"
            block += "".join(f"  {frame.filename}:{frame.lineno} in {frame.name}\n" for frame in frames)
            block += f"{type(exc).__name__}: {detail}"
            if isinstance(exc, BaseExceptionGroup):
                for index, item in enumerate(exc.exceptions, start=1):
                    item_path = f"{path}.{index}" if path else str(index)
                    block += f"\n\nException group item {item_path}:\n{render(item, None, seen, item_path)}"
            cause = exc.__cause__
            context = None if exc.__suppress_context__ else exc.__context__
            if cause is not None:
                block = "The above exception was the direct cause of the following exception:\n\n" + block
            elif context is not None:
                block = "During handling of the above exception, another exception occurred:\n\n" + block
            blocks.append(block)
            exc, tb = cause if cause is not None else context, None
        return "\n\n".join(reversed(blocks))

    try:
        return render(exc, tb, set())
    except BaseException:  # Keep raw tracebacks out of the fallback.
        return "BaseException: error_class=BaseException; traceback_render_failed"


def _log_uncaught_exception(exc_type, exc, tb) -> None:
    logging.getLogger("aiw.uncaught").error("uncaught_exception", exc_info=(exc_type, exc, tb))


def _log_thread_exception(args) -> None:
    if args.exc_type is not SystemExit:
        _log_uncaught_exception(args.exc_type, args.exc_value, args.exc_traceback)


def install_exception_logging(job_error_detail) -> None:
    previous = logging.getLogRecordFactory()
    if not getattr(previous, "_aiw_sanitizes_exceptions", False):
        def factory(*args, **kwargs):
            record = previous(*args, **kwargs)
            if record.exc_info:
                record.exc_text = sanitized_exception_text(
                    record.exc_info[1], record.exc_info[2], job_error_detail=job_error_detail,
                )
                record.exc_info = None
            return record

        factory._aiw_sanitizes_exceptions = True
        logging.setLogRecordFactory(factory)


def install_uncaught_exception_hooks() -> None:
    if sys.excepthook is sys.__excepthook__:
        sys.excepthook = _log_uncaught_exception
    if threading.excepthook is threading.__excepthook__:
        threading.excepthook = _log_thread_exception
