"""L241 faults exercise the provider retry owner with fakes and loopback HTTP."""
import json
import base64
import hashlib
from uuid import UUID

import httpx
import httpx2
import pytest
from litellm import (APIConnectionError, BadRequestError, ContentPolicyViolationError, RateLimitError,
                     ServiceUnavailableError, Timeout)

from app.providers.litellm_provider import LiteLLMProvider, _default_completion_fn
from app.providers.llm_call_context import LLMCallContext
from app.providers.model_catalog import SUPPORTED_MODEL_IDS
from app.providers.request_fingerprint import compute_request_fingerprint, normalize_request_params
from app.services import feedback_chat
from app.services.candidate_workspace import artifact_path
from app.repositories.runtime import session_repository
from workspace_turn_helpers import _artifact, _post_message, _session
from litellm_stream_helpers import FakeStream, chunk
from quick_retry_helpers import fault_completion as fault_completion
from test_feedback_chat import REPAIR_CHECKS, bundle, chat_context, failed_reply, post, reply, reply_job



def transient(status):
    error = RateLimitError if status == 429 else ServiceUnavailableError
    return error(message='PRIVATE', model='test', llm_provider='openai')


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


@pytest.mark.parametrize('fault,duration,retried', [
    (transient(429), 0.25, True),
    (transient(503), 0.25, True),
    (ConnectionResetError('PRIVATE'), 0.25, True),
    (httpx.RemoteProtocolError('PRIVATE'), 0.25, True),
    (httpx2.ConnectError('PRIVATE'), 0.25, True),
    (APIConnectionError(message='PRIVATE', model='test', llm_provider='openai'), 0.25, True),
    (Timeout(message='PRIVATE', model='test', llm_provider='openai'), 0.25, False),
    (httpx.ReadTimeout('PRIVATE'), 0.25, False),
    (httpx2.ReadTimeout('PRIVATE'), 0.25, False),
    (BadRequestError(message='PRIVATE', model='test', llm_provider='openai'), 0.25, False),
    (ContentPolicyViolationError(message='PRIVATE', model='test', llm_provider='openai'), 0.25, False),
    (ValueError('PRIVATE'), 0.25, False),
    (transient(429), 60.0, False),
], ids=['429', '503', 'reset', 'protocol', 'httpx2_connect', 'api_connection', 'timeout', 'read_timeout', 'httpx2_read_timeout', '400', 'refusal', 'validation', '60_seconds'])
def test_quick_retry_fault_policy(fault_completion, caplog, fault, duration, retried):
    from app.providers.contracts import QuickRetryPolicy
    outcomes, calls, waits, _clock = fault_completion
    outcomes.extend([(duration, fault), (0.25, {'content': json.dumps(reply())})])
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0)
    with caplog.at_level('INFO', logger='aiw.llm'):
        if retried:
            output = provider.evaluate_structured('fixture', context=LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat'),
                response_schema={}, retry_policy=QuickRetryPolicy())
            assert json.loads(output.content) == reply()
            assert output.attempts == 2
            assert_retry(calls, waits)
        else:
            with pytest.raises(type(fault)):
                provider.evaluate_structured('fixture', context=LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat'),
                    response_schema={}, retry_policy=QuickRetryPolicy())
            assert len(calls) == 1 and waits == []
    logs = [json.loads(record.getMessage()) for record in caplog.records if record.name == 'aiw.llm']
    retries = [entry for entry in logs if entry['event'] == 'llm_call_retry']
    assert len(retries) == int(retried)
    if retried:
        assert retries[0]['purpose'] == 'feedback_assistant_chat'
        assert retries[0]['attempt'] == 1
        assert retries[0]['error'] == type(fault).__name__
        assert retries[0]['error_code'] == getattr(fault, 'status_code', None)
        assert retries[0]['elapsed_ms'] == 250
        assert retries[0]['sleep_s'] == waits[0]
        assert retries[0]['call_id'] == calls[0]['headers']['x-litellm-call-id']
        assert retries[0]['trace_id'] == calls[0]['headers']['x-litellm-trace-id']
    assert 'PRIVATE' not in caplog.text


def test_quick_retry_preserves_original_request(fault_completion, monkeypatch):
    from dataclasses import dataclass
    from app.providers.contracts import ProviderOutput, QuickRetryPolicy

    # A distinct default makes an omitted provider attempt count fail on first success.
    @dataclass(frozen=True)
    class UnreportedOutput(ProviderOutput):
        attempts: int = 0

    monkeypatch.setattr('app.providers.litellm_provider.ProviderOutput', UnreportedOutput)
    outcomes, calls, _waits, _clock = fault_completion
    outcomes.extend([(0.25, {'content': json.dumps(reply())})] * 2)
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0)
    context = LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat')
    for policy in (None, QuickRetryPolicy()):
        output = provider.evaluate_structured('fixture', context=context, response_schema={}, retry_policy=policy)
        assert output.attempts == 1
    assert calls[0]['messages'] == calls[1]['messages']
    assert compute_request_fingerprint(calls[0]) == compute_request_fingerprint(calls[1])
    assert normalize_request_params(calls[0]) == normalize_request_params(calls[1])


def test_quick_retry_rejects_wrapped_timeout(fault_completion):
    from app.providers.contracts import QuickRetryPolicy
    outcomes, calls, waits, _clock = fault_completion
    error = APIConnectionError(message='PRIVATE', model='test', llm_provider='openai')
    error.__cause__ = httpx.ReadTimeout('PRIVATE')
    outcomes.append((0.25, error))
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0)
    with pytest.raises(APIConnectionError):
        provider.evaluate_structured('fixture', context=LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat'),
            response_schema={}, retry_policy=QuickRetryPolicy())
    assert len(calls) == 1 and waits == []


@pytest.mark.parametrize('draw,expected_wait', [(0.0, 1.0), (1.0, 2.0)])
def test_quick_retry_jitter_bounds(fault_completion, monkeypatch, draw, expected_wait):
    from app.providers.contracts import QuickRetryPolicy
    outcomes, calls, waits, _clock = fault_completion
    outcomes.extend([(0.25, transient(429)), (0.25, {'content': json.dumps(reply())})])
    monkeypatch.setattr('tenacity.wait.random.random', lambda: draw)
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0)
    provider.evaluate_structured('fixture', context=LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat'),
        response_schema={}, retry_policy=QuickRetryPolicy())
    assert_retry(calls, waits)
    assert waits == [expected_wait]


@pytest.mark.parametrize('retry_after,draw,expected_wait,valid', [
    ('2', 0.5, 2.0, True),
    ('0', 0.5, 1.0, True),
    ('0.5', 0.5, 1.5, False),
    ('3', 0.5, 1.5, True),
    (None, 0.5, 1.5, False),
    ('PRIVATE_HEADER', 0.5, 1.5, False),
    ('NaN', 0.5, 1.5, False),
    ('-1', 0.5, 1.5, False),
    ('1\n', 0.5, 1.5, False),
    ('Thu, 01 Jan 1970 00:00:02 GMT', 0.5, 2.0, True),
    ('Wed, 31 Dec 1969 23:59:59 GMT', 0.25, 0.5, True),
    ('Thu, 01 Jan 1970 00:00:02 GMT PRIVATE_HEADER', 0.5, 1.5, False),
])
def test_retry_logs_limit_source_and_honors_short_retry_after(fault_completion, monkeypatch, caplog,
                                                            retry_after, draw, expected_wait, valid):
    from app.providers.contracts import QuickRetryPolicy

    outcomes, calls, waits, _clock = fault_completion
    fault = RateLimitError(message='PRIVATE_PROMPT PRIVATE_RESPONSE ' * 100, model='test', llm_provider='openai',
                          body={'error': {'message': 'PRIVATE_RESPONSE', 'type': 'throttling_error', 'code': '429'}})
    fault.litellm_response_headers = httpx.Headers({
        'x-litellm-call-id': 'gateway-call', 'x-litellm-version': 'gateway-version',
        'x-litellm-model-api-base': 'https://gateway.test/upstream',
        'x-litellm-attempted-retries': '2', 'x-litellm-attempted-fallbacks': '1',
        'rate_limit_type': 'tokens',
        'x-private-response': 'PRIVATE_HEADER',
        **({'retry-after': retry_after} if retry_after is not None else {}),
    })
    outcomes.extend([(0.25, fault), (0.25, {'content': '{}'})])
    monkeypatch.setattr('tenacity.wait.random.random', lambda: draw)
    monkeypatch.setattr('app.providers.litellm_provider.time.time', lambda: 0.0)
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0)
    with caplog.at_level('INFO', logger='aiw.llm'):
        provider.evaluate_structured('PRIVATE_PROMPT',
            context=LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat'),
            response_schema={}, retry_policy=QuickRetryPolicy())

    retry = next(json.loads(record.getMessage()) for record in caplog.records
                 if record.name == 'aiw.llm' and json.loads(record.getMessage())['event'] == 'llm_call_retry')
    assert retry['error_code'] == retry['status_code'] == 429
    assert retry['gateway_call_id'] == 'gateway-call'
    assert retry['gateway_version'] == 'gateway-version'
    assert retry['gateway_model_api_base'] == 'https://gateway.test/upstream'
    assert retry['gateway_attempted_retries'] == 2
    assert retry['gateway_attempted_fallbacks'] == 1
    assert retry['gateway_rate_limit_type'] == 'tokens'
    assert retry['provider_error_type'] == 'throttling_error'
    assert 'error_class=RateLimitError' in retry['error_detail']
    assert len(retry['error_detail']) <= 512
    if retry_after is None:
        assert 'retry_after' not in retry
    else:
        assert retry['retry_after'] == (retry_after if valid else 'invalid')
    assert waits == [expected_wait] and retry['sleep_s'] == expected_wait
    assert len(calls) == 2
    assert 'PRIVATE' not in caplog.text


def test_quick_retry_streaming_does_not_retry(fault_completion):
    from app.providers.contracts import QuickRetryPolicy
    outcomes, calls, waits, _clock = fault_completion
    outcomes.append((0.25, lambda _: FakeStream([chunk()], error=transient(503))))
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0,
        completion_fn=lambda **kwargs: _default_completion_fn(**kwargs, stream=True))
    with pytest.raises(ServiceUnavailableError):
        provider.evaluate_structured('fixture', context=LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat'),
            response_schema={}, retry_policy=QuickRetryPolicy())
    assert len(calls) == 1 and waits == []


@pytest.mark.parametrize('oversleep', [False, True])
def test_quick_retry_requires_five_seconds_after_wait(fault_completion, monkeypatch, oversleep):
    from app.providers.contracts import QuickRetryPolicy
    outcomes, calls, waits, clock = fault_completion
    outcomes.extend([(0.25, transient(503)), (0.25, {'content': json.dumps(reply())})])
    monkeypatch.setattr('tenacity.wait.random.random', lambda: 0.5)
    if oversleep:
        def delayed_sleep(seconds):
            waits.append(seconds)
            clock[0] += seconds + 5.0
        monkeypatch.setattr('app.providers.litellm_provider.time.sleep', delayed_sleep)
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0)
    policy = QuickRetryPolicy(remaining_seconds=lambda: (7.0 if oversleep else 6.0) - clock[0])
    with pytest.raises(ServiceUnavailableError):
        provider.evaluate_structured('fixture', context=LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat'),
            response_schema={}, retry_policy=policy)
    assert len(calls) == 1
    assert waits == ([1.5] if oversleep else [])


@pytest.mark.parametrize('second,code', [
    (None, None),
    (503, 'provider_error'),
    ('timeout', 'timeout'),
])
def test_chat_quick_retry_spends_second_call_and_job_delivers_once(client, admin_headers, monkeypatch,
                                                                 fault_completion, second, code):
    from app.services.jobs import _execute_job_with_principal
    outcomes, calls, waits, _clock = fault_completion
    context = chat_context(client, admin_headers, monkeypatch)
    exchange = post(client, context, reply()['answer']).json()
    job = reply_job(context, exchange['reply']['id'])
    value = ({'content': json.dumps(reply())} if second is None else
             Timeout(message='PRIVATE', model='test', llm_provider='openai') if second == 'timeout' else transient(second))
    outcomes.extend([(0.25, transient(503)), (0.25, value)])
    result = _execute_job_with_principal(job)
    assert result['status'] == ('delivered' if code is None else 'failed')
    if code is not None:
        assert result['failure_code'] == code
    assert_retry(calls, waits)
    before = session_repository.list_events(UUID(context['session_id']))
    assert _execute_job_with_principal(job) == {'status': 'skipped', 'reason': 'not_pending'}
    assert session_repository.list_events(UUID(context['session_id'])) == before
    terminal = [event for event in before if event['event_type'] in
                {'feedback_chat_reply_delivered', 'feedback_chat_reply_failed'}]
    assert len(terminal) == 1 and job.max_attempts == 1


def test_chat_check_repair_persists_reply_and_links_repair_call(client, admin_headers, monkeypatch, fault_completion):
    from sqlalchemy import select
    from app.db.router import get_session_for_tenant
    from app.models.entities import FeedbackChatMessageModel
    from app.models.model_calls import LLMCallRecordModel

    outcomes, calls, waits, _clock = fault_completion
    context = chat_context(client, admin_headers, monkeypatch)
    response = post(client, context, reply()['answer'])
    assert response.status_code == 202, response.text
    exchange = response.json()
    reply_id = exchange['reply']['id']
    first = dict(reply('PRIVATE initial answer.'), move_ids=['unknown_move'])
    repaired = reply()
    outcomes.extend([(0.25, {'content': json.dumps(first)}), (0.25, {'content': json.dumps(repaired)})])
    result = feedback_chat.deliver_pending_reply(reply_job(context, reply_id))
    assert result['status'] == 'delivered'
    assert len(calls) == 2 and waits == [] and outcomes == []
    with get_session_for_tenant('tenant_a') as db:
        stored = db.get(FeedbackChatMessageModel, reply_id)
        records = db.scalars(select(LLMCallRecordModel).where(
            LLMCallRecordModel.tenant_id == 'tenant_a', LLMCallRecordModel.job_id == reply_id,
            LLMCallRecordModel.purpose == 'feedback_assistant_chat').order_by(LLMCallRecordModel.created_at)).all()
        assert stored.status == 'delivered' and stored.text == repaired['answer']
        assert len(records) == 2
        assert records[0].request_params['prompt_messages'] == calls[0]['messages']
        assert records[1].request_params['prompt_messages'] == calls[1]['messages']
        assert records[0].id != records[1].id
        assert stored.llm_call_id == records[1].id and stored.llm_call_id != records[0].id
    events = session_repository.list_events(UUID(context['session_id']))
    delivered = next(event for event in events if event['event_type'] == 'feedback_chat_reply_delivered')
    assert delivered['payload']['llm_call_id'] == stored.llm_call_id


# A representative failed check exhausts the shared budget; chat tests cover each check.
@pytest.mark.parametrize('check,code,_check_text', [
    pytest.param(*row, id=row[0]) for row in REPAIR_CHECKS
    if row[0] in {'invalid_json'}
])
def test_chat_quick_retry_leaves_no_call_for_check_repair(fault_completion, caplog, check, code, _check_text):
    outcomes, calls, waits, _clock = fault_completion
    data = bundle()
    first, _span = failed_reply(check, data)
    content = first if isinstance(first, str) else json.dumps(first)
    outcomes.extend([(0.25, transient(503)), (0.25, {'content': content}), (0.25, {'content': json.dumps(reply())})])
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0,
        request_timeout_seconds=feedback_chat.CHAT_TIMEOUT_SECONDS)
    with caplog.at_level('INFO'):
        result = feedback_chat.generate_reply('fixture', tenant_id='tenant_a', session_id='fixture', call_id='reply',
            provider=provider, bundle=data, history=[dict(id='q', role='candidate', text='Explain this.')])
    assert result.status == 'failed' and result.failure_code == code and result.text == ''
    assert_retry(calls, waits)
    assert len(outcomes) == 1
    assert f'check={check} reply_id=reply' in caplog.text
    assert 'feedback_chat_repair_' not in caplog.text
    assert 'PRIVATE' not in caplog.text


@pytest.mark.parametrize('error,code', [(transient(503), 'provider_error'),
    (Timeout(message='PRIVATE', model='test', llm_provider='openai'), 'timeout')])
def test_chat_repair_transport_failure_does_not_quick_retry(fault_completion, caplog, error, code):
    outcomes, calls, waits, _clock = fault_completion
    first = dict(reply(), move_ids=['unknown_move'])
    outcomes.extend([(0.25, {'content': json.dumps(first)}), (0.25, error), (0.25, {'content': json.dumps(reply())})])
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0,
        request_timeout_seconds=feedback_chat.CHAT_TIMEOUT_SECONDS)
    with caplog.at_level('INFO'):
        result = feedback_chat.generate_reply('fixture', tenant_id='tenant_a', session_id='fixture', call_id='reply',
            provider=provider, bundle=bundle(), history=[dict(id='q', role='candidate', text='Explain this.')])
    assert result.status == 'failed' and result.failure_code == code
    assert len(calls) == 2 and waits == [] and len(outcomes) == 1
    assert all(call['timeout'] == feedback_chat.CHAT_TIMEOUT_SECONDS for call in calls)
    assert all(call['max_retries'] == call['num_retries'] == 0 for call in calls)
    assert 'feedback_chat_repair_result outcome=failed check=none reply_id=reply' in caplog.text
    assert 'PRIVATE' not in caplog.text


def test_chat_timeout_has_no_retry(fault_completion):
    outcomes, calls, waits, _clock = fault_completion
    outcomes.extend([(0.25, Timeout(message='PRIVATE', model='test', llm_provider='openai')),
                     (0.25, {'content': json.dumps(reply())})])
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS), max_retries=0)
    result = feedback_chat.generate_reply('fixture', tenant_id='tenant_a', session_id='fixture', call_id='reply',
        provider=provider, bundle=bundle(), history=[dict(id='q', role='candidate', text=reply()['answer'])])
    assert result.status == 'failed' and result.failure_code == 'timeout'
    assert len(calls) == 1 and waits == []


@pytest.mark.parametrize('guard', ['time', 'continuation'])
def test_assistant_quick_retry_guards(client, candidate_headers, monkeypatch, fault_completion, guard):
    from app.services import candidate_workspace_assistant_turn as turns
    from app.services.candidate_workspace_turn import loop
    outcomes, calls, waits, clock = fault_completion
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, reply()['answer'])
    monkeypatch.setattr(turns, 'monotonic', lambda: clock[0], raising=False)
    if guard == 'continuation':
        outcomes.append((0.25, {'choices': [{'message': {'content': reply()['answer']}, 'finish_reason': 'length'}]}))
    elif guard == 'time':
        original_render = loop._render_prompt

        def slow_render(**kwargs):
            clock[0] = 476.0
            return original_render(**kwargs)

        monkeypatch.setattr(loop, '_render_prompt', slow_render)
    outcomes.extend([(0.25, transient(503)), (0.25, {'content': reply()['answer']})])
    response = client.post(f'/v1/sessions/{session_id}/workspace/assistant/turn', headers=candidate_headers,
                           json={'request_message_id': message_id})
    if guard == 'continuation':
        assert response.status_code == 201, response.text
        retried_calls = calls[1:]
        assert_retry(retried_calls, waits)
        assert float(retried_calls[1]['headers']['x-litellm-timeout']) == pytest.approx(
            min(calls[1]['timeout'], 480.0 - 0.5 - waits[0]))
        assert retried_calls[1]['timeout'] == float(retried_calls[1]['headers']['x-litellm-timeout'])
    else:
        assert response.status_code == 503, response.text
        assert response.json()['error_code'] == 'assistant_turn_provider_unavailable'
        assert len(calls) == 1 and waits == []
    if guard == 'time':
        # A full-budget control proves the failure came from the deadline rather than disabled retries.
        monkeypatch.setattr(loop, '_render_prompt', original_render)
        outcomes.clear()
        calls.clear()
        outcomes.extend([(0.25, transient(503)), (0.25, {'content': reply()['answer']})])
        message_id = _post_message(client, candidate_headers, session_id, reply()['answer'])
        response = client.post(f'/v1/sessions/{session_id}/workspace/assistant/turn', headers=candidate_headers,
                               json={'request_message_id': message_id})
        assert response.status_code == 201, response.text
        assert_retry(calls, waits)
        assert calls[1]['timeout'] == pytest.approx(min(calls[0]['timeout'], 480.0 - 0.25 - waits[0]))
        assert float(calls[1]['headers']['x-litellm-timeout']) == calls[1]['timeout']


def tool_response(name, arguments, call_id='step-1'):
    return {'content': None, 'tool_calls': [{'id': call_id, 'type': 'function',
        'function': {'name': name, 'arguments': json.dumps(arguments)}}]}


@pytest.fixture
def assistant_retry_turn(client, candidate_headers, monkeypatch, fault_completion):
    from app.services import candidate_workspace_assistant_turn as turns
    from app.services.candidate_workspace import workspace_service
    from app.services.candidate_workspace_tool_invocations import list_turn_invocations
    from app.services.ai_assistant_tools import ai_assistant_host
    outcomes, calls, waits, clock = fault_completion
    session_id = _session()
    artifact = _artifact(session_id)
    message_id = _post_message(client, candidate_headers, session_id, reply()['answer'])
    monkeypatch.setattr(turns, 'monotonic', lambda: clock[0])
    read_runs = []
    read_seconds = [0.0]
    handle = ai_assistant_host.handle_tool_call

    def tracked_read(**kwargs):
        target_read = kwargs['tool_name'] == 'read' and kwargs['arguments'].get('artifact_id') == artifact['artifact_id']
        if target_read:
            read_runs.append(artifact['artifact_id'])
        result = handle(**kwargs)
        if target_read:
            clock[0] += read_seconds[0]
        return result

    monkeypatch.setattr(ai_assistant_host, 'handle_tool_call', tracked_read)

    def run(*, new_message=False):
        nonlocal message_id
        if new_message:
            message_id = _post_message(client, candidate_headers, session_id, reply()['answer'])
        return client.post(f'/v1/sessions/{session_id}/workspace/assistant/turn', headers=candidate_headers,
                           json={'request_message_id': message_id})

    def receipts():
        events = session_repository.list_events(UUID(session_id))
        started = next(event for event in events if event['event_type'] == 'assistant_turn_started'
                       and event['payload']['request_message_id'] == message_id)
        rows = list_turn_invocations(tenant_id='tenant_a', session_id=session_id,
            assistant_turn_id=started['payload']['assistant_turn_id'], request_message_id=message_id)
        return rows, events

    return dict(outcomes=outcomes, calls=calls, waits=waits, clock=clock, artifact=artifact, run=run,
                receipts=receipts, read_runs=read_runs, read_seconds=read_seconds, workspace=workspace_service,
                session_id=session_id, message_id=message_id)


@pytest.mark.parametrize('exhausted', [False, True], ids=['success', 'exhausted'])
def test_assistant_later_step_retries_after_read_once(assistant_retry_turn, exhausted):
    turn = assistant_retry_turn
    turn['outcomes'].extend([
        (0.25, tool_response('read', {'artifact_id': turn['artifact']['artifact_id']})),
        (0.25, transient(503)),
        (0.25, transient(503) if exhausted else {'content': reply()['answer']}),
    ])
    response = turn['run']()
    assert response.status_code == (503 if exhausted else 201), response.text
    if exhausted:
        assert response.json()['error_code'] == 'assistant_turn_provider_unavailable'
    assert_retry(turn['calls'][1:], turn['waits'])
    assert turn['read_runs'] == [turn['artifact']['artifact_id']]
    rows, events = turn['receipts']()
    assert [(row['step_index'], row['tool_name'], row['status']) for row in rows] == [(0, 'read', 'completed')]
    terminal = [event['event_type'] for event in events
                if event['event_type'] in {'assistant_turn_completed', 'assistant_turn_failed'}]
    assert terminal == ['assistant_turn_failed' if exhausted else 'assistant_turn_completed']
    assert turn['calls'][2]['timeout'] == pytest.approx(min(turn['calls'][1]['timeout'], 480.0 - 0.5 - turn['waits'][0]))


def test_assistant_later_continuation_retries_after_read_once(assistant_retry_turn):
    turn = assistant_retry_turn
    turn['outcomes'].extend([
        (0.25, tool_response('read', {'artifact_id': turn['artifact']['artifact_id']})),
        (0.25, {'choices': [{'message': {'content': reply()['answer']}, 'finish_reason': 'length'}]}),
        (0.25, transient(503)),
        (0.25, {'content': reply()['answer']}),
    ])
    response = turn['run']()
    assert response.status_code == 201, response.text
    assert_retry(turn['calls'][2:], turn['waits'])
    assert turn['read_runs'] == [turn['artifact']['artifact_id']]
    rows, events = turn['receipts']()
    assert [(row['step_index'], row['tool_name'], row['status']) for row in rows] == [(0, 'read', 'completed')]
    assert sum(event['event_type'] == 'assistant_turn_completed' for event in events) == 1
    assert turn['calls'][3]['timeout'] == pytest.approx(min(turn['calls'][2]['timeout'], 480.0 - 0.75 - turn['waits'][0]))


def test_assistant_later_step_checks_remaining_time(assistant_retry_turn):
    turn = assistant_retry_turn
    read = tool_response('read', {'artifact_id': turn['artifact']['artifact_id']})
    turn['read_seconds'][0] = 476.0
    turn['outcomes'].extend([(0.25, read), (0.25, transient(503)), (0.25, {'content': reply()['answer']})])
    response = turn['run']()
    assert response.status_code == 503, response.text
    assert response.json()['error_code'] == 'assistant_turn_provider_unavailable'
    assert len(turn['calls']) == 2 and turn['waits'] == []
    assert turn['read_runs'] == [turn['artifact']['artifact_id']]
    rows, _events = turn['receipts']()
    assert len(rows) == 1 and rows[0]['status'] == 'completed'

    # The same later step with enough time proves the guard did not pass because retries were disabled.
    turn['outcomes'].clear()
    turn['calls'].clear()
    turn['read_runs'].clear()
    turn['read_seconds'][0] = 0.0
    turn['outcomes'].extend([(0.25, read), (0.25, transient(503)), (0.25, {'content': reply()['answer']})])
    response = turn['run'](new_message=True)
    assert response.status_code == 201, response.text
    assert_retry(turn['calls'][1:], turn['waits'])
    assert turn['read_runs'] == [turn['artifact']['artifact_id']]
    rows, _events = turn['receipts']()
    assert len(rows) == 1 and rows[0]['status'] == 'completed'
    assert turn['calls'][2]['timeout'] == pytest.approx(min(turn['calls'][1]['timeout'], 480.0 - 0.5 - turn['waits'][0]))


def test_assistant_later_step_retries_after_shell_write_once(assistant_retry_turn, monkeypatch):
    from app.core.config import get_settings
    turn = assistant_retry_turn
    path = 'outputs/quick_retry.txt'
    content = turn['artifact']['latest_revision']['content'].encode()
    shell_runs = []

    class Executor:
        runtime_backend = 'docker'

        def run_shell(self, request):
            shell_runs.append(request.command)
            return dict(ok=True, exit_code=0, stdout='', stderr='', stdout_truncated=False,
                stderr_truncated=False, error=None, runtime_ms=1, runtime_backend='docker', generated_files=[dict(
                    path=path, content_base64=base64.b64encode(content).decode(),
                    sha256=hashlib.sha256(content).hexdigest(), size_bytes=len(content))])

    monkeypatch.setattr(get_settings(), 'session_executor_backend', 'docker')
    monkeypatch.setattr('app.services.ai_assistant_tools.get_session_executor', lambda: Executor())
    command = f"cat {artifact_path(turn['artifact'])} > {path}"

    def apply_written_file(kwargs):
        staged = json.loads(kwargs['messages'][-1]['content'])['staged_outputs'][0]
        return tool_response('write', dict(summary=reply()['answer'], rationale=reply()['answer'],
            files=[dict(path=path, staged_output_id=staged['staged_output_id'], artifact_type='file',
                        title=turn['artifact']['title'])]), call_id='step-2')

    turn['outcomes'].extend([(0.25, tool_response('shell', {'command': command})),
                             (0.25, transient(429)), (0.25, apply_written_file)])
    response = turn['run']()
    assert response.status_code == 201, response.text
    assert response.json()['changeset']['status'] == 'applied'
    assert_retry(turn['calls'][1:], turn['waits'])
    assert shell_runs == [command]
    rows, events = turn['receipts']()
    assert [(row['step_index'], row['tool_name'], row['status']) for row in rows] == [
        (0, 'shell', 'completed'), (1, 'write', 'completed')]
    artifacts = [artifact for artifact in turn['workspace'].list_artifacts(turn['artifact']['session_id'])
                 if artifact_path(artifact) == path]
    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert len(turn['workspace'].list_revisions(artifact['artifact_id'])) == 1
    assert sum(event['event_type'] == 'assistant_turn_completed' for event in events) == 1

    replay = turn['run']()
    assert replay.status_code == 201, replay.text
    assert replay.json()['changeset']['changeset_id'] == response.json()['changeset']['changeset_id']
    assert len(turn['calls']) == 3 and shell_runs == [command]
    assert turn['receipts']()[0] == rows
    assert len(turn['workspace'].list_revisions(artifact['artifact_id'])) == 1


@pytest.mark.parametrize('when', ['first_attempt', 'wait'])
def test_assistant_stop_prevents_quick_retry(assistant_retry_turn, client, candidate_headers, monkeypatch, when):
    turn = assistant_retry_turn

    def stop():
        response = client.post(f"/v1/sessions/{turn['session_id']}/workspace/assistant/turn/cancel",
            headers=candidate_headers, json={'request_message_id': turn['message_id']})
        assert response.status_code == 200, response.text

    def stop_during_attempt(_kwargs):
        stop()
        return transient(503)

    def stop_during_wait(seconds):
        turn['waits'].append(seconds)
        turn['clock'][0] += seconds
        stop()

    if when == 'wait':
        monkeypatch.setattr('app.providers.litellm_provider.time.sleep', stop_during_wait)
    turn['outcomes'].extend([(0.25, stop_during_attempt if when == 'first_attempt' else transient(503)),
                             (0.25, {'content': reply()['answer']})])
    response = turn['run']()
    assert response.status_code == 201, response.text
    assert response.json()['kind'] == 'cancelled'
    assert len(turn['calls']) == 1
    assert len(turn['waits']) == int(when == 'wait')
    rows, events = turn['receipts']()
    assert rows == []
    assert sum(event['event_type'] == 'assistant_turn_cancelled' for event in events) == 1
    assert not any(event['event_type'] in {'assistant_turn_completed', 'assistant_turn_failed'} for event in events)


def test_assistant_stale_resume_retries_without_repeating_read(assistant_retry_turn):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.core.principal_context import PrincipalContext, with_principal
    from app.core.security import UserContext
    from app.db.session import SessionLocal
    from app.models.events import EventLogModel
    from app.models.workspace import CandidateWorkspaceToolInvocationModel
    from app.services import candidate_workspace_assistant_turn as turns

    class WorkerCrash(BaseException):
        pass

    turn = assistant_retry_turn
    turn['outcomes'].extend([
        (0.25, tool_response('read', {'artifact_id': turn['artifact']['artifact_id']})), (0.25, WorkerCrash()),
    ])
    user = UserContext(role='candidate', user_id='candidate_1', organization_id='tenant_a', org_slug='tenant-a')
    with with_principal(PrincipalContext(tenant_id='tenant_a', user_id='candidate_1', actor_type='candidate_session')):
        with pytest.raises(WorkerCrash):
            turns.run_candidate_workspace_assistant_turn(session_id=UUID(turn['session_id']), user=user,
                request_message_id=turn['message_id'])
    rows, events = turn['receipts']()
    assert len(rows) == 1 and rows[0]['status'] == 'completed'
    assert not any(event['event_type'] in {'assistant_turn_completed', 'assistant_turn_failed'} for event in events)

    stale = datetime.now(timezone.utc) - timedelta(minutes=9)
    with SessionLocal() as db:
        for event in db.scalars(select(EventLogModel).where(EventLogModel.session_id == turn['session_id'])):
            event.occurred_at = stale
        row = db.get(CandidateWorkspaceToolInvocationModel, rows[0]['invocation_id'])
        row.created_at = row.updated_at = row.completed_at = stale
        db.commit()
    turn['calls'].clear()
    turn['outcomes'].extend([(0.25, transient(503)), (0.25, {'content': reply()['answer']})])
    response = turn['run']()
    assert response.status_code == 201, response.text
    assert_retry(turn['calls'], turn['waits'])
    assert turn['calls'][1]['timeout'] == min(turn['calls'][0]['timeout'], 480.0 - 0.25 - turn['waits'][0])
    assert float(turn['calls'][1]['headers']['x-litellm-timeout']) == turn['calls'][1]['timeout']
    assert turn['read_runs'] == [turn['artifact']['artifact_id']]
    resumed_rows, events = turn['receipts']()
    assert len(resumed_rows) == 1 and resumed_rows[0]['invocation_id'] == rows[0]['invocation_id']
    assert sum(event['event_type'] == 'assistant_turn_resume_claimed' for event in events) == 1
    assert sum(event['event_type'] == 'assistant_turn_completed' for event in events) == 1
