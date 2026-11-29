"""Render pilot agent requests at the wire boundary without a model call."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
import json
import hashlib
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import sys
import subprocess
import tempfile
from threading import Lock
from unittest.mock import patch

import yaml

API = Path(__file__).resolve().parents[1]
ROOT = API.parents[1]
if str(API) not in sys.path:
    sys.path.insert(0, str(API))

from scripts.prompt_capture_revision import ArchiveRevisionMissing, code_sha

PACK = ROOT / 'examples/assessments/mint-manifests/ai-fluency-recovery-day-v3'
ACTIVE = ContextVar('dump_agent_request')
SCRATCH_DATABASE = f'aiw_ws22_prompts_{os.getpid()}'


class Captured(BaseException):
    """Stop before response parsing, billing, persistence, or transport."""


class NotReproduced(ValueError):
    """A request needs retained inputs that this export does not contain."""


class CaptureProvider:
    def __init__(self):
        from app.providers.litellm_provider import LiteLLMProvider
        from app.providers.model_catalog import SUPPORTED_MODEL_IDS
        from app.providers.smoke_provider import SmokeProvider

        self.calls = []
        self.live_calls = 0
        self.lock = Lock()
        self.omissions = {}
        self.smoke = SmokeProvider(agent_type='evaluator')
        self.providers = {agent: LiteLLMProvider(agent_type=agent, completion_fn=self.capture,
            available_models=set(SUPPORTED_MODEL_IDS)) for agent in ('assistant', 'evaluator')}
        self.model = self.providers['evaluator'].model

    def forbid_live_call(self, *args, **kwargs):
        self.live_calls += 1
        raise RuntimeError('live_call_forbidden')

    def capture(self, **request):
        # Transport credentials from .env never belong in review artifacts.
        for key in ('api_key', 'api_base', 'base_url', 'headers', 'extra_headers'):
            request.pop(key, None)
        purpose, agent, variant, assembly = ACTIVE.get()
        call = dict(purpose=purpose, agent_type=agent, variant=variant, assembly=assembly,
                    model=request['model'], reasoning_effort=request.get('extra_body', {}).get('reasoning_effort'),
                    messages=request['messages'], tools=request.get('tools'), response_format=request.get('response_format'))
        with self.lock:
            if call not in self.calls:
                self.calls.append(call)
        raise Captured()

    def invoke(self, method, *args, agent='evaluator', variant='initial', assembly, **kwargs):
        provider = self.providers[agent]
        token = ACTIVE.set((kwargs['context'].purpose, agent, variant, assembly))
        try:
            getattr(provider, method)(*args, **kwargs)
        except Captured:
            pass
        else:
            raise RuntimeError('capture_boundary_not_reached')
        finally:
            ACTIVE.reset(token)

    def annotate_segments(self, prompt, *, context, **kwargs):
        repair = '\n# Prior output\n' in prompt
        self.invoke('annotate_segments', prompt, context=context, variant='repair' if repair else 'initial',
            assembly='candidate_capability_manifest + candidate_source_contents → session_segments.annotate_messages → segment_prompt; LiteLLMProvider.annotate_segments')
        output = self.smoke.annotate_segments(prompt, context=context, **kwargs)
        return output if repair else replace(output, content='{}')


@contextmanager
def offline_defaults():
    from app.core.config import get_settings

    environment = {key: value for key, value in os.environ.items() if not key.startswith('AIW_') or key == 'AIW_GIT_SHA'}
    environment.update(AIW_DATABASE_URL='postgresql+psycopg://unused:unused@localhost/unused',
        AIW_SESSION_EXECUTOR_BACKEND='disabled',
        AIW_MODEL_PROVIDER='smoke', AIW_LITELLM_BASE_URL='http://unused.invalid/v1',
        AIW_LITELLM_API_KEY='offline-capture', LITELLM_MODE='PRODUCTION', LITELLM_LOCAL_MODEL_COST_MAP='True')
    previous_logging = logging.root.manager.disable
    with patch.dict(os.environ, environment, clear=True):
        get_settings.cache_clear()
        logging.disable(logging.CRITICAL)
        try:
            yield
        finally:
            get_settings.cache_clear()
            logging.disable(previous_logging)


def read_json(path):
    return json.loads(path.read_text())


@contextmanager
def local_database_only():
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex
    def allowed(address):
        if not isinstance(address, tuple) or address[:2] not in {('localhost', 5433), ('127.0.0.1', 5433)}:
            raise RuntimeError('nonlocal_connection_forbidden')
    def guarded_connect(sock, address):
        allowed(address)
        return connect(sock, address)
    def guarded_connect_ex(sock, address):
        allowed(address)
        return connect_ex(sock, address)
    def database_connect(dialect, record, args, params):
        # libpq opens sockets in C, so the Python socket guard alone is insufficient.
        allowed((params.get('host'), int(params.get('port', 0))))
        if params.get('dbname') not in {'postgres', SCRATCH_DATABASE}:
            raise RuntimeError('database_outside_scratch_forbidden')
    event.listen(Engine, 'do_connect', database_connect)
    try:
        with patch.object(socket.socket, 'connect', guarded_connect), patch.object(socket.socket, 'connect_ex', guarded_connect_ex):
            yield
    finally:
        event.remove(Engine, 'do_connect', database_connect)


def scratch_capture(pack, folder):
    """Run only in a fresh process, before any application database engine is imported."""
    from dotenv import load_dotenv
    from sqlalchemy import create_engine, select, text
    from sqlalchemy.engine import make_url

    load_dotenv(API / '.env', override=False)
    url = make_url(os.environ['AIW_DATABASE_URL'])
    if url.host not in {'localhost', '127.0.0.1'} or url.port != 5433:
        raise ValueError('local_scratch_database_required')
    admin = create_engine(url.set(database='postgres'), isolation_level='AUTOCOMMIT')
    with admin.connect() as db:
        if db.scalar(text('SELECT 1 FROM pg_database WHERE datname=:name'), {'name': SCRATCH_DATABASE}):
            admin.dispose()
            raise RuntimeError('scratch_database_already_exists')
    try:
        from scripts import run_steps_scripted as runner
        runner.configure(init_db=True, database=SCRATCH_DATABASE)
        from app.core.config import get_settings
        # Keep code model defaults after configure loads .env; retain only its local DB credentials.
        database_environment = {key: os.environ[key] for key in ('AIW_DATABASE_URL', 'AIW_DATABASE_OWNER_URL')}
        for key in list(os.environ):
            if key.startswith('AIW_'):
                del os.environ[key]
        os.environ.update(database_environment, AIW_MODEL_PROVIDER='litellm', AIW_SESSION_EXECUTOR_BACKEND='disabled',
            AIW_LITELLM_BASE_URL='http://unused.invalid/v1', AIW_LITELLM_API_KEY='offline-capture',
            AIW_ASSESSMENT_TOKEN_SECRET=secrets.token_hex(32))
        get_settings.cache_clear()
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.router import get_session_for_tenant
        from app.models.jobs import JobRunModel
        from app.models.model_calls import LLMCallRecordModel
        from app.providers import litellm_provider, model_catalog
        from app.schemas.contracts import AssessmentRunPolicy
        from app.schemas.sessions import SessionSubmitRequest
        from app.services import assessment_runs_lifecycle as runs, session_segments
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from app.services.candidate_workspace import workspace_service
        from app.services.candidate_workspace_turn.lifecycle import cancel_candidate_workspace_assistant_turn
        from app.services.workers import touch_worker_heartbeat
        from app.api.v1.endpoints.sessions import submit_session
        from uuid import uuid4

        capture = CaptureProvider()
        unrendered_purposes = set()
        phase = 'turn 1'
        original_invoke = litellm_provider.LiteLLMProvider._invoke
        assembly = ('run_steps_scripted.turn → run_candidate_workspace_assistant_turn → '
            'prepare_assistant_interaction + read_visible_context → LiteLLMProvider.workspace_turn')
        def invoke(provider, prompt, **kwargs):
            context = kwargs.get('context')
            if context is None or context.purpose not in {'candidate_workspace_assistant_turn', 'research_segments'}:
                unrendered_purposes.add(context.purpose if context else None)
                raise RuntimeError('scratch_unrendered_purpose')
            if context.purpose == 'research_segments':
                return original_invoke(provider, prompt, **kwargs)
            variant = 'ASSISTANT_CONTINUE_INSTRUCTION' if len(kwargs.get('messages', [])) > 2 else phase
            token = ACTIVE.set((context.purpose, provider.agent_type, variant, assembly))
            try:
                return original_invoke(provider, prompt, **kwargs)
            finally:
                ACTIVE.reset(token)
        canned = capture.smoke.workspace_turn('').content
        def completion(**kwargs):
            try:
                capture.capture(**kwargs)
            except Captured:
                if ACTIVE.get()[2] == 'ASSISTANT_CONTINUE_INSTRUCTION':
                    raise
            return dict(model=kwargs['model'], choices=[dict(message=dict(role='assistant', content=canned),
                finish_reason='stop' if phase == 'turn 1' else 'length')],
                usage=dict(prompt_tokens=0, completion_tokens=0, total_tokens=0), _hidden_params=dict(response_cost=0))
        catalog = model_catalog.CatalogSnapshot(required_models=model_catalog.required_model_ids(),
            supported_models=model_catalog.SUPPORTED_MODEL_IDS, available_models=frozenset(model_catalog.SUPPORTED_MODEL_IDS),
            resolved_models_by_supported={model: model for model in model_catalog.SUPPORTED_MODEL_IDS},
            missing_required_models=(), defaults_by_agent=model_catalog.DEFAULT_MODEL_BY_AGENT)
        with patch.object(litellm_provider, '_default_completion_fn', completion), \
             patch.object(litellm_provider.LiteLLMProvider, '_invoke', invoke), \
             patch.object(litellm_provider, 'get_model_catalog_snapshot', return_value=catalog), \
             patch.object(model_catalog, 'get_model_catalog_snapshot', return_value=catalog), \
             with_principal(PrincipalContext(runner.TENANT, runner.WORKER, 'dev_bootstrap', ('admin',))):
            ensure_organization(runner.TENANT, slug='ws22-scripted', name='WS22 scripted local experiment')
            family = runner.seed(pack=pack, out=folder)
            run = runs.create_assessment_run(tenant_id=runner.TENANT, title='WS22 scripted ' + runner.ARMS['busy'],
                status_value='active', created_by=runner.WORKER, task_family_id=family.id, attempt_keys=None,
                policy=AssessmentRunPolicy(condition_assignment='fixed', feedback_condition=runner.ARMS['busy']))
            launch_token = str(uuid4())
            runs.create_assessment_participant(tenant_id=runner.TENANT, run_id=run.id,
                participant_label='busy', participant_email='busy@example.test', launch_token=launch_token)
            launch, _ = runs.launch_assessment_session(token=launch_token)
            sid, user = launch.session_id, runner.user_for(launch.candidate_id)
            with runner.candidate_scope(launch.candidate_id):
                session_repository.append_events(sid, [
                    dict(event_type='candidate_preflight_acknowledged', payload=dict(raw_content_opt_in=True, source='ws22_scripted')),
                    dict(event_type='preflight_completed', payload=dict(source='ws22_scripted')),
                    dict(event_type='cowork_tour_terminated', payload=dict(reason='skipped')),
                ], producer='session_ingest')
                runner.open_artifacts(sid, user, sources=True)
                messages = runner.scripts('busy', 1, family.variants[0].prompt, '')
                runner.turn(sid, user, messages[0], folder)
                with get_session_for_tenant(runner.TENANT) as db:
                    row = db.scalars(select(LLMCallRecordModel).where(
                        LLMCallRecordModel.session_id == str(sid))).one()
                    recorded = row.request_params['prompt_messages']
                first = capture.calls[0]['messages']
                assert first == recorded, 'turn_1_prompt_messages_oracle_mismatch'
                oracle_hash = hashlib.sha256(json.dumps(first, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                phase = 'turn 2'
                try:
                    runner.turn(sid, user, messages[1], folder)
                except Captured:
                    if capture.calls[-1]['variant'] != 'ASSISTANT_CONTINUE_INSTRUCTION':
                        raise RuntimeError('scratch_continuation_not_captured') from None
                else:
                    raise RuntimeError('scratch_continuation_not_reached')
                request = workspace_service.list_messages(str(sid))[-1]
                cancel_candidate_workspace_assistant_turn(session_id=sid, user=user, request_message_id=request['message_id'])
                runner.open_artifacts(sid, user, sources=False)
                touch_worker_heartbeat(runner.WORKER)
                submit_session(sid, SessionSubmitRequest(), user)
                job_id = session_segments.enqueue_session_segments(sid, tenant_id=runner.TENANT)
                with get_session_for_tenant(runner.TENANT) as db:
                    job = db.get(JobRunModel, str(job_id))
                    result = session_segments._classify_session_segments(job, provider_factory=lambda: capture)
                assert result['annotated'], 'scratch_segments_not_annotated'
        assert not unrendered_purposes, 'scratch_unrendered_purpose'
        assert capture.live_calls == 0, 'live_calls_recorded'
        return dict(calls=capture.calls, live_calls=capture.live_calls, database_name=SCRATCH_DATABASE,
            oracle=dict(status='passed', prompt_messages_sha256=oracle_hash))
    finally:
        loaded = sys.modules.get('app.db.session')
        if loaded is not None:
            loaded.engine.dispose()
        with admin.connect() as db:
            name = admin.dialect.identifier_preparer.quote(SCRATCH_DATABASE)
            db.execute(text(f'DROP DATABASE IF EXISTS {name} WITH (FORCE)'))
        admin.dispose()


def run_scratch_capture(pack):
    # A separate process prevents already imported test/application engines from being rebound.
    environment = {key: value for key, value in os.environ.items() if not key.startswith('AIW_')}
    environment.update(LITELLM_MODE='PRODUCTION', LITELLM_LOCAL_MODEL_COST_MAP='True')
    with tempfile.TemporaryDirectory(prefix='aiw-prompts-') as staging:
        output = Path(staging) / 'capture.json'
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--capture-scratch', str(pack), str(output)],
            env=environment, capture_output=True, text=True, check=False)
        if result.returncode:
            error = read_json(output)['error'] if output.exists() else 'scratch_process_failed'
            raise NotReproduced(error)
        return read_json(output)


def render_calls(capture):
    from app.providers.llm_call_context import LLMCallContext

    capture.invoke('transcribe_audio', b'', audio_format='wav', agent='assistant',
        context=LLMCallContext(tenant_id='offline-review', purpose='workspace_dictation'),
        variant='AUDIO_TRANSCRIPTION_INSTRUCTION', assembly='LiteLLMProvider.transcribe_audio')


def fenced(text, language='text'):
    fence = '`' * max(3, 1 + max((len(run) for run in re.findall(r'`+', text)), default=0))
    return f'{fence}{language}\n{text}\n{fence}'


def markdown(call):
    system = [row['content'] for row in call['messages'] if row['role'] == 'system']
    user = [row['content'] for row in call['messages'] if row['role'] == 'user']
    parts = [f"# {call['purpose']} — {call['variant']}",
        f"Purpose: {call['purpose']}\n\nAgent type: {call['agent_type']}\n\nModel id: {call['model']}\n\nReasoning effort: {call['reasoning_effort']}",
        '## System message', fenced('\n\n'.join(system)) if system else 'Not sent by the provider.', '## User message']
    for content in user:
        parts.append(fenced(content) if isinstance(content, str) else fenced(json.dumps(content, ensure_ascii=False, indent=2), 'json'))
    if call['variant'] == 'ASSISTANT_CONTINUE_INSTRUCTION':
        parts.extend(['## Assistant message before continuation', fenced(call['messages'][-2]['content'])])
    parts.extend(['## Tools', fenced(json.dumps(call['tools'], ensure_ascii=False, indent=2), 'json') if call['tools'] else 'Not sent.',
                  '## Response format', fenced(json.dumps(call['response_format'], ensure_ascii=False, indent=2), 'json') if call['response_format'] else 'Not sent.'])
    return '\n\n'.join(parts) + '\n'


def dump(*, pack, out):
    if out.exists():
        raise ValueError('output_exists')
    manifest = yaml.safe_load((pack / 'manifest.yaml').read_text())
    if manifest['flow_config']['assistant_persona'] != 'generic_v3':
        raise ValueError('pilot_family_required')
    revision = code_sha(ROOT)
    capture = CaptureProvider()
    required = {'candidate_workspace_assistant_turn', 'research_segments', 'workspace_dictation'}
    from sqlalchemy.engine import Engine
    with patch.object(socket.socket, 'connect', capture.forbid_live_call), \
         patch.object(socket, 'create_connection', capture.forbid_live_call), \
         patch.object(Engine, 'connect', side_effect=RuntimeError('database_forbidden')), \
         patch('app.providers.litellm_provider._default_completion_fn', capture.forbid_live_call):
        render_calls(capture)
    scratch = None
    try:
        scratch = run_scratch_capture(pack)
        capture.calls.extend(scratch['calls'])
        capture.live_calls += scratch['live_calls']
        for call in scratch['calls']:
            capture.omissions.pop(call['purpose'], None)
    except NotReproduced as error:
        for purpose in ('candidate_workspace_assistant_turn', 'research_segments'):
            capture.omissions[purpose] = str(error)
    assert capture.live_calls == 0, 'live_calls_recorded'
    purposes = sorted({call['purpose'] for call in capture.calls})
    if set(purposes) | set(capture.omissions) != required:
        raise ValueError('purpose_coverage_incomplete')
    index = dict(live_calls=capture.live_calls, purpose_count=len(purposes),
        status='not reproduced' if capture.omissions else 'reproduced',
        code_sha=revision, pack_manifest_sha256=hashlib.sha256((pack / 'manifest.yaml').read_bytes()).hexdigest(),
        database_name=scratch['database_name'] if scratch else None, database_dropped=scratch is not None,
        turn_1_oracle=scratch['oracle'] if scratch else None,
        model_policy='Code defaults; tenant policy may override.', pack=str(pack),
        request_aliases={'oral_response_transcription': 'workspace_dictation'},
        sample_notes=[
            'The segment repair branch uses a deliberately invalid smoke response.',
            'Assistant and research use a fresh session launched from the pack in the scratch database.',
            'turn 1 model output canned',
            'Turn 2 returns canned length-limited output and stops at the captured continuation request.',
            'Transcription contains an empty WAV payload; its wire request has no system message or response format.',
        ], purposes={})
    documents = {}
    for purpose in purposes:
        calls = sorted((call for call in capture.calls if call['purpose'] == purpose),
                       key=lambda call: (call['variant'] != 'initial', call['variant']))
        text = '\n'.join(markdown(call) for call in calls)
        filename = purpose + '.md'
        documents[filename] = text
        index['purposes'][purpose] = dict(status='reproduced', file=filename, bytes=len(text.encode()), calls=[dict(
            variant=call['variant'], assembly=call['assembly'], agent_type=call['agent_type'],
            model=call['model'], reasoning_effort=call['reasoning_effort'],
            system_message_present=any(row['role'] == 'system' and row['content'] for row in call['messages']),
            response_format_present=call['response_format'] is not None) for call in calls])
    for purpose, reason in sorted(capture.omissions.items()):
        index['purposes'][purpose] = dict(status='not reproduced', reason=reason)
    documents['index.json'] = json.dumps(index, ensure_ascii=False, indent=2) + '\n'
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f'.{out.name}-', dir=out.parent) as staging:
        staged = Path(staging) / 'complete'
        staged.mkdir(mode=0o700)
        for name, text in documents.items():
            (staged / name).write_text(text)
        staged.rename(out)
    if capture.omissions:
        raise NotReproduced('; '.join(f'{purpose}: {reason}' for purpose, reason in sorted(capture.omissions.items())))
    return index


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pack', type=Path, default=PACK)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        with offline_defaults():
            index = dump(pack=args.pack.expanduser(), out=args.out.expanduser())
    except Exception as error:
        if isinstance(error, (NotReproduced, ArchiveRevisionMissing)):
            print(f'dump failed not_reproduced: {error}')
            return 1
        code = 'missing_input' if isinstance(error, FileNotFoundError) else str(error)
        if not re.fullmatch('[a-z][a-z0-9_]*', code):
            code = 'invalid_input' if isinstance(error, (KeyError, ValueError, StopIteration)) else 'render_error'
        print(f'dump failed {code}')
        return 1
    print(f"{index['purpose_count']} purposes; zero live calls")
    for path in sorted(args.out.expanduser().iterdir()):
        print(f'{path.name} {path.stat().st_size} bytes')
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--capture-scratch':
        logging.disable(logging.CRITICAL)
        try:
            with local_database_only():
                captured = scratch_capture(Path(sys.argv[2]), Path(sys.argv[3]).parent)
        except Exception as error:
            code = str(error)
            if not re.fullmatch('[a-zA-Z][a-zA-Z0-9_]*', code):
                code = type(error).__name__
            Path(sys.argv[3]).write_text(json.dumps(dict(error=code)))
            raise SystemExit(1) from None
        Path(sys.argv[3]).write_text(json.dumps(captured, ensure_ascii=False))
        raise SystemExit(0)
    raise SystemExit(main())
