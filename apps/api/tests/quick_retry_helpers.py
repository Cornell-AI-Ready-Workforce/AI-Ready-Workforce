"""Completion fault queues shared by synchronous and streamed retry tests."""

import pytest

from app.providers.litellm_provider import _default_completion_fn
from app.providers.registry import invalidate_tenant_provider_cache
from litellm_stream_helpers import as_completion


@pytest.fixture
def fault_completion(client, monkeypatch):
    clock, calls, waits = [0.0], [], []
    outcomes = []

    def completion(**kwargs):
        calls.append(kwargs)
        duration, value = outcomes.pop(0)
        clock[0] += duration
        if callable(value):
            value = value(kwargs)
        if isinstance(value, BaseException):
            raise value
        return as_completion(kwargs, value)

    def sleep(seconds):
        waits.append(seconds)
        clock[0] += seconds

    async def async_completion(**kwargs):
        kwargs.pop('client', None)
        return completion(**kwargs)

    monkeypatch.setattr('litellm.completion', completion)
    monkeypatch.setattr('litellm.acompletion', async_completion)
    monkeypatch.setattr('app.providers.litellm_provider._default_completion_fn', _default_completion_fn)
    monkeypatch.setattr('app.providers.litellm_provider.time.monotonic', lambda: clock[0])
    monkeypatch.setattr('app.api.v1.endpoints.candidate_workspace.monotonic', lambda: clock[0])
    monkeypatch.setattr('app.providers.litellm_provider.time.sleep', sleep)
    invalidate_tenant_provider_cache('tenant_a')
    yield outcomes, calls, waits, clock
    invalidate_tenant_provider_cache('tenant_a')

