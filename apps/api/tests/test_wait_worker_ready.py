from unittest.mock import Mock

import pytest
import requests

from scripts import wait_worker_ready as ready


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr("sys.argv", ["wait_worker_ready.py"])
    sleep = Mock(side_effect=AssertionError("must not retry this error"))
    monkeypatch.setattr(ready.time, "sleep", sleep)
    return sleep


def test_missing_bootstrap_token_fails_immediately(monkeypatch, capsys, no_wait):
    monkeypatch.delenv("AIW_API_TOKEN", raising=False)
    monkeypatch.delenv("AIW_BOOTSTRAP_TOKEN", raising=False)
    assert ready.main() == 1
    assert "AIW_BOOTSTRAP_TOKEN" in capsys.readouterr().err
    no_wait.assert_not_called()


@pytest.mark.parametrize("cause", [None, requests.ReadTimeout("read timed out"), OSError("DNS lookup failed")])
def test_non_connection_failures_are_reported_without_retry(monkeypatch, capsys, no_wait, cause):
    error = RuntimeError("authentication or response failed")
    error.__cause__ = cause
    monkeypatch.setattr(ready, "client_from_args", Mock(side_effect=error))
    assert ready.main() == 1
    assert str(error) in capsys.readouterr().err
    no_wait.assert_not_called()


def _connection_failure(cause):
    transport = requests.ConnectionError("connection failed")
    transport.__cause__ = cause
    error = RuntimeError("worker request: connection refused or reset")
    error.__cause__ = transport
    return error


@pytest.mark.parametrize("cause", [ConnectionRefusedError(), ConnectionResetError()])
def test_connection_failures_retry_until_a_fresh_heartbeat(monkeypatch, capsys, no_wait, cause):
    monkeypatch.setattr("sys.argv", ["wait_worker_ready.py", "--started-at", "2026-10-12T12:00:00+00:00"])
    no_wait.side_effect = None
    client = Mock()
    client.get.return_value = {"overall_status": "ok", "workers": [{
        "status": "ok", "last_seen_at": "2026-10-12T12:00:01+00:00",
    }]}
    monkeypatch.setattr(ready, "client_from_args", Mock(side_effect=[_connection_failure(cause), client]))
    assert ready.main() == 0
    no_wait.assert_called_once()
    assert "API and worker ready" in capsys.readouterr().out


def test_timeout_includes_last_connection_error(monkeypatch, capsys, no_wait):
    no_wait.side_effect = None
    monkeypatch.setattr(ready.time, "monotonic", Mock(side_effect=[0, 0, 121]))
    error = _connection_failure(ConnectionRefusedError())
    monkeypatch.setattr(ready, "client_from_args", Mock(side_effect=error))
    assert ready.main() == 1
    assert str(error) in capsys.readouterr().err


def test_old_heartbeat_does_not_make_new_stack_ready(monkeypatch, no_wait):
    monkeypatch.setattr("sys.argv", ["wait_worker_ready.py", "--started-at", "2026-10-12T12:00:00+00:00"])
    no_wait.side_effect = None
    client = Mock()
    client.get.side_effect = [
        {"overall_status": "ok", "workers": [{"status": "ok", "last_seen_at": timestamp}]}
        for timestamp in ("2026-10-12T11:59:59+00:00", "2026-10-12T12:00:01+00:00")
    ]
    monkeypatch.setattr(ready, "client_from_args", Mock(return_value=client))
    assert ready.main() == 0
    no_wait.assert_called_once()
