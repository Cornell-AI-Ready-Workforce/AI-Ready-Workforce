"""Phase timing measures transport work without recording request or answer content."""

import json
import socket
from unittest.mock import Mock

import pytest
from aiw_scoring.engine_api import TransportError
from test_steps_transport import ANSWER, ERROR_ECHO, PROMPT, ROUTE, StubTransport, call_lines, reply, score, transport
from test_steps_transport import gateways as gateways
from aiw_scoring.engine_request import request_body
from aiw_scoring.rubric import DIMENSIONS
from app.services import steps_transport


def test_judge_dimension_log_names_match_the_canonical_dimensions(gateways, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    steps = transport(gateways(lambda _: [(0, reply(200))]))
    for dimension in set(DIMENSIONS) | set(steps_transport.JUDGE_DIMENSIONS):
        assert steps.send(request(dimension, nonce=dimension)).status == 200
    assert {row["dimension"] for row in call_lines(caplog, "steps_judge_call")} == set(DIMENSIONS)


def request(dimension="diligence", nonce="timing-nonce"):
    return json.dumps(request_body(dimension, [{"role": "user", "content": PROMPT}], {},
                                   model=ROUTE, reasoning_effort="high", nonce=nonce)).encode()


@pytest.mark.parametrize("failure", [None, "connect", "before-byte", "after-byte", "body"])
def test_call_phase_logs_measure_first_wire_byte_and_leave_unfinished_phases_null(failure, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    clock = [0.0]
    sock = Mock(spec=socket.socket)
    pieces = iter([(3.0, b"H"), (5.0, reply(200, ANSWER.encode())[1:-len(ANSWER)]),
                   (9.0, ANSWER.encode())])

    def receive(buffer):
        at, chunk = next(pieces)
        clock[0] = at
        if (failure, at) in {("before-byte", 3.0), ("after-byte", 5.0), ("body", 9.0)}:
            raise TimeoutError(ERROR_ECHO)
        buffer[:len(chunk)] = chunk
        return len(chunk)

    def connect(_end):
        clock[0] = 1.0
        if failure == "connect":
            raise OSError(ERROR_ECHO)
        return sock

    sock.recv_into.side_effect = receive
    steps = transport(connect, monotonic=lambda: clock[0])
    result = steps.send(request())
    if failure is None:
        assert result.status == 200 and result.body == ANSWER.encode()
    else:
        assert isinstance(result, TransportError)
    (row,) = call_lines(caplog, "steps_judge_call")
    expected = {
        None: (1000, 3000, 5000, 9000),
        "connect": (None, None, None, 1000),
        "before-byte": (1000, None, None, 3000),
        "after-byte": (1000, 3000, None, 5000),
        "body": (1000, 3000, 5000, 9000),
    }[failure]
    assert tuple(row[key] for key in ("connect_ms", "first_byte_ms", "headers_ms", "total_ms")) == expected
    assert (row["dimension"], row["attempt"], row["nonce"]) == ("diligence", 1, "timing-nonce")
    assert not any(marker in caplog.text for marker in (PROMPT, ANSWER, ERROR_ECHO))
    if failure != "connect":
        sock.close.assert_called_once()


def test_real_engine_calls_count_attempts_per_dimension_across_retries(gateways, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    stub = StubTransport()
    seen = set()

    def answer(incoming):
        payload = json.loads(incoming["body"])
        schema = payload["response_format"]["json_schema"]["name"]
        if schema not in seen:
            seen.add(schema)
            return [(0, reply(503))]
        return [(0, reply(200, stub.send(incoming["body"]).body))]

    gateway = gateways(answer)
    steps = transport(gateway)
    result = score(steps)
    assert all(run.failure is None for run in result.runs.values())
    logs = call_lines(caplog, "steps_judge_call")
    requests = {json.loads(item["body"])["metadata"]["nonce"]: json.loads(item["body"])
                for item in gateway.requests}
    for dimension in result.runs:
        attempts = [row for row in logs if row["dimension"] == dimension]
        assert [(row["attempt"], row["status"]) for row in attempts] == [(1, 503), (2, 200)]
        assert all(requests[row["nonce"]]["response_format"]["json_schema"]["name"] == f"{dimension}_steps"
                   for row in attempts)
    assert not any(marker in caplog.text for marker in (PROMPT, ANSWER, ERROR_ECHO))


def test_card_schema_does_not_claim_a_judge_dimension(gateways, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    steps = transport(gateways(lambda _: [(0, reply(200))]))
    payload = json.loads(request())
    payload["response_format"]["json_schema"]["name"] = "feedback_assistant_cards"
    assert steps.send(json.dumps(payload).encode()).status == 200
    (row,) = call_lines(caplog, "steps_judge_call")
    assert row["dimension"] is None and row["attempt"] is None
