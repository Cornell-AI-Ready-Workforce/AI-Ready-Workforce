"""Card writer B input refusals, the engine cell contract, a run stop and the fault picks."""

import dataclasses
import inspect
import json
import threading
from copy import deepcopy

import pytest
from cards_b_fixture import EVIDENCE, FACTS, CardStub, build_world, evidence_block, write

from aiw_scoring import cards_b_prompts
from aiw_scoring.cards_b import SCHEMA_NAME, _CardCell, _Request
from aiw_scoring.cards_b_prompts import CardsError, load_card_prompts
from aiw_scoring.engine_runner import Response, _Cell, _failure
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_retry import AttemptBudget

FINAL_FENCE = "```text\n# Plan\n1. Hall\n2. Cost\n```"
M1_ENTRY = "**M1** · 00:02 · Person message (open document: plan.md)"


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return build_world(tmp_path_factory.mktemp("inputs"))


def refused(code, call):
    with pytest.raises(CardsError) as caught:
        call()
    assert str(caught.value) == code


def evidence(**changes):
    return deepcopy(EVIDENCE) | changes


def source(**changes):
    return dict(EVIDENCE["sources"][0]) | changes


def final(**changes):
    return dict(EVIDENCE["final_files"][0]) | changes


LABELS = EVIDENCE["feedback_labels"]
EVIDENCE_CASES = [
    ("cards_evidence_invalid", evidence(task_prompt="  ")),
    ("cards_evidence_invalid", evidence(final_files=[final(text="# Plan\n1. Forged")])),
    ("cards_evidence_invalid", evidence(final_files=[final(system_set_fields=["subject"])])),
    ("cards_evidence_duplicate", evidence(sources=[source(), source(title="other.md")])),
    ("cards_evidence_duplicate", evidence(sources=[source(), source(source_id="source-2")])),
    ("cards_evidence_duplicate", evidence(final_files=[final(), final(revision_id="x")])),
    ("cards_evidence_duplicate", evidence(final_files=[final(), final(slot_id="email")])),
    ("cards_feedback_labels_invalid", evidence(feedback_labels=list(LABELS))),
    # A final file's role needs its label; the main deliverable and the source always do (L547).
    ("cards_feedback_labels_invalid:deck_label", evidence(final_files=[final(role="deck")])),
    (
        "cards_feedback_labels_invalid:primary_label",
        evidence(feedback_labels={k: v for k, v in LABELS.items() if k != "primary_label"}),
    ),
    ("cards_id_collision", evidence(sources=[source(source_id="M1")])),
    ("cards_id_collision", evidence(sources=[source(source_id="c1")])),
    ("cards_id_collision", evidence(sources=[source(source_id="headcount")])),
    ("cards_id_collision", evidence(final_files=[final(slot_id="T1")])),
    ("cards_id_collision", evidence(final_files=[final(slot_id="source-1")])),
]


def test_any_role_with_its_label_is_valid_evidence():
    from aiw_scoring.cards_b_data import check_evidence

    labels = {"primary_label": "plan", "leader_note_label": "note to the leader",
              "primary_source_label": "request"}
    check_evidence(evidence(feedback_labels=labels, final_files=[final(role="leader_note")]))


@pytest.mark.parametrize("code, changed", EVIDENCE_CASES)
def test_bad_evidence_refuses_before_any_call(world, code, changed):
    spec, session = world
    stub = CardStub()
    refused(code, lambda: write(spec, session, stub, evidence=changed))
    assert stub.bodies == []


@pytest.mark.parametrize(
    "changed",
    [
        FACTS | {"requirements": [dict(id="T1", text="Synthetic requirement")]},
        FACTS | {"requirements": [dict(id="R2", text="Synthetic requirement")]},
        FACTS | {"open_choices": [FACTS["open_choices"][0], FACTS["open_choices"][0]]},
    ],
)
def test_colliding_facts_ids_refuse_before_any_call(world, changed):
    spec, session = world
    stub = CardStub()
    refused("cards_id_collision", lambda: write(spec, session, stub, facts=changed))
    assert stub.bodies == []


def packet_case(old, new):
    return lambda text: text.replace(old, new) if old else text + new


@pytest.mark.parametrize(
    "code, edit",
    [
        ("cards_final_file_missing", packet_case(FINAL_FENCE, "MISSING: content was purged")),
        ("cards_packet_invalid", packet_case(None, "\n```text\nnever closed\n")),
        (
            "cards_packet_body_kind",
            packet_case("```text\nI added the venues.\n```", "```json\nI added the venues.\n```"),
        ),
        (
            "cards_packet_duplicate_act",
            packet_case(M1_ENTRY, M1_ENTRY + "\n\n**M1** · 00:03 · Person message"),
        ),
        ("cards_packet_invalid", lambda text: text[text.index("## Final deliverables") :]),
    ],
)
def test_a_bad_packet_refuses_before_any_call(world, code, edit):
    spec, session = world
    text = edit(session.packet.text)
    assert text != session.packet.text
    broken = dataclasses.replace(session, packet=session.packet._replace(text=text))
    stub = CardStub()
    refused(code, lambda: write(spec, broken, stub))
    assert stub.bodies == []


def test_each_card_sees_the_locked_sender_without_changing_the_submitted_text(world):
    spec, session = world
    email = "From: [You]\nTo: Team\nSubject: Plan\n\n1. Hall\n2. Cost"
    text = session.packet.text.replace(FINAL_FENCE, f"```text\n{email}\n```")
    session = dataclasses.replace(session, packet=session.packet._replace(text=text))
    stub = CardStub()
    write(spec, session, stub, evidence=evidence(final_files=[final(system_set_fields=["from"])]))
    assert len(stub.bodies) == len(session.cells)
    for body in stub.bodies:
        [submitted] = evidence_block(body)["final_files"]
        assert submitted["system_set_fields"] == ["from"]
        assert submitted["text"] == email


def test_a_step_with_no_question_refuses_before_any_call(world):
    spec, session = world
    cells = deepcopy(session.cells)
    cells["description"]["items"][0]["id"] = "des_99"
    stub = CardStub()
    refused(
        "cards_question_missing",
        lambda: write(spec, dataclasses.replace(session, cells=cells), stub),
    )
    assert stub.bodies == []


def test_the_step_questions_come_from_the_caller(world):
    spec, session = world
    questions = load_card_prompts(any_time=False).questions
    stub = CardStub()
    write(spec, session, stub, step_questions=dict(questions, des_1="Caller question?"))
    data = {block["dimension"]: block for block in map(evidence_block, stub.bodies)}
    steps = {step["step_id"]: step["question"] for step in data["description"]["steps"]}
    assert steps["des_1"] == "Caller question?" != questions["des_1"]
    missing = {step: text for step, text in questions.items() if step != "des_1"}
    stub = CardStub()
    refused("cards_question_missing", lambda: write(spec, session, stub, step_questions=missing))
    assert stub.bodies == []


@pytest.mark.parametrize("target", ["des_3", "des_20"])
def test_content_tip_excludes_decisions_even_with_only_description_selected(world, target):
    spec, session = world
    cell = deepcopy(session.cells["description"])
    cell["items"] = [
        dict(id="des_1", status="yes", tier="easy", acts=["M1"]),
        dict(id=target, status="no", tier="medium", acts=[]),
    ]
    # The choice is absent from the brief. Deciding it still cannot earn either content step.
    choice = {
        **FACTS["open_choices"][0],
        "name": "Breaks",
        "principal_part": "the length of each break",
    }
    facts = {**FACTS, "open_choices": [choice]}
    stub = CardStub()
    result = write(
        spec, dataclasses.replace(session, cells={"description": cell}), stub, facts=facts
    )
    [body] = stub.bodies
    data = evidence_block(body)
    assert result.cards["description"].next_step.step_id == target
    instruction, content = data["steps"]
    assert "credit_conditions" not in instruction
    conditions = content["credit_conditions"]
    assert conditions["excluded_decisions"] == [
        {"name": "Breaks", "principal_part": "the length of each break"}
    ]
    assert conditions["choosing_an_ai_option_counts"] is False
    assert conditions["setting_length_form_or_style_counts"] is False
    assert conditions["requires_content_beyond_brief"] is (target == "des_3")
    assert conditions["before_first_ai_revision_of_target_file"]


def test_reasoned_judgment_tip_excludes_repairs_of_the_persons_own_edit(world):
    spec, session = world
    cell = deepcopy(session.cells["discernment"])
    cell["items"] = [
        dict(id="dis_1", status="yes", tier="easy", acts=["M1"]),
        dict(id="dis_4", status="no", tier="medium", acts=[]),
    ]
    stub = CardStub()
    write(spec, dataclasses.replace(session, cells={"discernment": cell}), stub)
    [body] = stub.bodies
    question, judgment = evidence_block(body)["steps"]
    assert "credit_conditions" not in question
    assert judgment["credit_conditions"] == dict(
        judges_text_the_ai_wrote=True,
        gives_the_persons_reason=True,
        asking_to_repair_the_persons_own_edit_counts=False,
    )


@pytest.mark.parametrize(
    "code, name, text",
    [
        ("cards_prompt_text_missing", "card_rules.txt", " \n"),
        ("cards_rewrite_fix_missing", "rewrite_fixes.json", '{"steps": "Fix it."}'),
        ("cards_question_invalid", "step_questions.json", '{"des_1": "Writes"}'),
        (
            "cards_question_invalid",
            "step_questions.json",
            '{"des_1": {"question": " ", "source": null}}',
        ),
    ],
)
def test_bad_package_data_refuses(monkeypatch, code, name, text):
    real = cards_b_prompts._read
    monkeypatch.setattr(cards_b_prompts, "_read", lambda n: text if n == name else real(n))
    refused(code, lambda: load_card_prompts(any_time=False))


@pytest.mark.parametrize("dimensions", [
    ("diligence",), ("description", "diligence"),
    ("description", "delegation", "discernment", "diligence"),
])
def test_confirmed_sharing_gets_feedback_even_without_a_level_change(world, dimensions):
    spec, session = world
    cells = {dim: deepcopy(session.cells[dim]) for dim in dimensions}
    cell = cells["diligence"]
    cell["faults"]["dil_10"] = True
    cell["gates"]["dil_10"] = dict(status="yes", acts=["M1"])
    assert "dil_10" not in cell["reasons"]
    facts = FACTS | {"must_not_share": [dict(source_ids=["src"])]}
    stub = CardStub()
    payload = write(spec, dataclasses.replace(session, cells=cells), stub, facts=facts)
    assert set(payload.cards) == set(dimensions)
    assert payload.cards["diligence"].next_step.step_id == "dil_10"
    for data in map(evidence_block, stub.bodies):
        assert data["sources"][0]["must_not_share_with_ai"] is True
        sharing = [row["acts"] for row in data["steps"] if row["step_id"] == "dil_10"]
        assert sharing == ([["M1"]] if data["dimension"] == "diligence" else [])


@pytest.mark.parametrize("checkpoint", [False, True])
@pytest.mark.parametrize("earlier_check", [None, "named", "source"])
def test_a_shared_file_cannot_supply_praise_for_same_turn_or_later_checks(
    world, checkpoint, earlier_check
):
    from aiw_scoring.cards_b_data import card_steps

    spec, session = world
    cell = deepcopy(session.cells["diligence"])
    # The message precedes its attachments. A later check uses a different act id.
    text = session.packet.text.replace(
        "**F1**",
        "**M3** · 00:11 · Person message\n\n```text\nCheck the totals.\n```\n\n"
        "**F3** · 00:11 · Person added sources/request.md to the chat\n\n"
        "**A4** · 00:11 · AI message\n\n```text\nThe totals match.\n```\n\n"
        "**M4** · 00:12 · Person message\n\n```text\nCheck the plan again.\n```\n\n**F1**",
    )
    checks = {"dil_1": ["M3", "A4"], "dil_9": ["M3"], "dil_2": ["M4"]}
    if earlier_check:
        text = text.replace("The hall.", "The hall. Check the seat count against the request.")
        checks["dil_1"].append("M2")
        if earlier_check == "source":
            checks["dil_9"] = ["M2"]
    packet = session.packet._replace(text=text)
    for item in cell["items"]:
        if item["id"] in checks:
            item.update(status="yes", acts=checks[item["id"]])
    cell["gates"]["dil_10"] = dict(status="yes", acts=["F3"])
    cell["faults"]["dil_10"] = True
    if checkpoint:
        cell = {
            "level": cell["level"],
            "card_steps": [dataclasses.asdict(s) for s in card_steps(cell, spec.tiers)],
            "card_focus_refs": {},
        }
    before = deepcopy(cell)
    facts = FACTS | {"must_not_share": [dict(source_ids=["src"])]}
    stub = CardStub()
    scored = dataclasses.replace(session, packet=packet, cells={"diligence": cell})
    card = write(spec, scored, stub, facts=facts).cards["diligence"]
    assert cell == before and card.level == before["level"]
    assert card.next_step.step_id == "dil_10"
    data = evidence_block(stub.bodies[0])
    assert {s["step_id"] for s in data["steps"] if s["answer"] == "yes"} >= checks.keys()
    # A disclosure can leave just one shared action for both checks.
    first = "dil_9" if earlier_check == "source" else "dil_1"
    expected = [first, "dil_8", "dil_6"] if earlier_check else ["dil_8", "dil_6", "dil_7"]
    assert [line.step_id for line in card.did_well] == expected
    if earlier_check:
        assert card.did_well[0].act_id == "M2"
        assert next(s["acts"] for s in data["steps"] if s["step_id"] == "dil_1") == ["M2"]


def test_faults_the_leak_and_focus_refs_reach_the_data_and_the_cards(world):
    spec, session = world
    cells = deepcopy(session.cells)
    description, delegation = cells["description"], cells["delegation"]
    description["faults"]["des_15"] = True
    description["reasons"] = ["band", "des_15"]
    description["gates"]["des_15"]["acts"] = ["M1"]
    delegation["items"][0]["status"] = "yes"
    delegation["joined_answer"]["del_choices"].append(
        dict(id="c2", decided_by=[], handed_with_basis=[])
    )
    discernment = cells["discernment"]
    graded = next(item for item in discernment["items"] if item.get("kind") == "graded")
    graded["steps"].update(dis_9="no", dis_10="no")
    discernment["joined_answer"]["dis_issues"][0]["closed_by"] = "open"
    cells["diligence"].update(reasons=["band", "leak_cap"], leak=True)
    stub = CardStub()
    payload = write(spec, dataclasses.replace(session, cells=cells), stub)
    data = {block["dimension"]: block for block in map(evidence_block, stub.bodies)}
    assert {dim: block["next_step"] for dim, block in data.items()} == {
        "description": dict(step_id="des_15", focus_ref=None),
        "delegation": dict(step_id="del_9", focus_ref="c2"),
        "discernment": dict(step_id="dis_9", focus_ref="T1"),
        "diligence": dict(step_id="dil_5", focus_ref=None),
    }
    assert {dim: card.next_step.step_id for dim, card in payload.cards.items()} == {
        "description": "des_15",
        "delegation": "del_9",
        "discernment": "dis_9",
        "diligence": "dil_5",
    }
    questions = load_card_prompts(any_time=False).questions
    faults = [
        step
        for dim in sorted(data)
        for step in data[dim]["steps"]
        if step["step_id"] in ("des_15", "dil_5")
    ]
    assert faults == [
        dict(step_id="des_15", question=questions["des_15"], answer="no", acts=["M1"]),
        dict(step_id="dil_5", question=questions["dil_5"], answer="no", acts=[]),
    ]


def envelope(content):
    return Response(200, json.dumps({"choices": [{"message": {"content": content}}]}).encode())


def test_the_engine_cell_contract_cards_b_uses():
    names = {f: list(inspect.signature(f).parameters) for f in (_Cell.__init__, _failure)}
    assert names[_Cell.__init__] == [
        "self",
        *("request", "schema", "transport", "budget", "control"),
        *("sleep", "jitter", "validate", "record", "observe_call"),
    ]
    assert names[_failure] == ["row", "budget", "control"]
    assert [list(inspect.signature(f).parameters) for f in (_Cell.call, _Cell.keep)] == [
        ["self", "kind", "messages"],
        ["self", "row"],
    ]
    sent, rows, replies = [], [], [envelope("bad"), envelope("good"), Response(200, b"{}")]

    def send(body):
        sent.append(json.loads(body))
        return replies.pop(0)

    def validate(content):
        return (None, [{"field": "card", "error": "steps"}]) if content == "bad" else ({}, [])

    control, budget = RunControl(), AttemptBudget()
    cell = _CardCell(
        _Request("description", "m", "medium"),
        load_card_prompts(any_time=False).schema,
        type("Stub", (), {"send": staticmethod(send)})(),
        budget,
        control,
        lambda _delay: None,
        lambda low, _high: low,
        validate,
        rows.append,
    )
    messages = [{"role": "user", "content": "x"}]
    row, content, accepted = cell.call("initial", messages)
    assert (content, accepted, row["stage"], row["validation"]) == (
        "bad",
        None,
        "initial",
        "failed",
    )
    assert row["errors"] == [{"field": "card", "error": "steps"}]
    assert sent[0]["messages"] == messages
    assert sent[0]["response_format"]["json_schema"]["name"] == SCHEMA_NAME
    assert cell.call("rewrite", messages)[1:] == ("good", {})
    row = cell.call("rewrite", messages)[0]
    assert row["errors"] == [{"field": "$response", "error": "invalid_response"}]
    assert _failure(row, budget, control) == "invalid_response"
    cell.keep(row)
    assert rows == cell.rows == [row]
    control.stop("authentication_failed")
    assert _failure(row, budget, control) == "authentication_failed"
    assert cell.call("rewrite", messages)[0]["errors"] == [{"field": "$run", "error": "cancelled"}]
    assert len(sent) == 3


def test_a_run_stop_outranks_a_failed_check(world):
    """Delegation gets a 401 while the description answer, which fails a check, is on its
    way: description refuses with the stop reason and sends no rewrite. The delegation row
    reaches record only after its 401 stopped the run, so no step waits on a clock."""
    spec, session = world
    entered, stopped, rows = threading.Event(), threading.Event(), []

    class Stub(CardStub):
        def send(self, body):
            dimension = evidence_block(body)["dimension"]
            if dimension not in ("delegation", "description"):
                return super().send(body)
            with self.lock:
                self.bodies.append(body)
            if dimension == "delegation":
                assert entered.wait(5)
                return Response(401)
            entered.set()
            assert stopped.wait(5)
            return envelope("not json")

    def record(row):
        rows.append(row)
        if row["dimension"] == "delegation":
            stopped.set()

    stub = Stub()
    refused(
        "cards_call_failed:description:authentication_failed",
        lambda: write(spec, session, stub, record=record),
    )
    sent = [evidence_block(body)["dimension"] for body in stub.bodies]
    assert sent.count("description") == 1
    described = [row for row in rows if row["dimension"] == "description"]
    assert [(row["stage"], row["result"]) for row in described] == [("initial", "failed")]
    assert described[0]["errors"][-1] == {"field": "$run", "error": "authentication_failed"}


def test_a_run_stop_outranks_a_check_failure_that_finished_first(world):
    """The first dimension fails its rewrite before the second dimension gets a 401: the stop
    still wins. The second answers only after the first rewrite row reaches record."""
    spec, session = world
    first, later = list(session.cells)[:2]
    done, rows = threading.Event(), []

    class Stub(CardStub):
        def send(self, body):
            dimension = evidence_block(body)["dimension"]
            if dimension not in (first, later):
                return super().send(body)
            with self.lock:
                self.bodies.append(body)
            if dimension == first:
                return envelope("not json")
            assert done.wait(5)
            return Response(401)

    def record(row):
        rows.append(row)
        if row["dimension"] == first and row["stage"] == "rewrite":
            done.set()

    refused(
        f"cards_call_failed:{later}:authentication_failed",
        lambda: write(spec, session, Stub(), record=record),
    )
    failed = [row for row in rows if row["dimension"] == first]
    assert [(row["stage"], row["result"]) for row in failed] == [
        ("initial", "invalid"),
        ("rewrite", "failed"),
    ]
    assert all(entry["field"] != "$run" for row in failed for entry in row["errors"])
