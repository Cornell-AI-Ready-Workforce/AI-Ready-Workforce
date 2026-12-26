"""Completion fault queues shared by synchronous and streamed retry tests."""

from copy import deepcopy
from uuid import UUID

import pytest

from app.providers.litellm_provider import _default_completion_fn
from app.providers.registry import invalidate_tenant_provider_cache
from app.providers.request_fingerprint import compute_request_fingerprint, normalize_request_params
from litellm_stream_helpers import as_completion


@pytest.fixture
def fault_completion(client, monkeypatch):
    clock, calls, waits = [0.0], [], []
    outcomes = []

    def completion(**kwargs):
        # Attempts of one call share a messages list, so record what this attempt sent.
        calls.append({**kwargs, 'messages': deepcopy(kwargs['messages'])})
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


def assert_retry(calls, waits):
    assert len(calls) == 2 and len(waits) == 1
    assert 1.0 <= waits[0] <= 2.0
    call_ids = [call['headers']['x-litellm-call-id'] for call in calls]
    assert call_ids[0].rsplit('.', 1)[0] == call_ids[1].rsplit('.', 1)[0]
    assert [call.rsplit('.', 1)[1] for call in call_ids] == ['1', '2']
    UUID(call_ids[0].rsplit('.', 1)[0])
    trace_ids = {call['headers']['x-litellm-trace-id'] for call in calls}
    assert len(trace_ids) == 1
    UUID(next(iter(trace_ids)))
    assert calls[0]['messages'] == calls[1]['messages']
    assert compute_request_fingerprint(calls[0]) == compute_request_fingerprint(calls[1])
    assert normalize_request_params(calls[0]) == normalize_request_params(calls[1])
    assert all(call['num_retries'] == call['max_retries'] == 0 for call in calls)
