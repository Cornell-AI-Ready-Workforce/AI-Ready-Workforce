"""Call observers add metadata without changing the engine wire or its verdicts."""

import itertools
import json
from types import SimpleNamespace

import pytest
import test_cards_b
import test_engine_score
from cards_b_fixture import CardStub, good_answer, write
from test_engine_packet import A1
from test_engine_score import Stub, answers, score

from aiw_scoring import engine_runner
from aiw_scoring.engine_runner import TransportError

cards_world = test_cards_b.world
judge_world = test_engine_score.world


class Wire:
    def __init__(self, reply, events):
        self.reply, self.events, self.bodies = reply, events, []

    def send(self, body):
        self.bodies.append(body)
        self.events.append(("send", json.loads(body)["metadata"]["nonce"]))
        return self.reply(body)


@pytest.mark.parametrize("phase", ["judge", "cards"])
def test_observer_preserves_bytes_results_and_records_and_precedes_every_send(
    phase, judge_world, cards_world, monkeypatch,
):
    monkeypatch.setattr(engine_runner, "time", SimpleNamespace(monotonic=lambda: 0.0))

    def run(observed):
        nonces = itertools.count()
        monkeypatch.setattr(
            engine_runner, "uuid4", lambda: SimpleNamespace(hex=f"{next(nonces):032x}")
        )
        events = []

        def observe(dimension, stage, nonce):
            assert all(type(value) is str for value in (dimension, stage, nonce))
            events.append(("observe", dimension, stage, nonce))

        options = {"observe_call": observe} if observed else {}
        if phase == "judge":
            contents = {dimension: json.dumps(answer) for dimension, answer in answers().items()}
            contents["description"] = "{}"
            stub = Stub(contents)
            attempts = {}

            def reply(body):
                schema_name = json.loads(body)["response_format"]["json_schema"]["name"]
                dimension = schema_name.removesuffix("_steps")
                attempts[dimension] = attempts.get(dimension, 0) + 1
                if dimension == "description" and attempts[dimension] == 1:
                    return TransportError("TimeoutError", timeout=True)
                return stub.send(body)

            wire = Wire(reply, events)
            result = score(judge_world, A1, wire, max_workers=1, **options)
        else:
            spec, session = cards_world
            stub = CardStub({"description": [lambda data: {}, good_answer]})
            wire = Wire(stub.send, events)
            rows = []
            result = (
                write(spec, session, wire, max_workers=1, record=rows.append, **options), rows
            )
        return wire.bodies, result, events

    plain_bodies, plain_result, _ = run(False)
    observed_bodies, observed_result, events = run(True)
    assert observed_bodies == plain_bodies
    assert observed_result == plain_result
    assert len(events) == 2 * len(observed_bodies)
    for index, body in enumerate(observed_bodies):
        observed, sent = events[2 * index:2 * index + 2]
        assert observed[0] == "observe"
        assert observed[3] == json.loads(body)["metadata"]["nonce"]
        assert sent == ("send", observed[3])
    stages = [event[2] for event in events if event[:2] == ("observe", "description")]
    assert stages == (
        ["initial", "initial", "repair", "fresh"] if phase == "judge" else ["initial", "rewrite"]
    )


@pytest.mark.parametrize("phase", ["judge", "cards"])
def test_observer_error_escapes_unchanged_before_send(phase, judge_world, cards_world):
    failure = RuntimeError("observer_failed")
    wire = Wire(lambda body: pytest.fail("send ran after observer error"), [])

    def observe(dimension, stage, nonce):
        raise failure

    with pytest.raises(RuntimeError) as caught:
        if phase == "judge":
            score(judge_world, A1, wire, max_workers=1, observe_call=observe)
        else:
            spec, session = cards_world
            write(spec, session, wire, max_workers=1, observe_call=observe)
    assert caught.value is failure
    assert wire.bodies == []
