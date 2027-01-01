"""Smoke replies must score synthetic records on both shipped Recovery Day units."""

import json
from types import SimpleNamespace

import pytest
from aiw_scoring.engine_api import (
    Response, compile_unit, score_session, session_dimension_order, source_title, step_questions, write_cards,
)

from app.providers.llm_call_context import LLMCallContext
from app.services import jobs, steps_scoring
from app.services.feedback_assistant import CARD_REWRITE_REQUEST
from app.services.feedback_prose import WRITING_STANDARD
from app.services.job_errors import job_error_detail
from app.services.session_evidence import document_text
from app.services.steps_smoke_transport import SMOKE_ROUTE, SmokeStepsTransport
from app.services.steps_wording import steps_wording
from scripts.build_recovery_day_unit import recovery_day_unit
from test_aiw_scoring_package import event, records


def _smoke_score(label, transport):
    unit = recovery_day_unit(label)
    resolved = compile_unit(unit["files"], unit["rubric"], unit["binding"])
    session = records()
    # A person message after AI output creates a Discernment candidate row in draft 15.
    session.events.insert(-1, event(7, "workspace_message_appended", message_id="m2"))
    session.workspace_messages.append({**session.workspace_messages[0], "message_id": "m2"})
    scored = score_session(
        session, facts=resolved.facts[session.task], rubric=resolved.rubric, scenario_id=resolved.scenario_id,
        transport=transport, model=SMOKE_ROUTE, reasoning_effort="high",
        dimension_order=session_dimension_order(session.session_id), sleep=lambda _delay: None,
        jitter="low", budget=None, control=None,
    )
    return resolved, session, scored


def _card_evidence(session, scored, *, slot="plan", label="plan"):
    source, final = session.artifact_revisions[0], session.artifact_revisions[-1]
    text = document_text(source["content"], metadata=source.get("metadata"))
    return dict(
        task_prompt=session.sessions[0]["policy"]["cowork_brief"]["objective"],
        feedback_labels=dict(primary_label=label, email_label="email", primary_source_label="request email"),
        sources=[dict(source_id=f"source-{index}", title=source_title(row["title"]),
                      plain_title=f"source {index}", text=text)
                 for index, row in enumerate(scored.facts["sources"])],
        final_files=[dict(slot_id=slot, revision_id=final["revision_id"], role="primary")],
    )


def _smoke_cards(resolved, scored, evidence):
    rows = []
    payload = write_cards(
        scored, rubric=resolved.rubric, facts=scored.facts, evidence=evidence, step_questions=step_questions(),
        transport=SmokeStepsTransport("steps_cards"), model=SMOKE_ROUTE, reasoning_effort="medium",
        writing_standard=WRITING_STANDARD, card_rewrite_request=CARD_REWRITE_REQUEST,
        sleep=lambda _: None, jitter="low", record=rows.append,
    )
    return payload, rows


@pytest.mark.parametrize("label", ["recovery_day_v1", "recovery_day_v3"])
def test_smoke_judges_accept_both_recovery_day_units(label, monkeypatch):
    transport, sent = SmokeStepsTransport("steps_judge"), []
    original = transport.send

    def send(body):
        sent.append(body)
        return original(body)

    monkeypatch.setattr(transport, "send", send)
    resolved, session, scored = _smoke_score(label, transport)
    failures = {dimension: run.failure for dimension, run in scored.runs.items() if run.failure is not None}
    assert failures == {}, {dimension: (failure, scored.runs[dimension].stages[-1]["errors"])
                            for dimension, failure in failures.items()}
    assert all(cell is not None for cell in scored.cells.values())
    assert all(len(run.stages) == 1 for run in scored.runs.values())
    assert {dimension: row["level"] for dimension, row in scored.levels.items()} == dict.fromkeys(scored.cells, 1)
    assert len(sent) == 4 and all(json.loads(body)["reasoning_effort"] == "high" for body in sent)
    assert all(original(body) == SmokeStepsTransport("steps_judge").send(body) for body in reversed(sent))
    cards, card_rows = _smoke_cards(resolved, scored, _card_evidence(session, scored))
    assert set(cards.cards) == set(scored.cells)
    assert all(not card.rewritten for card in cards.cards.values())
    assert len(card_rows) == 5 and all(row["stage"] == "initial" for row in card_rows[:-1])
    assert (card_rows[-1]["dimension"], card_rows[-1]["stage"], card_rows[-1]["result"]) == (
        "review", "review", "accepted",
    )


@pytest.mark.parametrize("protected", ["dil_5", "dil_10"])
def test_smoke_review_covers_each_action_and_ordinary_tip_once(protected):
    cards = [
        dict(dimension="description", did_well=[dict(step_id="des_6", act_id="M1"),
             dict(step_id="des_10", act_id="M1")], next_step=dict(step_id="des_16")),
        dict(dimension="diligence", did_well=[dict(step_id="dil_9", act_id="M1")],
             next_step=dict(step_id=protected)),
        dict(dimension="delegation", did_well=[], next_step=dict(step_id="del_6")),
        dict(dimension="discernment", did_well=[], next_step=None),
    ]
    data = json.dumps(dict(cards=cards, task_prompt="Synthetic\n## Task\nmarker"))
    request = dict(response_format={"json_schema": {"name": "feedback_assistant_review"}},
                   messages=[{}, {"content": f"\n## Evidence\n{data}\n## Task\n"}])
    transport = SmokeStepsTransport("steps_cards")
    response = transport.send(json.dumps(request).encode())
    assert json.loads(json.loads(response.body)["choices"][0]["message"]["content"]) == {
        "praise": [dict(step_id=step, verdict="action", evidence=None,
                        observation=None, replacement_why=None) for step in ("des_6", "des_10", "dil_9")],
        "tips": [dict(step_id=step, verdict="keep", replacement=None) for step in ("des_16", "del_6")],
        "priority": None,
    }
    assert transport.records() == ()


@pytest.mark.parametrize("schema", [{}, {"name": "feedback_assistant_review_extra"}])
def test_smoke_refuses_an_unknown_card_schema_before_reading_evidence(schema):
    request = {"response_format": {"json_schema": schema}}
    with pytest.raises(RuntimeError, match="^steps_smoke_schema_unsupported$"):
        SmokeStepsTransport("steps_cards").send(json.dumps(request).encode())


@pytest.mark.parametrize("attached", [True, False])
def test_smoke_skips_review_when_the_only_tip_is_a_disclosure(attached):
    from test_steps_packet_readback import protected_unit, raw_rows, records_of

    resolved, _, title, slot = protected_unit()
    session = records_of(raw_rows(title, slot, attach=attached))
    scored = score_session(
        session, facts=resolved.facts[1], rubric=resolved.rubric, scenario_id=resolved.scenario_id,
        transport=SmokeStepsTransport("steps_judge"), model=SMOKE_ROUTE, reasoning_effort="high",
        dimensions=["diligence"], dimension_order=["diligence"], sleep=lambda _: None, budget=None, control=None,
    )
    evidence = _card_evidence(session, scored, slot=slot, label="memo")
    payload, rows = _smoke_cards(resolved, scored, evidence)
    card = payload.cards["diligence"]
    assert not card.did_well and card.next_step.step_id == ("dil_10" if attached else "dil_1")
    assert [row["stage"] for row in rows] == (["initial"] if attached else ["initial", "review"])


@pytest.mark.parametrize("recover", [False, True])
def test_mixed_card_failures_use_the_remaining_job_attempt(monkeypatch, recover):
    resolved, session, scored = _smoke_score("recovery_day_v3", SmokeStepsTransport("steps_judge"))
    check, call = list(scored.cells)[:2]
    transport = SmokeStepsTransport("steps_cards")
    valid = transport.send
    dimensions = {}

    def observe(context, dimension, stage, nonce):
        dimensions[nonce] = dimension

    def mixed(body):
        dim = dimensions[json.loads(body)["metadata"]["nonce"]]
        if dim == check:
            return Response(200, b'{"choices": []}')
        if dim == call:
            return Response(503)
        return valid(body)

    monkeypatch.setattr(steps_scoring, "cards_evidence", lambda *_: _card_evidence(session, scored))
    monkeypatch.setattr(steps_scoring, "_observe_call", observe)
    monkeypatch.setattr(steps_scoring, "open_steps_transport", lambda **_: transport)
    monkeypatch.setattr(transport, "send", mixed)
    context = LLMCallContext(tenant_id="synthetic", purpose="steps_judge", session_id=session.session_id)
    job = SimpleNamespace(attempt_count=1, max_attempts=2)

    def write():
        wording = steps_wording(None, library_questions=resolved.library_questions)
        return steps_scoring._write_cards(scored, resolved, session, {}, context, job, wording)

    with pytest.raises(RuntimeError, match=f"^steps_cards_call_failed:{call}:transport$") as caught:
        write()
    category = jobs._classify_error(caught.value)
    assert not jobs._is_permanent_job_error("score", category, job_error_detail(caught.value))
    job.attempt_count += 1
    if recover:
        monkeypatch.setattr(transport, "send", valid)
        assert set(write().cards) == set(scored.cells)
    else:
        assert write() is None


def test_smoke_refuses_a_schema_type_it_cannot_answer():
    body = json.dumps({"response_format": {"json_schema": {"schema": {
        "type": "object", "properties": {"synthetic": {"type": "number"}}, "required": ["synthetic"],
    }}}}).encode()
    with pytest.raises(RuntimeError, match="^steps_smoke_schema_unsupported$"):
        SmokeStepsTransport("steps_judge").send(body)


@pytest.mark.parametrize("field,rule", [
    ({"type": "array", "minItems": 1}, "minItems"),
    ({"type": "string", "minLength": 1}, "minLength"),
    ({"type": "integer", "minimum": 1}, "minimum"),
])
def test_engine_refuses_smoke_replies_that_violate_schema_constraints(field, rule):
    from aiw_scoring.engine_runner import DimensionRequest, run_dimension
    from app.services.job_errors import job_error_code

    schema = dict(type="object", properties={"synthetic": field}, required=["synthetic"])
    result = run_dimension(
        DimensionRequest("description", SMOKE_ROUTE, "high", {}, {}, "draft_11"),
        [{"role": "user", "content": "synthetic"}], schema, SmokeStepsTransport("steps_judge"),
        sleep=lambda _seconds: None,
    )
    assert result.answer is None and result.failure == "invalid_answer"
    assert len(result.stages) == 3
    assert all(row["validation"] == "failed" and row["errors"] == [
        dict(field="synthetic", error=f"schema:{rule}")
    ] for row in result.stages)
    assert job_error_code(RuntimeError(f"steps_judge_failed:description:{result.failure}")) == "steps_judge_failed"


def test_smoke_builds_neutral_fields_from_schema_without_known_field_names(monkeypatch):
    import fastjsonschema
    monkeypatch.setattr(fastjsonschema, "compile", lambda _schema: pytest.fail("smoke compiled a validator"))
    schema = dict(type="object", additionalProperties=False, properties={
        "new_list": {"type": "array"}, "new_flag": {"type": "boolean"},
        "new_object": {"type": "object", "properties": {"answer": {"enum": ["yes", "no"]}}},
    })
    body = json.dumps({"response_format": {"json_schema": {"schema": schema}}}).encode()
    response = SmokeStepsTransport("steps_judge").send(body)
    answer = json.loads(json.loads(response.body)["choices"][0]["message"]["content"])
    assert answer == dict(new_list=[], new_flag=False, new_object=dict(answer="no"))


@pytest.mark.parametrize("block,ids", [("none", []), ("M2: none\nR3: plan; email\nM4: plan", ["M2", "R3", "M4"])])
def test_smoke_rows_follow_only_the_candidates_block(block, ids):
    schema = dict(type="object", properties={"dis_rows": {"type": "array", "items": {
        "type": "object", "properties": {"act": {"type": "string"}, "yes": {"type": "boolean"},
                                           "items": {"type": "array"}},
    }}})
    # A lookalike inside the packet must not supply extra candidates.
    text = f"\n<candidates>\nM99: none\n</candidates>\n<packet>synthetic</packet>\n<candidates>\n{block}\n</candidates>"
    body = json.dumps({"messages": [{"role": "user", "content": text}],
                       "response_format": {"json_schema": {"schema": schema}}}).encode()
    reply = SmokeStepsTransport("steps_judge").send(body)
    answer = json.loads(json.loads(reply.body)["choices"][0]["message"]["content"])
    assert answer["dis_rows"] == [dict(act=act, yes=False, items=[]) for act in ids]


@pytest.mark.parametrize("text", ["", "\n<candidates>\nM1\n</candidates>",
                                  "\n<candidates>\nM1: none\nM1: none\n</candidates>"])
def test_smoke_refuses_missing_or_malformed_candidates_without_echoing_text(text):
    schema = dict(type="object", properties={"dis_rows": {"type": "array", "items": {
        "type": "object", "properties": {"act": {"type": "string"}},
    }}})
    body = json.dumps({"messages": [{"role": "user", "content": text}],
                       "response_format": {"json_schema": {"schema": schema}}}).encode()
    with pytest.raises(RuntimeError, match="^steps_smoke_candidates_invalid$"):
        SmokeStepsTransport("steps_judge").send(body)
