"""L241 quick retry through the real LiteLLM and OpenAI SDK stack against a loopback gateway."""
import json
from uuid import uuid4
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest
from litellm import RateLimitError, ServiceUnavailableError, Timeout, InternalServerError, BadGatewayError

from app.providers.litellm_provider import LiteLLMProvider, _default_completion_fn
from app.providers.llm_call_context import LLMCallContext
from app.providers.model_catalog import SUPPORTED_MODEL_IDS


@pytest.fixture
def real_stack_gateway(client, monkeypatch):
    from app.core.config import get_settings
    outcomes, requests, headers, waits = [], [], [], []
    stopped = Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            headers.append(dict(self.headers.items()))
            status = outcomes.pop(0)
            if status == 'client_timeout':
                stopped.wait()
                return
            if status == 'connection':
                self.connection.close()
                return
            body = (dict(id='test', object='chat.completion', created=0, model='test',
                choices=[dict(index=0, message=dict(role='assistant', content='{}'), finish_reason='stop')],
                usage=dict(prompt_tokens=1, completion_tokens=1, total_tokens=2)) if status == 200 else
                {'error': {'message': 'PRIVATE', 'type': 'api_error'}})
            encoded = json.dumps(body).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(encoded)))
            self.send_header('x-litellm-call-id', self.headers['x-litellm-call-id'])
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever)
    thread.start()
    settings = get_settings()
    monkeypatch.setattr(settings, 'litellm_base_url', f'http://127.0.0.1:{server.server_port}/{uuid4().hex}/v1')
    monkeypatch.setattr(settings, 'litellm_api_key', 'sk-test')
    monkeypatch.setattr('app.providers.litellm_provider.time.sleep', waits.append)
    provider = LiteLLMProvider(agent_type='assistant', available_models=set(SUPPORTED_MODEL_IDS),
                              completion_fn=_default_completion_fn, max_retries=0)

    def invoke():
        from app.providers.contracts import QuickRetryPolicy
        return provider.evaluate_structured('fixture', context=LLMCallContext(tenant_id='tenant_a', purpose='feedback_assistant_chat'),
            response_schema={'type': 'object', 'properties': {}}, request_timeout_seconds=0.3,
            retry_policy=QuickRetryPolicy(remaining_seconds=lambda: 30.0))

    try:
        yield outcomes, requests, headers, waits, invoke
    finally:
        stopped.set()
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize('fault,error', [(429, RateLimitError), (500, InternalServerError), (502, BadGatewayError),
    (503, ServiceUnavailableError), (504, Timeout), ('connection', InternalServerError)])
def test_real_stack_quick_retry_mapping_and_timeout_cap(real_stack_gateway, caplog, fault, error):
    outcomes, requests, headers, waits, invoke = real_stack_gateway
    outcomes.extend([fault, 200])
    with caplog.at_level('INFO', logger='aiw.llm'):
        assert invoke().content == '{}'
    assert len(requests) == 2 and requests[0] == requests[1]
    assert len(waits) == 1 and 1.0 <= waits[0] <= 2.0
    ids = [header['x-litellm-call-id'] for header in headers]
    assert ids[0].rsplit('.', 1)[0] == ids[1].rsplit('.', 1)[0]
    assert ids[0].endswith('.1') and ids[1].endswith('.2')
    assert len({header['x-litellm-trace-id'] for header in headers}) == 1
    assert all(float(header['x-litellm-timeout']) == 0.3 for header in headers)
    assert all(header['x-litellm-num-retries'] == '0' for header in headers)
    retries = [json.loads(record.getMessage()) for record in caplog.records if record.name == 'aiw.llm'
               and json.loads(record.getMessage())['event'] == 'llm_call_retry']
    assert len(retries) == 1 and retries[0]['error'] == error.__name__
    assert retries[0]['error_code'] == (500 if fault == 'connection' else fault)
    assert retries[0]['elapsed_ms'] < 60_000
    assert 'PRIVATE' not in caplog.text


def test_real_stack_gateway_timeout_retries_but_client_timeout_does_not(real_stack_gateway, caplog):
    outcomes, requests, headers, waits, invoke = real_stack_gateway
    # Distinguish a fast HTTP 504 from a client timeout through the same SDK mapping.
    outcomes.extend([504, 200, 'client_timeout'])
    with caplog.at_level('INFO', logger='aiw.llm'):
        assert invoke().content == '{}'
        assert len(requests) == 2 and len(waits) == 1
        with pytest.raises(Timeout) as caught:
            invoke()
    assert caught.value.status_code != 504
    assert len(requests) == 3 and len(waits) == 1
    assert all(float(header['x-litellm-timeout']) == 0.3 for header in headers)
    failures = [json.loads(record.getMessage()) for record in caplog.records if record.name == 'aiw.llm'
                and json.loads(record.getMessage())['event'] == 'llm_call_failed']
    assert failures[-1]['attempts'] == 1
    assert failures[-1]['elapsed_ms'] >= 250
    assert 'PRIVATE' not in caplog.text
