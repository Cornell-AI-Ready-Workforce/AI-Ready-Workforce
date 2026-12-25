import json
from unittest.mock import Mock

import pytest

from aiw_scoring.engine_runner import DimensionRequest, Response, Transport, run_dimension


@pytest.mark.parametrize(
    "status, retry_after, expected_wait",
    [(503, "90", 60), (429, "17", 17)],
)
def test_judge_honors_retry_after_before_retrying(status, retry_after, expected_wait):
    transport = Mock(spec=Transport)
    transport.send.side_effect = [
        Response(status, headers={"Retry-After": retry_after}),
        Response(200, b'{"choices":[{"message":{"content":"{}"}}]}'),
    ]
    waits = []
    result = run_dimension(
        DimensionRequest("description", "synthetic-judge", "high", {}, {}, "draft_11"),
        messages=[],
        schema={"type": "object"},
        transport=transport,
        sleep=waits.append,
        jitter=lambda low, high: 1.0,
        validate=lambda content: (json.loads(content), []),
    )

    assert waits == [expected_wait]
    assert result.answer == {}
