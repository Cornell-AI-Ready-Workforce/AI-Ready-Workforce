"""A synthetic second scenario end to end (S8), the L495 calculation slot and G9 apply_diff."""

import dataclasses
import hashlib
import json

import pytest
from binding_fixture import STUDY1_BINDING
from item21_fixture import before_item_21
from test_engine_packet import A1, A2, write_snapshot
from test_engine_request import facts_for
from test_engine_score import COHORT, RUBRIC, Stub, answers, rubric_tree, snapshot_rows

from aiw_scoring import evidence_revision
from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_score import score_session, session_dimension_order
from aiw_scoring.evidence_revision import apply_diff
from aiw_scoring.prompts import fill_calculation_slot, generate_prompts
from aiw_scoring.rubric import RubricError, load_rubric
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.scenario_binding import load_binding

LABEL = "s2 (3 Nov 2026)"
GAPS = {"_cost": "choice_gap", "_owner": "reason_gap"}
FIELDS = ("room_count", "unit_price")
CALCULATIONS = [dict(from_field=name, to_field=name, operation="copy") for name in FIELDS]
MARKER = "Note"


def sheet(task):
    """A second scenario: its own gap ids, a memo source and differently named fields."""
    facts = facts_for(task)
    del facts["headcount"], facts["cost_formula"]
    items = facts["things_that_matter"][0]["items"]
    items[0]["id"], items[1]["id"] = f"t{task}_venue_cost", f"t{task}_venue_owner"
    facts["sources"].append(dict(id="memo", title="Synthetic memo", holds="Synthetic holding"))
    return dict(facts, version=LABEL, scenario="Second synthetic scenario", room_count=4)


def overlay(must_not_share):
    return {
        str(task): dict(
            material_gaps=[f"t{task}_venue_cost", f"t{task}_venue_owner"],
            must_not_share=must_not_share,
            person_only_steps=[],
            unit_price="4 x 9",
        )
        for task in (1, 2)
    }


SHEETS = {task: sheet(task) for task in (1, 2)}
OWN = dict(
    scenario_id="scenario_two",
    calculations=CALCULATIONS,
    gap_kinds=GAPS,
    source_exclusions=["memo"],
)
SECRET = [dict(id="budget", markers=[MARKER])]


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("scenario")
    _, spec, _ = rubric_tree(root / "rubric", SHEETS, overlay=overlay(SECRET), **OWN)
    snapshot = write_snapshot(root / "aiw-run-synthetic", snapshot_rows())
    return spec, packet_inputs_from_snapshot(snapshot, [A1, A2], COHORT)


def run(spec, inputs, sid, transport, **changes):
    records, task1 = inputs[sid]
    options = dict(
        facts=SHEETS[records.task],
        rubric=spec,
        scenario_id="scenario_two",
        transport=transport,
        model="synthetic-model",
        reasoning_effort="high",
        dimension_order=session_dimension_order(sid),
        task1=task1,
        sleep=lambda _delay: None,
        jitter="low",
        budget=None,
        control=None,
    )
    return score_session(records, **(options | changes))


@pytest.mark.parametrize("sid", [A1, A2])
def test_a_second_scenario_scores_end_to_end(world, monkeypatch, sid):
    spec, inputs = world
    diffs = []

    def spy(base, delta):
        diffs.append(apply_diff(base, delta))
        return diffs[-1]

    monkeypatch.setattr(evidence_revision, "apply_diff", spy)
    rows = answers()
    # must_not_share is set, so the diligence wire schema has the dil_4 field.
    rows["diligence"]["dil_unshared_removals"] = []
    stub = Stub({dim: json.dumps(value) for dim, value in rows.items()})
    result = run(spec, inputs, sid, stub)
    assert all(result.runs[dim].failure is None for dim in result.runs)
    assert None not in result.levels.values()
    assert list(result.levels) == list(session_dimension_order(sid))
    assert f"| Facts sheet | {LABEL} |" in result.packet.text
    # L492: the Study 1 draft 13 tiers set the levels of every scenario.
    tiers = spec.specification["derivation"]["tiers"]["sha256"]
    assert result.tier_source == dict(scenario_id="study1", revision="draft_13", sha256=tiers)
    # must_not_share is set: the AI revision is rebuilt from its diff and holds the marker.
    assert any(MARKER in (body or "") for body in diffs)
    assert result.context["code_facts"]["mns_in_ai"] == {"budget": True}
    sent = b"".join(stub.bodies).decode()
    assert "the room count and the unit price." in sent
    # The synthetic packet text says "the headcount"; the slot forms are gone.
    assert "the headcount and the cost formula" not in sent
    assert "the headcount, the cost formula" not in sent
    rules = spec.specification["derivation"]
    assert [dict(rule["suffixes"]) for rule in rules["gap_flags"]] == [GAPS]
    assert "memo" in next(row for row in rules["items"] if row["id"] == "dil_9")["exclude"]


def no_calculations(document):
    del document["calculations"]


REFUSALS = [
    (dict(gap_kinds={"_format": "choice_gap", "_reason": "reason_gap"}), {}, "unknown_gap_kind"),
    ({}, dict(facts=facts_for(1)), "engine_score_facts_scenario_mismatch"),
    # A Study 1 session scored against the scenario_two binding (F2).
    ({}, dict(scenario_id="study1"), "engine_score_session_scenario_mismatch"),
]


@pytest.mark.parametrize("binding,change,code", REFUSALS)
def test_second_scenario_refusals_make_no_call(world, tmp_path, binding, change, code):
    _, inputs = world
    options = OWN | binding
    _, spec, _ = rubric_tree(tmp_path, SHEETS, overlay=overlay(SECRET), **options)
    stub = Stub({})
    with pytest.raises(ValueError, match=f"^{code}$"):
        run(spec, inputs, A1, stub, **change)
    assert stub.bodies == []


def digests(spec, facts):
    instructions = generate_prompts(spec, facts).instructions
    return {dim: hashlib.sha256(raw).hexdigest() for dim, raw in instructions.items()}


# sha256 of the Study 1 draft 13 instructions, recorded before the slot.
# L523 (S13) adds item 21 to Description; BEFORE_ITEM_21 holds its sha from before item 21.
DELEGATION = "65e9db878cdfdc1e6f25a41888e37cbfd827a88e5465893b8ee178fffff9fd74"
STUDY1 = {
    False: dict(
        description="cb718a2435835f76a0c259a42722daee415b39b2f22cbf9f2d5fbf38af3bf2ce",
        delegation=DELEGATION,
        discernment="5974ed4c8173102155b13e0f7dfc02e62d8e8703dd49d40e6c45d782f85e400f",
        diligence="a14b7688720cd5936b025d75a32ff58e89cf833d3ea56721d0b93a9c4cde3c64",
    ),
    True: dict(
        description="4b5ac7a605f8be8e6f471c6863613269071fb471750704410e7a53cedae0db52",
        delegation=DELEGATION,
        discernment="cd833b9b7da397bd9170a3efd97bdd19afceacd63f3137deb9412c8868ead8c4",
        diligence="56d3cf91fcae11b2310c1d98c5c69170cc624446ef53acb00a5e3d98ba0d0333",
    ),
}
BEFORE_ITEM_21 = {
    False: "5392801e39fdd7f3c638e7c76b317009c15a87728fd375086e288797f4e562d4",
    True: "2db05175249fbb421e0cd9cccb0c8e5c19fa70e2b35cd6e6481e0e19b5553a5d",
}
ACTIVE = [dict(id="synthetic", markers=["synthetic"])]


@pytest.mark.parametrize("active", [False, True])
def test_the_study1_slot_fill_keeps_todays_bytes(active):
    facts = dict(task=1, must_not_share=ACTIVE if active else [])
    for spec in (load_rubric(RUBRIC), load_rubric(RUBRIC, binding=load_binding(STUDY1_BINDING))):
        assert digests(spec, facts) == STUDY1[active]
        raw = generate_prompts(spec, facts).instructions["description"]
        assert hashlib.sha256(before_item_21(raw)).hexdigest() == BEFORE_ITEM_21[active]


@pytest.mark.parametrize("active", [False, True])
def test_renamed_calculation_fields_change_only_the_slot(tmp_path, active):
    _, spec, _ = rubric_tree(tmp_path, SHEETS, overlay=overlay([]), **OWN)
    facts = dict(task=1, must_not_share=ACTIVE if active else [])
    study1 = generate_prompts(load_rubric(RUBRIC), facts).instructions
    renamed = generate_prompts(spec, facts).instructions
    swaps = [
        (
            b": the room count, the unit price, and, with ids,",
            b": the headcount, the cost formula,",
        ),
        (b", the room count and the unit price.\n", b", the headcount and the cost formula.\n"),
    ]
    for dim, raw in renamed.items():
        lead, tail = (raw.count(new) for new, _ in swaps)
        assert lead + tail == 1
        assert b"headcount" not in raw and b"cost formula" not in raw
        for new, old in swaps:
            raw = raw.replace(new, old + b" and, with ids," if new.endswith(b",") else old)
        assert raw == study1[dim]


def test_a_rubric_whose_facts_rows_name_other_fields_is_refused():
    spec = load_rubric(RUBRIC)
    value = thaw(spec.specification)
    value["facts_bindings"][1]["calculations"] = CALCULATIONS
    other = dataclasses.replace(spec, specification=value)
    with pytest.raises(RubricError, match="^generation_calculation_fields_mismatch$"):
        generate_prompts(other, dict(task=1, must_not_share=[]))


LINE = b"- The facts sheet holds the scenario facts: "


@pytest.mark.parametrize(
    "text",
    [
        b"No facts sheet line.\n",
        LINE + b"the room count and the price.\n",
        (LINE + b"x, the headcount and the cost formula.\n") * 2,
    ],
)
def test_a_prompt_without_one_slot_line_is_refused(text):
    with pytest.raises(RubricError, match="^generation_calculation_slot_missing$"):
        fill_calculation_slot(text, FIELDS)


def test_one_field_fills_both_slot_forms():
    lead = LINE + b"the headcount, the cost formula, and, with ids, the sources.\n"
    tail = LINE + b"the sources, the headcount and the cost formula.\r\n"
    assert fill_calculation_slot(lead, ("room_count",)) == (
        LINE + b"the room count, and, with ids, the sources.\n"
    )
    assert (
        fill_calculation_slot(tail, ("room_count",)) == LINE + b"the sources, the room count.\r\n"
    )


@pytest.mark.parametrize(
    "base,delta,expected",
    [
        ("P", "@@ -1,0 +2 @@\n+T", "P\nT"),
        ("P\nQ", "@@ -1,0 +2,2 @@\n+T\n+U", "P\nT\nU\nQ"),
        ("P", "@@ -0,0 +1 @@\n+T", "T\nP"),
    ],
)
def test_a_zero_count_hunk_inserts_after_its_named_line(base, delta, expected):
    # G9 (L478), a recorded deviation: legacy step_revision_v6 gives "T\nP" for the first case.
    assert apply_diff(base, delta) == expected
