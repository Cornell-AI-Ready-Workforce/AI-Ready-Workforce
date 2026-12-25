import httpx
import httpx2
import pytest

from app.providers import transport_errors


@pytest.mark.parametrize("client", [httpx, httpx2])
@pytest.mark.parametrize("name", ["ConnectError", "ReadError", "WriteError"])
def test_dropped_connections_count_as_connection_failures(client, name):
    assert isinstance(getattr(client, name)("reset"), transport_errors.CONNECTION_FAILURES)


@pytest.mark.parametrize("client", [httpx, httpx2])
def test_timeouts_do_not_count_as_connection_failures(client):
    assert not isinstance(client.ReadTimeout("slow"), transport_errors.CONNECTION_FAILURES)
