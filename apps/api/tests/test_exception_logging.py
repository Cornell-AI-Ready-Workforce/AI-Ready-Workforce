import io
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import textwrap
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import pytest

from app.workers.main import configure_worker_logging
from error_log_helpers import SENTINEL


@pytest.fixture
def exception_probe(tmp_path):
    script = tmp_path / "exception_probe.py"
    script.write_text(textwrap.dedent('''
        import multiprocessing
        import sys
        import threading
        from contextlib import nullcontext
        from datetime import datetime, timezone

        def inner_failure():
            raise ValueError("inner SENTINEL-CANDIDATE-TEXT candidate@example.test")

        def chained_failure(*args, **kwargs):
            try:
                inner_failure()
            except ValueError as cause:
                error = RuntimeError("outer SENTINEL-CANDIDATE-TEXT submitted response")
                error.add_note("note SENTINEL-CANDIDATE-TEXT")
                raise error from cause

        def worker_child(stop_event, connection):
            from app.core.config import get_settings
            from app.core import telemetry
            from app.workers import main as worker, supervisor

            settings = get_settings()
            settings.worker_concurrency = 1
            settings.worker_poll_interval_seconds = 0.01
            worker.process_jobs_once = chained_failure
            worker.touch_worker_heartbeat = lambda *a, **k: None
            worker.touch_heartbeat_file = lambda *a, **k: None
            worker._emit_job_queue_metrics = lambda *a, **k: None
            worker._enqueue_assessment_autorevoke_jobs = lambda *a: datetime.max.replace(tzinfo=timezone.utc)
            telemetry.TelemetryRuntime = lambda *a, **k: nullcontext()
            supervisor._run_child("exception-probe", stop_event, connection)

        def cleanup_child(stop_event, connection):
            from app.services import jobs
            from app.workers import supervisor

            jobs.release_worker_jobs = chained_failure
            supervisor._release_claims("exception-probe", {"tenant_a"})

        if __name__ == "__main__":
            mode = sys.argv[1]
            if mode == "uvicorn":
                import uvicorn
                from app.main import app
                @app.get("/health/exception-probe")
                def request_failure():
                    chained_failure()
                uvicorn.run(app, fd=int(sys.argv[2]), lifespan="off", access_log=False)
            elif mode in {"worker", "cleanup"}:
                context = multiprocessing.get_context("spawn")
                receive, send = context.Pipe(duplex=False)
                stop_event = context.Event()
                child = context.Process(target=worker_child if mode == "worker" else cleanup_child,
                                        args=(stop_event, send))
                child.start()
                child.join(timeout=30)
                if child.is_alive():
                    child.kill()
                    child.join()
                    raise SystemExit(99)
                raise SystemExit(child.exitcode)
            else:
                from app.workers.main import configure_worker_logging
                configure_worker_logging()
                if mode == "sys":
                    chained_failure()
                else:
                    thread = threading.Thread(target=chained_failure)
                    thread.start()
                    thread.join()
    '''))
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
           "AIW_MODEL_PROVIDER": "smoke"}
    return script, env


def _assert_safe_chain(output):
    assert SENTINEL not in output
    assert "candidate@example.test" not in output
    assert "submitted response" not in output
    assert " in inner_failure" in output
    assert " in chained_failure" in output
    assert "ValueError: error_class=ValueError" in output
    assert "RuntimeError: error_class=RuntimeError" in output
    assert "raise error from cause" not in output


def test_uvicorn_exception_chain_is_sanitized(exception_probe, tmp_path):
    script, env = exception_probe
    with socket.socket() as listener, (tmp_path / "uvicorn.log").open("w+") as log:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, str(script), "uvicorn", str(listener.fileno())],
            env=env, stdout=log, stderr=log, pass_fds=(listener.fileno(),),
        )
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    with urlopen(f"http://127.0.0.1:{port}/health/exception-probe", timeout=1) as response:
                        pytest.fail(f"exception route returned {response.status}")
                except HTTPError as exc:
                    assert exc.code == 500
                    break
                except (URLError, TimeoutError):
                    assert process.poll() is None
                    time.sleep(0.05)
            else:
                pytest.fail("uvicorn did not start")
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        log.seek(0)
        output = log.read()
    assert "Exception in ASGI application" in output
    _assert_safe_chain(output)


@pytest.mark.parametrize("mode,exit_code", [("worker", 1), ("cleanup", 1), ("sys", 1), ("thread", 0)])
def test_uncaught_exception_chain_is_sanitized(exception_probe, mode, exit_code):
    script, env = exception_probe
    result = subprocess.run([sys.executable, str(script), mode], env=env,
                            capture_output=True, text=True, timeout=45)
    assert result.returncode == exit_code, result.stderr
    _assert_safe_chain(result.stdout + result.stderr)
    if mode == "cleanup":
        assert "worker_release_claims_failed" in result.stderr


def test_app_import_preserves_uncaught_script_message(exception_probe):
    _, env = exception_probe
    result = subprocess.run(
        [sys.executable, "-c", 'import app.main; raise RuntimeError("configure AIW_JWT_SIGNING_KEYS")'],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 1
    assert "RuntimeError: configure AIW_JWT_SIGNING_KEYS" in result.stderr


def test_pytest_reports_crashed_thread_after_app_import(exception_probe, tmp_path):
    _, env = exception_probe
    test_file = tmp_path / "test_thread_probe.py"
    test_file.write_text(textwrap.dedent('''
        import app.main
        import threading

        def test_thread_failure():
            from app.workers.main import configure_worker_logging
            configure_worker_logging()
            def fail():
                raise RuntimeError("thread probe failed")
            thread = threading.Thread(target=fail)
            thread.start()
            thread.join()
    '''))
    # The outer pytest process holds the shared database lock for this child too.
    result = subprocess.run(
        [sys.executable, "-c", "import pytest, sys; sys.exit(pytest.main(sys.argv[1:]))",
         str(test_file), "-q", "-W", "error::pytest.PytestUnhandledThreadExceptionWarning"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "PytestUnhandledThreadExceptionWarning" in result.stdout
    assert "thread probe failed" in result.stdout


def test_worker_logging_preserves_custom_exception_hooks(monkeypatch):
    def custom_hook(*args):
        pass

    monkeypatch.setattr(sys, "excepthook", custom_hook)
    monkeypatch.setattr(threading, "excepthook", custom_hook)
    configure_worker_logging()
    assert sys.excepthook is custom_hook
    assert threading.excepthook is custom_hook


def test_exception_groups_keep_nested_frames_and_safe_details(caplog):
    def grouped_failure():
        try:
            raise ValueError(SENTINEL)
        except ValueError as cause:
            raise RuntimeError(SENTINEL) from cause

    try:
        grouped_failure()
    except RuntimeError as error:
        nested = ExceptionGroup(SENTINEL, [error])
    try:
        raise KeyboardInterrupt(SENTINEL)
    except KeyboardInterrupt as error:
        group = BaseExceptionGroup(SENTINEL, [nested, error])
    group.add_note(SENTINEL)
    try:
        raise group
    except BaseException:
        logging.getLogger("exception-group-probe").exception("group_failed")

    assert SENTINEL not in caplog.text
    assert " in grouped_failure" in caplog.text
    assert " in test_exception_groups_keep_nested_frames_and_safe_details" in caplog.text
    assert [line for line in caplog.text.splitlines() if line.startswith("Exception group item")] == [
        "Exception group item 1:", "Exception group item 1.1:", "Exception group item 2:",
    ]
    for name in ("BaseExceptionGroup", "ExceptionGroup", "ValueError", "RuntimeError", "KeyboardInterrupt"):
        assert f"{name}: error_class={name}" in caplog.text


@pytest.mark.parametrize("chain", ["cause", "context", "suppressed", "cycle", "broken_message"])
def test_log_factory_sanitizes_before_any_handler(monkeypatch, chain):
    # Restore hooks and factory after exercising repeated worker configuration.
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr(logging, "_logRecordFactory", logging.getLogRecordFactory())
    configure_worker_logging()
    configure_worker_logging()
    streams = [io.StringIO(), io.StringIO()]
    logger = logging.getLogger("exception-probe")
    monkeypatch.setattr(logger, "handlers", [logging.StreamHandler(stream) for stream in streams])
    monkeypatch.setattr(logger, "propagate", False)
    monkeypatch.setattr(logger, "disabled", False)

    class BrokenMessage(Exception):
        def __str__(self):
            raise RuntimeError(SENTINEL)

    try:
        try:
            raise ValueError(SENTINEL)
        except ValueError as inner:
            outer = BrokenMessage() if chain == "broken_message" else RuntimeError(SENTINEL)
            outer.add_note(SENTINEL)
            if chain == "cycle":
                inner.__cause__ = outer
            if chain == "suppressed":
                raise outer from None
            if chain == "context":
                raise outer
            raise outer from inner
    except Exception:
        record = logger.makeRecord(logger.name, logging.ERROR, __file__, 1, "failure", (), sys.exc_info())
        assert record.exc_info is None
        assert SENTINEL not in record.exc_text
        logger.handle(record)

    assert streams[0].getvalue() == streams[1].getvalue()
    output = streams[0].getvalue()
    assert SENTINEL not in output
    assert " in test_log_factory_sanitizes_before_any_handler" in output
    assert ("ValueError: error_class=ValueError" in output) == (chain != "suppressed")
    assert ("BrokenMessage: error_class=BrokenMessage" if chain == "broken_message"
            else "RuntimeError: error_class=RuntimeError") in output
