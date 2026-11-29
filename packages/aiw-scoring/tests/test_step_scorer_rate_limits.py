"""Rate-limit responses use bounded backoff and count actual retry requests."""

import pytest

from aiw_scoring import step_scorer_http as http


@pytest.mark.parametrize(
    "jitter,expected", [(0.5, [2.5, 5, 10, 20, 30, 30]), (1.5, [7.5, 15, 30, 60, 90, 90])]
)
def test_rate_limit_jitter_and_cap(monkeypatch, jitter, expected):
    bounds = []
    monkeypatch.setattr(http, "uniform", lambda a, b: bounds.append((a, b)) or jitter)
    assert [http.rate_limit_delay(k, None) for k in range(6)] == expected
    assert bounds == [(0.5, 1.5)] * 6
