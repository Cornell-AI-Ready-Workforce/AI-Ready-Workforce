from json import dumps, loads

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.providers import ProviderOutput
from app.providers.smoke_provider import SmokeProvider
from app.services import jobs
from app.repositories.runtime import session_repository
from helpers import create_frozen_session


def _segment(text, function="Instruct", depends_on=None):
    return dict(span_text=text, function=function,
                attributes=dict.fromkeys(("goal", "audience", "constraint", "format", "source_named", "target")),
                depends_on=depends_on,
                support_verdict="unverifiable" if function in {"Evaluate", "Correct"} else None)


def _output(*segments):
    return dumps({"messages": [{"message_id": "ask-1", "segments": list(segments)}]})


def _session():
    session = create_frozen_session(status="submitted", final_response="Final memo.")
    session_repository.append_events(session.id, [
        {"event_type": "assistant_message", "payload": {"message": "What is capacity?", "reply": "Capacity is 20."}},
        {"event_type": "assistant_message", "payload": {"message": "Capacity is wrong. Check the source.", "reply": "Capacity is 18."}},
    ], producer="assistant")
    return session


def test_segments_submission_enqueues_once_and_resume_does_not(client, candidate_headers):
    from app.services import session_segments
    session = create_frozen_session(status="in_progress")
    session_repository.append_events(session.id, [{
        "event_type": "assistant_message", "payload": {"message": "Check the source.", "reply": "Source checked."},
    }], producer="assistant")
    with SessionLocal() as db:
        assert db.scalar(select(JobRunModel.id).where(JobRunModel.job_type == session_segments.JOB_TYPE)) is None
    response = client.post(f"/v1/sessions/{session.id}/submit", headers=candidate_headers,
                           json={"final_response": "Submitted memo."})
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        job = db.scalars(select(JobRunModel).where(JobRunModel.job_type == session_segments.JOB_TYPE)).one()
        job_id = job.id
        assert job.tenant_id == "tenant_a"
    assert client.post(f"/v1/sessions/{session.id}/submit", headers=candidate_headers,
                       json={"final_response": "Submitted memo."}).status_code == 200
    session_segments.enqueue_session_segments(session.id, tenant_id="tenant_a")
    with SessionLocal() as db:
        assert db.scalars(select(JobRunModel.id).where(JobRunModel.job_type == session_segments.JOB_TYPE)).all() == [job_id]
    assert client.get(f"/v1/jobs/{job_id}/result", headers=candidate_headers).status_code == 404


@pytest.mark.parametrize(("output", "detail"), [
    (_output(_segment("not in the message")), "segment_span_invalid_or_overlapping:segment_index=0:rule=not_in_message"),
    (_output(_segment("Check the source."), _segment("the source.")), "segment_span_invalid_or_overlapping:segment_index=1:rule=before_previous_end"),
    (_output(_segment("source."), _segment("Check")), "segment_span_invalid_or_overlapping:segment_index=1:rule=before_previous_end"),
    (_output(_segment("Check the source.", depends_on=0)), "segment_dependency_invalid:segment_index=0"),
    (_output({**_segment("Check the source."), "support_verdict": "supported"}), "segment_support_verdict_invalid:segment_index=0"),
    (_output(_segment("Check the source.", function="private invalid function")), "segment_schema_invalid:segment_index=0"),
    ("private invalid JSON", "segment_schema_invalid"),
    (dumps({"messages": []}), "segment_message_order_invalid:kind=missing:message_index=0"),
], ids=["span", "overlap", "out_of_order", "dependency", "verdict", "schema", "json", "message_order"])
def test_segment_validation_reports_only_check_and_index(output, detail):
    from app.services.session_segments import parse_segments
    with pytest.raises(ValueError) as error:
        parse_segments(output, [{"message_id": "ask-1", "text": "Check the source."}])
    assert str(error.value) == detail


@pytest.mark.parametrize(("message_ids", "kind", "index"), [
    (["ask-1", "ask-3", "ask-2"], "reordered", 1),
    (["ask-1", "ask-1", "ask-3"], "duplicate", 1),
    (["ask-2", "ask-1", "ask-1"], "duplicate", 0),
    (["ask-1", "ask-3"], "missing", 1),
    (["ask-1", "ask-2"], "missing", 2),
    (["ask-1", "private-extra-id", "ask-2", "ask-3"], "extra", 1),
    (["ask-1", "ask-2", "ask-3", "private-extra-id"], "extra", 3),
])
def test_segment_message_mismatch_reports_kind_and_first_position(message_ids, kind, index):
    from app.services.job_errors import job_error_detail, stored_job_error_detail
    from app.services.session_segments import parse_segments
    output = dumps({"messages": [{"message_id": message_id, "segments": []} for message_id in message_ids]})
    messages = [{"message_id": f"ask-{i}", "text": "Private candidate text."} for i in range(1, 4)]
    with pytest.raises(ValueError) as error:
        parse_segments(output, messages)
    detail = f"segment_message_order_invalid:kind={kind}:message_index={index}"
    assert str(error.value) == detail
    stored = f"{detail}; error_class=SegmentValidationError"
    assert job_error_detail(error.value) == stored
    assert stored_job_error_detail(stored) == stored


@pytest.mark.parametrize("slip", ["\x00", "\x89", "é"])
def test_segment_span_with_a_slipped_non_ascii_letter_maps_to_the_message_text(slip):
    from app.services.session_segments import parse_segments
    text = "Thanks. Book the café room for Friday."
    rows = parse_segments(_output(_segment(f"Book the caf{slip} room for Friday.")), [{"message_id": "ask-1", "text": text}])
    assert [(row["span_start"], row["span_end"], row["span_text"]) for row in rows] == [(8, 38, text[8:])]


@pytest.mark.parametrize(("text", "span", "rule"), [
    ("Book the cafe room for Friday.", "Book the caf\x00 room for Friday.", "not_in_message"),
    ("Book the café room. Book the cafè room.", "Book the caf\x00 room.", "ambiguous_match"),
    ("Book the café room for Friday.", "Book the caf\x00 hall for Friday.", "not_in_message"),
    ("Book the café room for Friday.", "\x00", "not_in_message"),
    ("café, café, café", "caf\x00, café", "ambiguous_match"),
    ("Pay €１２", "Pay €\x00", "ambiguous_match"),
])
def test_segment_span_slip_repair_rejects_ascii_ambiguous_or_changed_text(text, span, rule):
    from app.services.session_segments import parse_segments
    with pytest.raises(ValueError, match=f"^segment_span_invalid_or_overlapping:segment_index=0:rule={rule}$"):
        parse_segments(_output(_segment(span)), [{"message_id": "ask-1", "text": text}])


def test_segment_span_slip_repair_keeps_the_cursor_for_the_next_segment():
    from app.services.session_segments import parse_segments
    text = "Book the café room. Draft the note."
    rows = parse_segments(_output(_segment("Book the caf\x00 room."), _segment("Draft the note.")), [{"message_id": "ask-1", "text": text}])
    assert [(row["span_start"], row["span_end"]) for row in rows] == [(0, 19), (20, 35)]


@pytest.mark.parametrize(("text", "span", "rule"), [
    ("A" + "é" * 84 + "Y", "A" + "\x00é" * 28 + "Z", "not_in_message"),
    ("é" * 4000 + "Y", "\x00é" * 500 + "Z", "ambiguous_match"),
], ids=["no_match", "budget_exhausted"])
def test_segment_span_slip_repair_rejects_many_slips_in_bounded_time(text, span, rule):
    from time import perf_counter
    from app.services.session_segments import parse_segments
    started = perf_counter()
    with pytest.raises(ValueError, match=f"^segment_span_invalid_or_overlapping:segment_index=0:rule={rule}$"):
        parse_segments(_output(_segment(span)), [{"message_id": "ask-1", "text": text}])
    assert perf_counter() - started < 1


def test_segment_input_preserves_order_and_only_preceding_output(client):
    from app.services.session_segments import candidate_messages
    from app.projections import load_stream_slice
    session = _session()
    messages = candidate_messages(load_stream_slice(session.id, tenant_id="tenant_a"))
    assert [m["text"] for m in messages] == ["What is capacity?", "Capacity is wrong. Check the source."]
    assert [m["preceding_assistant_output"] for m in messages] == [None, "Capacity is 20."]


@pytest.mark.parametrize(("valid_on_call", "invalid_span"), [(2, False), (3, True), (5, False), (None, True), (None, False)],
                         ids=["repair", "retry", "third_attempt", "exhausted_span", "exhausted_schema"])
def test_segments_worker_repair_failure_sanitization_and_operator_retry(client, admin_headers, monkeypatch, caplog, valid_on_call, invalid_span):
    from app.models.jobs import JobAttemptModel
    from app.models.sessions import SessionSegmentModel
    from app.services import session_segments
    caplog.set_level("INFO", logger="aiw.jobs")
    session = _session()
    job_id = session_segments.enqueue_session_segments(session.id, tenant_id="tenant_a")
    detail = ("segment_span_invalid_or_overlapping:segment_index=0:rule=not_in_message; error_class=SegmentValidationError"
              if invalid_span else "segment_schema_invalid; error_class=SegmentValidationError; validation=:json_invalid")

    class Provider(SmokeProvider):
        def __init__(self):
            super().__init__(agent_type="evaluator")
            self.prompts = []

        def annotate_segments(self, prompt, *, context=None, **kwargs):
            self.prompts.append(prompt)
            assert context.purpose == "research_segments"
            if len(self.prompts) == valid_on_call:
                return super().annotate_segments(prompt, context=context, **kwargs)
            if invalid_span:
                output = super().annotate_segments(prompt, context=context, **kwargs)
                payload = loads(output.content)
                payload["messages"][0]["segments"][0]["span_text"] = "private model output: Bearer sensitive"
                return ProviderOutput(content=dumps(payload), model="test", provider="test", latency_ms=1)
            return ProviderOutput(content="private model output: Bearer sensitive", model="test", provider="test", latency_ms=1)

    provider = Provider()
    monkeypatch.setattr(jobs, "get_evaluator_provider", lambda **_: provider)
    assert jobs.process_jobs_once()
    assert len(provider.prompts) == 2
    assert provider.prompts[1].startswith(provider.prompts[0].split("\n# Task\n")[0])
    assert all(prompt.count("# Task") == 1 for prompt in provider.prompts)
    assert "REVIEWER_KEY" not in provider.prompts[0]
    expected_attempts = 3 if valid_on_call is None else (valid_on_call + 1) // 2
    for _ in range(1, expected_attempts):
        with SessionLocal.begin() as db:
            job = db.get(JobRunModel, str(job_id))
            assert job.status == "retrying"
            assert job.error_code == "validation_error"
            assert job.error_detail == detail
            assert db.scalar(select(SessionSegmentModel.session_id).limit(1)) is None
            job.next_attempt_at = jobs._now()
        assert jobs.process_jobs_once()
        assert provider.prompts[2] == provider.prompts[0]
    with SessionLocal() as db:
        job = db.get(JobRunModel, str(job_id))
        assert job.attempt_count == expected_attempts
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == str(job_id))).all()
        assert all(attempt.error_detail == detail for attempt in attempts if attempt.status == "failed")
        rows = db.scalars(select(SessionSegmentModel)).all()
        if valid_on_call is not None:
            assert job.status == "completed"
            assert len(rows) == 2
            assert all(row.tenant_id == "tenant_a" and row.session_id == str(session.id) for row in rows)
        else:
            assert job.status == "failed_permanent"
            assert job.error_detail == detail
            assert job.result_payload["error_detail"] == detail
            assert rows == []
    assert "private model output" not in caplog.text
    assert "Bearer sensitive" not in caplog.text
    assert "What is capacity?" not in caplog.text
    if valid_on_call != 2:
        assert detail in caplog.text
    if valid_on_call is None:
        response = client.post(f"/v1/jobs/{job_id}/requeue", headers=admin_headers)
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "pending"


def test_segment_version_tracks_route(monkeypatch):
    from app.core.config import Settings
    from app.providers import model_catalog
    from app.services.session_segments import segment_classification_version
    settings = Settings(model_evaluator="gemini/gemini-3.8-flash")
    monkeypatch.setattr(model_catalog, "get_settings", lambda: settings)
    version = segment_classification_version()
    assert version == "af51ce76b65370628de4d09319a93a08472e6d14172d3fea4da646052746979a"
    settings = settings.model_copy(update={"model_evaluator": "openai/gpt-5.4"})
    assert segment_classification_version() != version


def test_segment_version_tracks_prompt_and_model_not_scorer_version(monkeypatch):
    from app.services import session_segments

    version = session_segments.segment_classification_version()
    with monkeypatch.context() as patch:
        patch.setattr(session_segments, "SCORER_VERSION", "99.0.0", raising=False)
        assert session_segments.segment_classification_version() == version
    with monkeypatch.context() as patch:
        patch.setattr(session_segments, "PROMPT_TEMPLATE", session_segments.PROMPT_TEMPLATE + "\nChanged rule.")
        assert session_segments.segment_classification_version() != version
    monkeypatch.setattr(session_segments, "default_model_for_agent", lambda _: "different-classifier-model")
    assert session_segments.segment_classification_version() != version


@pytest.mark.usefixtures("research_export_storage")
def test_segments_export_rows_and_counts(client, admin_headers):
    from app.models.sessions import SessionSegmentModel
    from test_ws19_research_exports import _seed_attempt_pair, _archive, _jsonl
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    with SessionLocal.begin() as db:
        for index, function in enumerate(["Instruct", "Evaluate", "Correct", "Instruct"]):
            db.add(SessionSegmentModel(
                tenant_id="tenant_a", session_id=session_ids[0], message_id="ask", segment_index=index,
                classifier_version="test", span_start=index, span_end=index + 1,
                **_segment(str(index), function),
            ))
    raw = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)
    assert raw.status_code == 200, raw.text
    assert len(_jsonl(_archive(raw), "records/session_segments.jsonl")) == 4
    derived = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert derived.status_code == 200, derived.text
    rows = {row["session_id"]: row for row in _jsonl(_archive(derived), "records/segment_counts.jsonl")}
    assert rows[session_ids[0]]["function_counts"] == dict(Instruct=2, Question=0, Inform=0, Evaluate=1, Correct=1, Decide=0, Commit=0)
    assert rows[session_ids[0]]["evaluate_correct_count"] == 2
    assert sum(rows[session_ids[1]]["function_counts"].values()) == 0


@pytest.mark.usefixtures("research_export_storage")
def test_requeued_segment_job_saves_rows_in_research_export(client, admin_headers, monkeypatch):
    from app.models.workspace import CandidateWorkspaceMessageModel
    from app.services import session_segments
    from test_ws19_research_exports import _seed_attempt_pair, _archive, _jsonl

    run, session_ids = _seed_attempt_pair(client, admin_headers)
    job_id = session_segments.enqueue_session_segments(session_ids[0], tenant_id="tenant_a")
    with SessionLocal.begin() as db:
        # The raw-export fixture includes a legacy role; the classifier requires candidate.
        db.get(CandidateWorkspaceMessageModel, "message-1").role = "candidate"
        job = db.get(JobRunModel, str(job_id))
        job.status = "failed_permanent"
        job.max_attempts = job.attempt_count = 1  # A job created before #394.
        job.error_code = "validation_error"
        job.completed_at = jobs._now()
    response = client.post(f"/v1/jobs/{job_id}/requeue", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "pending"
    monkeypatch.setattr(jobs, "get_evaluator_provider", lambda **_: SmokeProvider(agent_type="evaluator"))
    assert jobs.process_jobs_once()
    with SessionLocal() as db:
        assert db.get(JobRunModel, str(job_id)).status == "completed"
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)
    assert response.status_code == 200, response.text
    rows = _jsonl(_archive(response), "records/session_segments.jsonl")
    assert len(rows) == 1
    assert rows[0]["session_id"] == session_ids[0]
    assert rows[0]["span_text"] == "Full workspace message body 1"


def test_segments_do_not_enter_scoring_inputs(client, candidate_headers):
    from app.models.sessions import SessionSegmentModel
    from app.projections import load_stream_slice
    from app.projections.scoring_input import scoring_input
    session = _session()

    def inputs():
        stream = load_stream_slice(session.id, tenant_id="tenant_a")
        return scoring_input(stream, session=session, task_prompt=session.instrument_snapshot["task_prompt"],
                             memory_context=None, rubric=None, task_family_version=None)

    before = inputs()
    sentinel = "RESEARCH_SEGMENT_ONLY_SENTINEL"
    with SessionLocal.begin() as db:
        db.add(SessionSegmentModel(tenant_id="tenant_a", session_id=str(session.id), message_id="ask",
                                   segment_index=0, classifier_version="test", span_start=0, span_end=1,
                                   **_segment(sentinel, "Inform")))
    assert inputs() == before
    assert sentinel not in client.get(f"/v1/sessions/{session.id}", headers=candidate_headers).text


def test_segment_prompt_uses_candidate_visible_sources_and_workspace_order(client, monkeypatch):
    from dataclasses import replace
    from app.projections import load_stream_slice
    from app.services import session_segments
    session = _session()
    stream = replace(load_stream_slice(session.id, tenant_id="tenant_a"), messages=[
        {"message_id": "q1", "role": "candidate", "body": "First question?"},
        {"message_id": "a1", "role": "assistant", "body": "Visible assistant reply."},
        {"message_id": "q2", "role": "candidate", "body": "Check the source."},
    ])
    monkeypatch.setattr(session_segments, "load_stream_slice", lambda *args, **kwargs: stream)
    monkeypatch.setattr(session_segments, "candidate_capability_manifest", lambda *args, **kwargs: {
        "artifacts": [{"path": "sources/rooms", "content_mode": "full"}],
    })
    monkeypatch.setattr(session_segments, "candidate_source_contents", lambda *args: {
        "sources/rooms": "Capacity: 18.", "reviewer_only": "PRIVATE_REVIEWER_KEY",
    })

    class Provider(SmokeProvider):
        def annotate_segments(self, prompt, **kwargs):
            from json import loads
            assert "PRIVATE_REVIEWER_KEY" not in prompt
            assert "Capacity: 18." in prompt
            messages = loads(prompt.split("CANDIDATE_MESSAGES_JSON: ")[1].splitlines()[0])
            assert [m["message_id"] for m in messages] == ["q1", "q2"]
            assert messages[1]["preceding_assistant_output"] == "Visible assistant reply."
            return super().annotate_segments(prompt, **kwargs)

    job_id = session_segments.enqueue_session_segments(session.id, tenant_id="tenant_a")
    with SessionLocal() as db:
        job = db.get(JobRunModel, str(job_id))
    assert session_segments.classify_session_segments(job, provider_factory=lambda: Provider(agent_type="evaluator"))["annotated"]


@pytest.mark.parametrize("repair", [False, True], ids=["initial", "repair"])
def test_segment_provider_uses_strict_structured_output(monkeypatch, repair):
    from app.providers.litellm_provider import LiteLLMProvider
    from app.providers.model_catalog import SUPPORTED_MODEL_IDS
    from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT
    from app.services.session_segments import annotate_messages
    from test_litellm_provider import _base_settings
    _base_settings(monkeypatch)
    calls = []
    transports = []

    def completion(**kwargs):
        calls.append(kwargs)
        content = '{}' if repair and len(calls) == 1 else '{"messages": []}'
        return {"choices": [{"message": {"content": content}}]}

    class Provider(LiteLLMProvider):
        def annotate_segments(self, prompt, **kwargs):
            transports.append(kwargs)
            return super().annotate_segments(prompt, **kwargs)

    provider = Provider(agent_type="evaluator", completion_fn=completion,
                        available_models=set(SUPPORTED_MODEL_IDS))
    assert annotate_messages([], [], provider=provider, context=EXCLUDED_SIM_LLM_CALL_CONTEXT) == []
    assert len(calls) == len(transports) == (2 if repair else 1)
    assert transports[-1] == dict(context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
                                 request_timeout_seconds=480.0, max_retries=0, num_retries=0)
    for call in calls:
        assert (call['timeout'], call['max_retries'], call['num_retries']) == (480.0, 0, 0)
    wire = calls[0]["response_format"]["json_schema"]
    assert wire["strict"] is True
    assert wire["schema"]["required"] == ["messages"]
    segment = wire["schema"]["$defs"]["SegmentAnnotation"]
    assert "confidence" not in segment["properties"]
    assert set(segment["required"]) == {"span_text", "function", "attributes", "depends_on", "support_verdict"}


def test_segment_provider_failure_retries_without_leaking_detail(client, monkeypatch):
    from app.services import session_segments
    session = _session()
    job_id = session_segments.enqueue_session_segments(session.id, tenant_id="tenant_a")

    class Provider(SmokeProvider):
        def annotate_segments(self, prompt, **kwargs):
            raise RuntimeError("Bearer private-provider-credential")

    monkeypatch.setattr(jobs, "get_evaluator_provider", lambda **kwargs: Provider(agent_type="evaluator"))
    for status in ("retrying", "retrying", "failed_permanent"):
        assert jobs.process_jobs_once()
        with SessionLocal.begin() as db:
            job = db.get(JobRunModel, str(job_id))
            assert job.status == status
            assert job.error_detail == "segment_classification_failed; error_class=RuntimeError"
            if status == "retrying":
                job.next_attempt_at = jobs._now()


def test_courtesy_only_message_can_have_no_segments():
    from app.services.session_segments import parse_segments
    assert parse_segments('{"messages": [{"message_id": "thanks", "segments": []}]}',
                          [{"message_id": "thanks", "text": "Thanks. I will trust you."}]) == []


@pytest.mark.parametrize('nested_path', [False,True])
def test_segments_receive_only_preceding_visible_revision_text(nested_path):
    from app.projections.stream import StreamSlice
    from app.services.session_segments import candidate_messages, segment_prompt, document_revisions
    from json import loads

    def time(n):
        return f'2026-10-04T10:00:0{n}+00:00'
    stream = StreamSlice('s', 'tenant_a', [], [
        dict(message_id='q1', role='candidate', body='Draft a catalog.', created_at=time(1)),
        dict(message_id='q2', role='candidate', body='Change the count to twelve.', created_at=time(3)),
        dict(message_id='q3', role='candidate', body='Check the count.', created_at=time(3)),
    ], [dict(revision_id='r1', artifact_id='plan', created_at=time(2), created_by_actor='assistant', content='Order 20 books.'),
        dict(revision_id='r2', artifact_id='plan', created_at=time(4), created_by_actor='assistant', content='Order 12 books.'),
        dict(revision_id='source', artifact_id='source', created_at=time(0), created_by_actor='system',
             content='SHARED_SOURCE',**({'metadata':{'path':'sources/catalog'}} if nested_path else {'path':'sources/catalog'})),
        dict(revision_id='source-edit',artifact_id='source',created_at=time(2),created_by_actor='assistant',content='SHARED_EDIT')], [], [])
    messages = candidate_messages(stream)
    assert messages[0]['visible_revision_ids'] == []
    assert messages[1]['visible_revision_ids'] == messages[2]['visible_revision_ids'] == ['r1']
    rendered = segment_prompt(messages, [], document_revisions(stream,messages))
    rows = loads(rendered.split('DOCUMENT_REVISIONS_JSON: ')[1].splitlines()[0])
    assert rows == [dict(revision_id='r1',artifact_id='plan',author='assistant',text='Order 20 books.')]
    assert 'Order 12 books.' not in rendered and 'SHARED_SOURCE' not in rendered and 'SHARED_EDIT' not in rendered
    assert rendered.count('Order 20 books.') == 1


def test_segment_schema_removes_reaction_and_version_tracks_input_and_effort(monkeypatch):
    from app.schemas.segment_annotations import SegmentAnnotation
    from app.services import session_segments

    assert 'reaction' not in SegmentAnnotation.model_json_schema()['properties']
    with pytest.raises(ValueError):
        SegmentAnnotation.model_validate({**_segment('Change it.'), 'reaction': 'override'})
    version = session_segments.segment_classification_version()
    with monkeypatch.context() as patch:
        patch.setattr(session_segments, 'SEGMENT_INPUT_VERSION', 'changed')
        assert session_segments.segment_classification_version() != version
    monkeypatch.setattr(session_segments, 'SEGMENT_REASONING_EFFORT', 'low')
    assert session_segments.segment_classification_version() != version


def test_empty_segment_result_has_durable_version_and_is_not_recalled(client):
    from app.services import session_segments
    session = create_frozen_session(status='submitted', final_response='Memo.')
    job_id = session_segments.enqueue_session_segments(session.id, tenant_id='tenant_a')
    with SessionLocal() as db:
        job = db.get(JobRunModel, str(job_id))
    class EmptySmoke(SmokeProvider):
        def annotate_segments(self, prompt, **kwargs):
            return self._output('{"messages": []}')
    result = session_segments.classify_session_segments(job, provider_factory=lambda: EmptySmoke(agent_type='evaluator'))
    assert result['segment_count'] == 0
    assert result['classifier_version'] == session_segments.segment_classification_version()
    def forbidden():
        raise AssertionError('repeated_provider_call')
    assert session_segments.classify_session_segments(job, provider_factory=forbidden) == result


@pytest.mark.usefixtures("research_export_storage")
def test_zero_segment_export_keeps_annotation_version(client, admin_headers, monkeypatch):
    from json import loads
    from test_ws19_research_exports import _seed_attempt_pair, _archive, _jsonl
    from app.services import session_segments
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    from app.projections.stream import StreamSlice
    monkeypatch.setattr(session_segments, 'load_stream_slice', lambda *args, **kwargs: StreamSlice(session_ids[0], 'tenant_a', [], [], [], [], []))
    job_id = session_segments.enqueue_session_segments(session_ids[0], tenant_id='tenant_a')
    class NoSegments(SmokeProvider):
        def annotate_segments(self, prompt, **kwargs):
            messages = loads(prompt.split('CANDIDATE_MESSAGES_JSON: ')[1].splitlines()[0])
            return self._output(dumps({'messages':[dict(message_id=m['message_id'],segments=[]) for m in messages]}))
    with SessionLocal() as db:
        job = db.get(JobRunModel, str(job_id))
    result = session_segments.classify_session_segments(job, provider_factory=lambda: NoSegments(agent_type='evaluator'))
    from datetime import timedelta
    from uuid import uuid4
    with SessionLocal() as db:
        stored = db.get(JobRunModel, str(job_id))
        for offset, payload in [(-1,{**result,'classifier_version':'older'}),(1,{'annotated':False,'classifier_version':'stale'})]:
            db.add(JobRunModel(id=str(uuid4()),tenant_id=stored.tenant_id,created_by=stored.created_by,
                job_type=stored.job_type,target_type=stored.target_type,target_id=stored.target_id,status='completed',
                request_payload={},result_payload=payload,created_at=stored.created_at+timedelta(seconds=offset)))
        db.commit()
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert response.status_code == 200
    rows = {r['session_id']:r for r in _jsonl(_archive(response), 'records/segment_counts.jsonl')}
    assert rows[session_ids[0]]['annotation_result'] == result
    assert rows[session_ids[1]]['annotation_result'] is None


def test_stale_segment_job_reenqueues_current_version_once(client,monkeypatch):
    from app.services import session_segments
    session = _session()
    with monkeypatch.context() as patch:
        patch.setattr(session_segments,'segment_classification_version',lambda:'old-version')
        old_id = session_segments.enqueue_session_segments(session.id,tenant_id='tenant_a')
    with SessionLocal() as db:
        old_job = db.get(JobRunModel,str(old_id))
    def forbidden():
        pytest.fail('stale job called provider')
    first = session_segments.classify_session_segments(old_job,provider_factory=forbidden)
    second = session_segments.classify_session_segments(old_job,provider_factory=forbidden)
    assert first == second and first['annotated'] is False
    with SessionLocal() as db:
        rows = db.scalars(select(JobRunModel).where(JobRunModel.job_type==session_segments.JOB_TYPE,
            JobRunModel.target_id==str(session.id))).all()
        assert len(rows)==2
        current = next(row for row in rows if row.id!=str(old_id))
        assert current.request_payload['classifier_version']==session_segments.segment_classification_version()
        assert current.status=='pending'
    result = session_segments.classify_session_segments(current,provider_factory=lambda:SmokeProvider(agent_type='evaluator'))
    assert result['annotated']
    assert session_segments.classify_session_segments(current,provider_factory=forbidden)==result


def test_segment_document_revisions_project_decks(client):
    from pathlib import Path
    from app.services.candidate_workspace import workspace_service
    from app.projections import load_stream_slice
    from app.services.session_segments import document_revisions
    session = create_frozen_session(status='active')
    raw = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    artifact = workspace_service.create_artifact(
        session_id=str(session.id), artifact_type='html', title='Deck', content=raw,
        created_by_actor='system', metadata={'content_mode': 'deck_html_v1'},
    )
    stream = load_stream_slice(session.id, tenant_id='tenant_a')
    revisions = document_revisions(stream, [{'visible_revision_ids': [artifact['latest_revision_id']]}])
    assert '## Slide 1:' in revisions[0]['text']
    assert '<' not in revisions[0]['text']
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision']['content'] == raw


def test_segment_document_revisions_skip_purged_deck_content():
    from types import SimpleNamespace
    from app.services.session_segments import document_revisions
    stream = SimpleNamespace(artifact_revisions=[{
        'revision_id': 'purged', 'artifact_id': 'deck', 'created_by_actor': 'candidate',
        'created_at': '2026-10-10T00:00:00Z', 'content': None,
        'metadata': {'content_mode': 'deck_html_v1'},
    }])
    assert document_revisions(stream, [{'visible_revision_ids': ['purged']}]) == []
