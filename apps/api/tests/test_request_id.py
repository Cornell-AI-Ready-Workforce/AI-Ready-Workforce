import asyncio
from uuid import UUID

import pytest
from fastapi import Request, Response

from app.api.deps import request_context
from app.core.request_context import get_request_id
from app.main import request_id_middleware


def test_request_id_header_present(client):
    response = client.get("/health")
    assert response.status_code == 200
    request_id = response.headers.get("x-request-id")
    assert request_id is not None
    UUID(request_id)


def test_request_id_is_unique_per_request(client):
    first = client.get("/health")
    second = client.get("/health")
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.headers.get("x-request-id") != second.headers.get("x-request-id")


@pytest.mark.parametrize("value", [b"", b"x" * 256, b"a\tb", b"\x7f", b"\xe9", b"~ " + b"x" * 253])
def test_request_id_middleware_uses_one_valid_id(value):
    request = Request({"type": "http", "method": "GET", "path": "/health", "headers": [(b"x-request-id", value)]})

    async def downstream(request):
        assert request_context(request).request_id == get_request_id() == request.state.request_id
        return Response()

    response = asyncio.run(request_id_middleware(request, downstream))
    request_id = response.headers["x-request-id"]
    assert request_id == request.state.request_id
    if len(value) == 255:
        assert request_id == value.decode()
    else:
        assert UUID(request_id).version == 4
