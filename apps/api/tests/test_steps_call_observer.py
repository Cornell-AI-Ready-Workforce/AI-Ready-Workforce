"""Join judge/cards metadata to real transport logs across timeouts and raised phases."""

import json
import re
import threading
import time

from aiw_scoring.engine_api import Response, TransportError
import pytest
from test_score_results_columns import running_job
from test_steps_score_job import steps as steps
from test_steps_transport import ERROR_ECHO

from app.providers.llm_call_context import JobRuntimeExceeded
from app.repositories.runtime import session_repository
from app.services import score_job, steps_scoring
from app.services.steps_transport import StepsTransport


@pytest.mark.parametrize("phase", ["steps_judge", "steps_cards"])
@pytest.mark.parametrize("outcome", ["timeout", "failed", "deadline"])
def test_phase_logs_join_replies_and_failures_even_when_the_phase_raises(
    phase, outcome, steps, monkeypatch, caplog,
):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    expected = {}
    lock = threading.Lock()

    def open_transport(*, context):
        transport = StepsTransport(
            base_url="http://gateway.invalid", api_key="sk-test", deadline=time.monotonic() + 100,
            ownership_lost=threading.Event(), context=context,
        )
        calls = 0

        def post(body, headers, end, _start, _timing):
            nonlocal calls
            payload = json.loads(body)
            assert (payload["model"], payload["reasoning_effort"]) == (
                "nto.gemini-4-hydrogen",
                "high" if context.purpose == "steps_judge" else "medium",
            )
            schema = payload["response_format"]["json_schema"]["name"]
            if schema == "feedback_assistant_review":
                assert context.purpose == "steps_cards"
                dimension = "review"
            elif context.purpose == "steps_judge":
                dimension = schema.removesuffix("_steps")
            else:
                assert schema == "feedback_assistant_cards"
                dimension = re.search(r'"dimension":\s*"([a-z]+)"', payload["messages"][1]["content"])[1]
            with lock:
                calls += 1
                expected[payload["metadata"]["nonce"]] = (dimension, "review" if dimension == "review" else "initial")
                number = calls
            fail = (dimension == "diligence" if outcome == "failed" else
                    number == (1 if outcome == "timeout" else 2))
            if context.purpose == phase and fail:
                if outcome == "deadline":
                    transport._monotonic = lambda: transport._deadline
                failure = TransportError("TimeoutError", timeout=True)
                return failure, failure
            answer = steps.answers[context.purpose](body)
            envelope = dict(json.loads(answer.body), model="gemini-4-hydrogen", unused=ERROR_ECHO,
                            usage={"prompt_tokens": 10, "completion_tokens": 5})
            return Response(200, json.dumps(envelope).encode()), None

        monkeypatch.setattr(transport, "_post", post)
        monkeypatch.setattr(transport, "sleep", lambda seconds: None)
        return transport

    monkeypatch.setattr(steps_scoring, "open_steps_transport", open_transport)
    caplog.set_level("INFO", logger="aiw.llm")
    caplog.set_level("INFO", logger=steps_scoring.__name__)
    if outcome == "deadline":
        with pytest.raises(JobRuntimeExceeded):
            score_job._handle_score_session(job)
    elif outcome == "failed":
        code = "steps_judge_failed" if phase == "steps_judge" else "steps_cards_call_failed"
        with pytest.raises(RuntimeError, match=f"^{code}:diligence:read_timeout$"):
            score_job._handle_score_session(job)
    else:
        score_job._handle_score_session(job)

    rows = [json.loads(record.message) for record in caplog.records if record.message.startswith("{")]
    calls = [row for row in rows if row.get("event") == "steps_judge_call" and row["purpose"] == phase]
    labels = [row for row in rows if row.get("event") == "steps_call_context" and row["purpose"] == phase]
    assert {(call["model"], call["route"]) for call in calls} == {
        ("gemini/gemini-4-hydrogen", "nto.gemini-4-hydrogen"),
    }
    assert any(row["status"] == 200 for row in calls)
    assert any(row["transport_error"] is not None for row in calls)
    if phase == "steps_cards" and outcome == "timeout":
        assert sum(label["stage"] == "review" for label in labels) == 1
    for call in calls:
        (label,) = [row for row in labels if row["nonce"] == call["nonce"]]
        assert (label["dimension"], label["stage"]) == expected[call["nonce"]]
        assert label["job_id"] == job.id and label["session_id"] == str(pair["t1"])
    assert ERROR_ECHO not in caplog.text
