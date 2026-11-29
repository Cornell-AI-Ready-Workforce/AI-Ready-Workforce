import io
import json
from uuid import UUID
from zipfile import ZipFile

import pytest

from app.repositories.runtime import session_repository
from app.services import feedback_chat, research_exports
from app.services.jobs import _execute_job_with_principal
from helpers import create_candidate_workspace_family
import test_self_reflection
from test_feedback_chat import ChatProvider, chat_context, post, post_and_deliver, reply, reply_job


@pytest.fixture
def single_chat(client, admin_headers, monkeypatch):
    def make(condition='ai_feedback_chat'):
        with monkeypatch.context() as patch:
            patch.setattr(test_self_reflection, 'create_two_attempt_candidate_workspace_family',
                          create_candidate_workspace_family)
            context = chat_context(client, admin_headers, monkeypatch, condition=condition)
        session = session_repository.get_session(UUID(context['session_id']))
        assert session.policy['attempt_role'] == 'single'
        assert session.policy.get('attempt_index') is None
        assert len(session.instrument_snapshot['flow_config']['attempts']) == 1
        return context
    return make


def test_single_chat_opens_sends_flags_and_exports(client, single_chat, monkeypatch):
    context = single_chat()
    session_id = UUID(context['session_id'])
    session = session_repository.get_session(session_id)
    assert feedback_chat.availability(session).available is True
    path = f'/v1/sessions/{session_id}/feedback-chat'
    opened = client.get(path, headers=context['headers'])
    assert opened.status_code == 200, opened.text
    assert opened.json()['candidate_message_limit'] == 40
    quote = next(row['body'] for row in context['record']['feedback_bundle']['messages'] if row['message_id'] == 'c1')
    output = reply()
    output.update(answer=output['answer'] + ' ' + json.dumps(quote), flagged_move_id='del_6', move_ids=['del_6'],
                  review_kind='move_label', evidence_refs=[{'source_id': 'c1', 'exact_span': quote, 'claim_field': 'answer'}])
    monkeypatch.setattr(feedback_chat, 'get_assistant_provider', lambda **_: ChatProvider(output))
    exchange = post_and_deliver(client, context, quote)
    assert exchange['reply']['status'] == 'delivered', exchange
    assert feedback_chat.LABEL_FLAG_ACK in exchange['reply']['text']
    history = client.get(path, headers=context['headers'])
    assert history.status_code == 200, history.text
    assert [row['role'] for row in history.json()['messages']] == ['candidate', 'assistant']
    events = session_repository.list_events(session_id)
    assert any(row['event_type'] == 'feedback_chat_label_flagged' for row in events)
    for kind in ('raw', 'derived'):
        if kind == 'raw':
            with research_exports.build_raw_research_export(run_id=UUID(context['run_id']), tenant_id='tenant_a') as body:
                data = body.read()
        else:
            data = research_exports.build_derived_research_export(run_id=UUID(context['run_id']), tenant_id='tenant_a')
        with ZipFile(io.BytesIO(data)) as archive:
            assert json.loads(archive.read('manifest.json'))['export_schema_version'] == '1.11'
            messages = [json.loads(line) for line in archive.read('records/feedback_chat_messages.jsonl').splitlines()]
            assert [row['session_id'] for row in messages] == [str(session_id), str(session_id)]
            assert {row['role'] for row in messages} == {'candidate', 'assistant'}


def test_single_terminal_reaction_closes_chat_and_pending_reply(client, single_chat):
    context = single_chat()
    session_id = UUID(context['session_id'])
    path = f'/v1/sessions/{session_id}/feedback-chat'
    opened = client.get(path, headers=context['headers'])
    assert opened.status_code == 200, opened.text
    pending = post(client, context, str(session_id))
    assert pending.status_code == 202, pending.text
    job = reply_job(context, pending.json()['reply']['id'])
    reaction = client.post(f'/v1/assessment-sessions/{session_id}/feedback-reaction',
                          headers=context['headers'], json={'usefulness': 'very'})
    assert reaction.status_code == 201, reaction.text
    assert feedback_chat.availability(session_repository.get_session(session_id)).available is False
    for response in (client.get(path, headers=context['headers']), post(client, context, str(session_id))):
        assert response.status_code == 409, response.text
        assert response.json()['error_code'] == 'feedback_chat_closed'
    _execute_job_with_principal(job)
    transcript = feedback_chat.read_chat_transcript(session_id=session_id, tenant_id='tenant_a')
    assert transcript.available is False
    assert transcript.messages[-1].status == 'failed'
    kinds = [row['event_type'] for row in session_repository.list_events(session_id)]
    assert kinds.index('feedback_reaction_submitted') < kinds.index('feedback_chat_closed')
    assert 'feedback_chat_reply_delivered' not in kinds


def test_single_terminal_reaction_and_chat_closure_are_atomic(client, single_chat, monkeypatch):
    context = single_chat()
    session_id = UUID(context['session_id'])
    def fail(*args, **kwargs):
        raise RuntimeError('close_failed')
    monkeypatch.setattr(feedback_chat, 'close_chat', fail)
    with pytest.raises(RuntimeError, match='close_failed'):
        client.post(f'/v1/assessment-sessions/{session_id}/feedback-reaction',
                    headers=context['headers'], json={'usefulness': 'very'})
    assert not any(row['event_type'] == 'feedback_reaction_submitted'
                   for row in session_repository.list_events(session_id))


def test_single_chat_keeps_forty_message_limit(client, single_chat, monkeypatch):
    context = single_chat()
    monkeypatch.setattr(feedback_chat, 'get_assistant_provider', lambda **_: ChatProvider(reply()))
    for index in range(40):
        assert post_and_deliver(client, context, str(index))['reply']['status'] == 'delivered'
    refused = post(client, context, str(40))
    assert refused.status_code == 409, refused.text
    assert refused.json()['error_code'] == 'feedback_chat_turn_limit'
    history = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context['headers'])
    assert history.status_code == 200, history.text
    assert history.json()['candidate_message_count'] == history.json()['candidate_message_limit'] == 40


def test_single_without_chat_arm_is_refused(client, single_chat):
    context = single_chat('ai_feedback')
    assert feedback_chat.availability(session_repository.get_session(UUID(context['session_id']))) is None
    for response in (client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context['headers']),
                     post(client, context, context['session_id'])):
        assert response.status_code == 409, response.text
        assert response.json()['error_code'] == 'feedback_chat_not_in_arm'


@pytest.mark.parametrize('single', [False, True])
def test_chat_first_prompt_matches_task_count(client, admin_headers, monkeypatch, single_chat, single):
    context = single_chat() if single else chat_context(client, admin_headers, monkeypatch)
    response = client.get(f"/v1/sessions/{context['session_id']}/feedback-chat", headers=context['headers'])
    assert response.status_code == 200, response.text
    assert response.json()['suggestion_chips'][0] == (
        'What can I do better next time I work with AI?' if single else
        'What can I try to score better next time?')
    assert response.json()['suggestion_chips'][1:] == list(feedback_chat.SUGGESTION_CHIPS[1:])
