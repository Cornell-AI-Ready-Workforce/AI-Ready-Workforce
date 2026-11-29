import json
from dataclasses import replace

from sqlalchemy import select
from test_steps_stream_support import HEAD, CONTEXT, Route, body, event, stream
from helpers import create_frozen_session

from app.db.llm_call_records import read_raw_response_body_for_replay, usage_by_agent_for_session
from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.services import steps_scoring, steps_stream
from app.services.platform_operator_exports import read_tenant_candidate_data
from app.services.research_exports import _raw_records
from scripts.rescore_export import read_rows


def test_duplicate_fingerprints_survive_accounting_replay_exports_research_and_usage(client, tmp_path):
    session = create_frozen_session(candidate_id='synthetic-actor', final_response='synthetic-output')
    sid = str(session.id)
    context = replace(CONTEXT, session_id=sid)
    gap = steps_stream.CARD_GAP_LIMIT_SECONDS
    route = Route([(0, HEAD), (0, event({'reasoning_content': 'synthetic-private-reasoning'})), (gap + 1, b'')],
                  [(0, HEAD), (0, event({'reasoning_content': 'synthetic-private-reasoning'})), (gap + 1, b'')],
                  [(0, HEAD), (1, stream())])
    transport = route.transport()
    transport.send(body('feedback_assistant_cards'))
    steps_scoring._record_calls(context, transport, 'medium', [])
    with SessionLocal() as db:
        calls = list(db.scalars(select(LLMCallRecordModel).where(LLMCallRecordModel.session_id == sid)
                              .order_by(LLMCallRecordModel.created_at)))
        raw = _raw_records(db, tenant_id='tenant_a', session_ids=[sid])['llm_calls']
    assert len(calls) == len(raw) == 3
    assert [row.request_fingerprint for row in calls] == ['synthetic-nonce'] * 3
    assert [row.prompt_tokens for row in calls] == [None, None, 12]
    assert [row.completion_tokens for row in calls] == [None, None, 7]
    assert len({row.id for row in calls}) == len({row.gateway_call_id for row in calls}) == 3
    assert [read_raw_response_body_for_replay(tenant_id='tenant_a', record_id=row.id) for row in calls] == ['', '', '']
    files = read_tenant_candidate_data('tenant_a')
    exported = [json.loads(line) for line in files['tables/llm_call_records.jsonl'].splitlines()]
    assert {row['id'] for row in exported} == {row.id for row in calls}
    assert [row['request_fingerprint'] for row in raw] == ['synthetic-nonce'] * 3
    (tmp_path / 'llm_calls.jsonl').write_text('\n'.join(json.dumps(row) for row in raw))
    assert {row['id'] for row in read_rows(tmp_path, 'llm_calls')} == {row.id for row in calls}
    bucket, = usage_by_agent_for_session(tenant_id='tenant_a', session_id=sid)
    assert (bucket.total_calls, bucket.prompt_tokens, bucket.completion_tokens, bucket.total_tokens) == (3, 12, 7, 19)
    assert 'synthetic-private-reasoning' not in repr(raw) + repr(exported)
