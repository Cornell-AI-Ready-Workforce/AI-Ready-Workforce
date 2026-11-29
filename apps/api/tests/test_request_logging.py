import asyncio
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
from starlette.requests import Request

from app.main import request_id_middleware


def test_api_request_logs_are_bare_json(tmp_path):
    # A cold process exercises the ECS handler; pytest installs its own root handlers.
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent("""
            import json
            import logging

            import app.main

            payload = {
                "event": "request_completed", "request_id": "request-test",
                "method": "GET", "path": "/v1/sessions/session-test/workspace/artifacts",
                "latency_ms": 477, "status_code": 200,
            }
            app.main.logger.info(json.dumps(payload))
            try:
                raise RuntimeError("test failure")
            except RuntimeError:
                payload.update(event="request_failed", status_code=500)
                app.main.logger.exception(json.dumps(payload))
                logging.getLogger("aiw.other").exception("other failure")
            logging.getLogger("aiw.other").info("other message")
        """)],
        cwd=tmp_path,
        env={
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
            "AIW_MODEL_PROVIDER": "smoke",
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    lines = result.stderr.splitlines()
    completed = (
        '{"event": "request_completed", "request_id": "request-test", "method": "GET", '
        '"path": "/v1/sessions/session-test/workspace/artifacts", "latency_ms": 477, "status_code": 200}'
    )
    assert lines[0] == completed
    assert lines[1] == completed.replace("request_completed", "request_failed").replace("200", "500")
    assert lines[2] == "ERROR:aiw.other:other failure"
    assert lines[3] == "Traceback (most recent call last):"
    assert lines[-2:] == ["RuntimeError: error_class=RuntimeError", "INFO:aiw.other:other message"]


def test_request_records_propagate_to_caplog(client, caplog):
    with caplog.at_level(logging.INFO, logger="aiw.request"):
        response = client.get("/health")

    records = [record for record in caplog.records if record.name == "aiw.request"]
    assert len(records) == 1
    payload = json.loads(records[0].getMessage())
    assert payload["event"] == "request_completed"
    assert payload["request_id"] == response.headers["X-Request-Id"]
    assert payload["path"] == "/health"


def test_failed_request_records_keep_sanitized_detail_for_caplog(caplog):
    async def fail(_request):
        raise RuntimeError("test failure")

    request = Request({"type": "http", "method": "GET", "path": "/health", "headers": []})
    with caplog.at_level(logging.ERROR, logger="aiw.request"), pytest.raises(RuntimeError, match="test failure"):
        asyncio.run(request_id_middleware(request, fail))

    records = [record for record in caplog.records if record.name == "aiw.request"]
    assert len(records) == 1
    payload = json.loads(records[0].getMessage())
    assert payload["event"] == "request_failed"
    assert payload["status_code"] == 500
    assert records[0].exc_info is None
    assert payload["error_detail"] == "error_class=RuntimeError"
