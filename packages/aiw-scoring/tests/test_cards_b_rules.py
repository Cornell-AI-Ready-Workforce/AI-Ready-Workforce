"""Card writer B package data, the "?" pick rules on hand-built cells and the edit word diff."""

import difflib
import hashlib
import json
import time
from importlib.resources import files

import pytest

from aiw_scoring import cards_b_diff
from aiw_scoring.cards_b_data import (
    Step,
    card_steps,
    focus_ref,
    pick_did_well,
    pick_next_step,
    top_tip,
)
from aiw_scoring.cards_b_diff import changed_words
from aiw_scoring.cards_b_prompts import CardsError, load_card_prompts

PACKAGE = files("aiw_scoring")
RUBRICS = PACKAGE / "schemas" / "rubrics"
# The 3 Nov draft 13 constants of cards-chat-prompts.py; examples drops one trailing space.
# rules, definitions and output carry the S10 owner picks (G1 re-pick, G2 C, G5 A, W1 B).
# L547: rules names the files by the {deliverables_or} token; its Recovery Day render is unchanged
# (apps/api test_configurable_deliverables.py pins the rendered bytes).
# Rule A (owner picks, 11 Nov): rules adds the why-from-shown-acts rule; examples add 2 near misses.
# Owner pick A (30 Dec): the disclosure reason says what the person shared and which rule limits it.
SHA256 = dict(
    review_request="d74efcb5747631feb2a869decb2e1b2dc692bc65174a722ef2368e4f49b3b8d5",
    review_rules="2909c507921f655620f0947a0108605be5742515492a1f5a0e5c2f144eec10f5",
    rules="6b30cd2b0e7d5398b6a3643b9e0bbeea86c0fd1f5d1210ce962ab96394290918",
    definitions="50060346522f7b5921eb58b9cd370a6b8681b40c9f68dfa115873375bc0ccf36",
    examples="43898300ae5aa7a7cefcf1585c85307d54827969b14f151386a90ea9d29319e2",
    output="6c8179b62832856154d2b78531c47f96b50505ea8fbc299c9a9c6b47d0f4aa19",
    request="d43b7e5367259d50dcd2bdee80da79d4f97b8be06408c484ee2b8e5ddc1ae6bd",
)
# dis_9 and dis_10 carry card writer wording (owner pick W3 B); the scorer text stays.
# Owner-picked package text outside the five text files (S10 picks G4, W3, W6, W10, W12,
# W15, W17 and W19), pinned by file bytes. rewrite_fixes.json adds the unfinished fix (#556).
FILE_SHA256 = {
    "review_schema.json": "79dab1723a3a5b4d8e9edaf65c2e8717e395effa6e410e14fda4290e9a2624c5",
    "rewrite_fixes.json": "b7b7d2a8d396b7ba1e0afd8ef82ef3f90e23db53642035f5f8ae8dc3cb313012",
    "card_schema.json": "7849e7c3f262f3ceef6b90e15c28c052c3fe9281aa06f50cc45e55d070a93291",
    "step_questions.json": "2eb2991509ebee34637e3d2309d8eca21bf3b117d063c3c27788810a42100c9a",
}
NEW_QUESTIONS = {
    "des_15", "des_21", "dis_9", "dis_10", "dis_13", "dis_14", "dil_9", "dil_5", "dil_10"
}
TIERS = {"a": {"tier": "easy"}, "b": {"tier": "medium"}, "c": {"tier": "hard"}}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_prompt_texts_keep_their_pinned_bytes():
    prompts = load_card_prompts(any_time=False)
    for key, digest in SHA256.items():
        assert hashlib.sha256(getattr(prompts, key).encode()).hexdigest() == digest


def test_the_package_json_files_keep_their_pinned_bytes():
    for name, digest in FILE_SHA256.items():
        data = (PACKAGE / "schemas" / "cards_b" / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest, name


def test_copied_questions_keep_their_package_text():
    rows = read(PACKAGE / "schemas" / "cards_b" / "step_questions.json")
    assert {step for step, row in rows.items() if row["source"] is None} == NEW_QUESTIONS
    for row in rows.values():
        if row["source"] is not None:
            assert row["question"] in (PACKAGE / row["source"]).read_text(encoding="utf-8")


def test_every_draft13_step_and_fault_has_one_question():
    draft = read(RUBRICS / "study1-draft13.json")
    gates = {
        row["id"]: row["effect"]["kind"] for row in read(RUBRICS / "study1-draft11-gates.json")
    }
    gates.update({row["gate"]: row["effect"]["kind"] for row in draft["gate_effects"]})
    faults = {name for name, kind in gates.items() if kind != "information"}
    faults -= set(draft["remove_gates"])
    faults |= {row["id"] for row in draft["code_faults"]}
    faults |= {row["id"] for row in draft["description_contract"]["faults"]}
    steps = set(read(RUBRICS / "study1-draft13-tiers.json"))
    assert set(load_card_prompts(any_time=False).questions) - {"dis_14"} == steps | faults


def test_the_rewrite_fixes_and_schema_hold_no_confidence_words():
    prompts = load_card_prompts(any_time=False)
    text = json.dumps([prompts.schema, prompts.fixes]).lower()
    assert "confidence" not in text and "certainty" not in text


def cell(items=(), **extra):
    base = dict(items=list(items), faults={}, gates={}, reasons=["band"], leak=False)
    return base | extra


def binary(step_id, status, tier, acts=()):
    return dict(id=step_id, status=status, tier=tier, acts=list(acts))


def test_card_steps_expand_graded_steps_and_add_the_faults_that_held_the_level():
    graded = dict(
        id="g", kind="graded", steps={"a": "yes", "b": "not_applicable", "c": "no"}, acts=["M1"]
    )
    gates = {"f1": {"acts": ["M2"]}, "f2": {"acts": []}, "dil_5": {"acts": ["M3"]}}
    built = cell(
        [binary("x", "cannot_assess", "easy"), graded],
        faults={"f1": True, "f2": False},
        gates=gates,
        reasons=["band", "f1", "leak_cap"],
        leak=None,
    )
    assert card_steps(built, TIERS) == [
        Step("x", "cannot_assess", (), "easy"),
        Step("a", "yes", ("M1",), "easy"),
        Step("c", "no", ("M1",), "hard"),
        Step("f1", "no", ("M2",), None),
        Step("dil_5", "cannot_assess", ("M3",), None),
    ]
    built["leak"] = True
    assert card_steps(built, TIERS)[-1].answer == "no"


def test_sharing_requires_a_confirmed_fault_and_appears_only_once():
    gates = {"dil_10": {"acts": ["F1"]}}
    for faults in ({}, {"dil_10": False}, {"dil_10": "cannot_assess"}):
        assert card_steps(cell(faults=faults, gates=gates), TIERS) == []
    for reasons in (["band"], ["band", "dil_10"]):
        built = cell(faults={"dil_10": True}, gates=gates, reasons=reasons)
        assert card_steps(built, TIERS) == [Step("dil_10", "no", ("F1",), None)]


@pytest.mark.parametrize(
    "built",
    [
        cell([binary("x", "maybe", "easy")]),
        cell([binary("x", "yes", "extreme")]),
        cell([dict(id="x", status="yes", tier="easy")]),
        cell(reasons=["band", "f1"], faults={"f1": True}),
        {"items": []},
    ],
)
def test_card_steps_refuse_a_bad_cell(built):
    with pytest.raises(CardsError, match="^cards_cell_invalid$"):
        card_steps(built, TIERS)


def steps(*rows):
    return [Step(step_id, answer, (), tier) for step_id, answer, tier in rows]


def test_sharing_limits_only_checks_with_no_independent_person_action():
    from aiw_scoring.feedback_constraints import check_praise_acts

    acts = [
        {"id": "F1", "kind": "opened"},
        {"id": "M1", "kind": "person_message"},
        {"id": "F2", "kind": "added_to_chat"},
        {"id": "F3", "kind": "added_to_chat"},
        {"id": "M2", "kind": "person_message"},
    ]
    checks = [
        Step("dil_9", "yes", ("F1", "M1"), "hard"),
        Step("dil_2", "yes", ("M2",), "medium"),
        Step("dil_6", "yes", ("F1",), "easy"),
    ]
    # A file open and an attachment alone do not establish disclosure.
    assert check_praise_acts(checks, acts) == {}
    # Use event order, including the message before both attachments.
    disclosure = Step("dil_10", "no", ("M2", "F3"), None)
    assert check_praise_acts([*checks, disclosure], acts) == {"dil_9": (), "dil_2": ()}


def test_did_well_lists_yes_steps_hardest_first_at_most_three():
    rows = steps(
        ("e1", "yes", "easy"),
        ("m1", "yes", "medium"),
        ("h1", "yes", "hard"),
        ("m2", "yes", "medium"),
        ("f1", "yes", None),
        ("h2", "no", "hard"),
    )
    assert pick_did_well(rows) == ["h1", "m1", "m2"]
    assert pick_did_well(steps(("n", "no", "easy"))) == []


@pytest.mark.parametrize(
    "rows, expected",
    [
        ([("e1", "no", "easy"), ("des_15", "no", None), ("des_21", "no", None)], "des_15"),
        ([("dil_6", "yes", "hard"), ("x", "no", "easy"), ("dil_7", "no", "hard")], "dil_7"),
        ([("dis_8", "yes", "easy"), ("dis_9", "no", "medium"), ("dis_10", "no", "hard")], "dis_9"),
        ([("dis_8", "no", "easy"), ("dis_9", "yes", "medium"), ("dis_10", "no", "hard")], "dis_10"),
        ([("dil_1", "no", "medium"), ("dil_9", "no", "easy")], "dil_9"),
        # Owner pick P1 B: both diligence chains stop short; the file-opening chain wins.
        (
            [("dil_1", "yes", "medium"), ("dil_9", "no", "hard")]
            + [("dil_6", "yes", "easy"), ("dil_7", "no", "easy")],
            "dil_7",
        ),
        (
            [("dil_1", "yes", "medium"), ("dil_9", "no", "hard")]
            + [("dil_6", "no", "easy"), ("dil_7", "no", "easy")],
            "dil_9",
        ),
        ([("h", "no", "hard"), ("m", "no", "medium"), ("m2", "no", "medium")], "m"),
        ([("e", "cannot_assess", "easy"), ("h", "no", "hard")], "h"),
        ([("e", "cannot_assess", "easy"), ("dil_5", "cannot_assess", None)], None),
        ([("e", "yes", "easy")], None),
    ],
)
def test_the_next_step_pick(rows, expected):
    assert pick_next_step(steps(*rows), any_time=False) == expected


FACTS = dict(open_choices=[dict(id="c2"), dict(id="c1"), dict(id="c3")])
JOINED = dict(
    del_choices=[
        dict(id="c1", decided_by=None, handed_with_basis=False),
        dict(id="c2", decided_by="person", handed_with_basis=False),
        dict(id="c3", decided_by=None, handed_with_basis=False),
    ],
    dis_issues=[
        dict(item="T1", raised_by="person", closed_by="person", failed_turn=None),
        dict(item="T2", raised_by="ai", closed_by="open", failed_turn=None),
    ],
)


@pytest.mark.parametrize(
    "step_id, expected",
    [("del_6", "c1"), ("del_9", "c1"), ("dis_9", "T2"), ("dis_10", "T2"), ("des_3", None)],
)
def test_the_focus_ref_names_the_first_open_item(step_id, expected):
    assert focus_ref(step_id, cell(joined_answer=JOINED), FACTS) == expected


def test_the_focus_ref_is_null_when_nothing_is_open():
    joined = dict(del_choices=[], dis_issues=[])
    assert focus_ref("del_6", cell(joined_answer=joined), FACTS) is None
    assert focus_ref("dis_9", cell(joined_answer=joined), FACTS) is None
    with pytest.raises(CardsError, match="^cards_cell_invalid$"):
        focus_ref("del_6", cell(), FACTS)


def test_the_top_tip_is_the_lowest_level_with_a_next_step_and_page_order_breaks_ties():
    step = {"step_id": "x", "focus_ref": None}
    levels = dict(description=2, delegation=2, discernment=1, diligence=3)
    nexts = dict(description=step, delegation=step, discernment=None, diligence=step)
    none = dict.fromkeys(nexts, False)
    assert top_tip(levels, nexts, none) == "delegation"
    assert top_tip(levels | {"diligence": 1}, nexts, none) == "diligence"
    assert top_tip(levels, dict.fromkeys(nexts), none) is None


def test_a_fault_next_step_wins_a_top_tip_tie():
    """Owner pick P2 B: a fault wins a tie of levels; page order breaks the rest."""
    step = {"step_id": "x", "focus_ref": None}
    levels = dict(delegation=3, description=2, discernment=3, diligence=2)
    nexts = dict.fromkeys(levels, step)
    faults = dict.fromkeys(levels, False)
    assert top_tip(levels, nexts, faults) == "description"
    assert top_tip(levels, nexts, faults | {"diligence": True}) == "diligence"
    both = faults | {"description": True, "diligence": True}
    assert top_tip(levels, nexts, both) == "description"
    assert top_tip(levels | {"delegation": 1}, nexts, both) == "delegation"


PLAN = ["# Plan", "1. Hall", "2. Cost", "3. Food", "4. Seats"]
TASKS = ["Book the hall", "Send the budget", "Email the team", "Order the food", "Print the menu"]
TASKS += ["Pay the band", "Call the venue", "Check the parking", "Plan the talk", "Rent the chairs"]


def diff(before, after):
    """The diff body as packet_builder writes it."""
    return list(difflib.unified_diff(before, after, lineterm="", n=1))[2:]


@pytest.mark.parametrize(
    "before, after, expected",
    [
        (["Alpha beta gamma"], ["Alpha beta", "gamma"], None),
        (PLAN, [*PLAN[:1], *PLAN[2:], PLAN[1]], None),
        (["a", "b"], ["a", "New line", "b"], "New line"),
        (["a", "b", "c"], ["a", "c"], None),
        (
            ["one two", "three four"],
            ["five six", "seven eight", "nine"],
            "five six\nseven eight\nnine",
        ),
        (["Book the hall for twelve"], ["Book the barn for twelve"], "barn"),
        (
            ["a", "Hall one", "b", "c", "d", "Cost two"],
            ["a", "Hall 1", "b", "c", "d", "Cost 2 total"],
            "1\n2 total",
        ),
        (["Alpha beta", "gamma"], ["gamma", "Alpha beta delta"], "delta"),
        (["Alpha beta", "gamma"], ["Alpha beta gamma"], None),
        (["Book the hall"], ["New line", "Book the barn"], "New line\nbarn"),
        (
            ["Hall to Barn by Loft", "Loft to Barn by Hall"],
            ["Hall to Barn by Loft now", "Loft to Barn by Hall soon on Friday"],
            "now\nsoon on Friday",
        ),
        (["Book the", "hall now"], ["Book the hall now today"], "today"),
        (["Book the hall", "The barn is far"], ["Book the barn"], None),
        (["Book the hall now"], ["Book the big hall now hall now"], "big"),
        (["Book the hall", "tomorrow please"], ["Book the hall tomorrow"], None),
        (
            ["- Book the hall", "- Send the budget", "- Email the team"],
            ["Book the hall, send the budget and email the team."],
            "and",
        ),
        (
            ["Book the", "hall now", "and pay", "the deposit", "by Friday", "to Sam"],
            ["Book the hall now and pay the deposit by Friday to Sam today"],
            "today",
        ),
        (
            ["## The plan", "The plan on Monday"],
            ["Kim reads the plan soon on Friday"],
            "Kim reads\nsoon\nFriday",
        ),
        (
            ["Ask Kim", "Send the budget to Sam on Monday with notes"],
            ["Ask Kim to check the venue on Friday"],
            "to check\nvenue\nFriday",
        ),
        (
            ["Book the band", "Send the budget to the team"],
            ["Book the band and the hall for the team"],
            "and\nhall for",
        ),
        (["Book the hall", "Tomorrow, please"], ["Book the hall tomorrow"], None),
        (['Book the "Grand Hall"'], ["Book the Grand Hall now"], "now"),
        (
            [f"- {task}" for task in TASKS],
            [
                "Book the hall, send the budget, email the team, order the food, print the menu,"
                " pay the band, call the venue, check the parking, plan the talk"
                " and rent the chairs."
            ],
            "and",
        ),
    ],
    ids=[
        "wrap",
        "move",
        "pure insert",
        "pure delete",
        "whole replace",
        "one word",
        "two hunks",
        "move and edit",
        "join",
        "insert before an edit",
        "tie goes to the nearest line",
        "2-line join with an edit",
        "a word that a removed line holds is not credited",
        "a repeated phrase is not credited",
        "a join keeps no word of a removed line",
        "bullets made into prose",
        "6-line join",
        "heading above a row: the row shares the most",
        "the line that shares the most fails the half rule",
        "a repeated word counts twice in the half rule",
        "case and punctuation make no word new",
        "quote marks make no word new",
        "10 bullets made into prose",
    ],
)
def test_changed_words_keeps_only_the_words_a_person_edit_added(before, after, expected):
    assert changed_words(diff(before, after)) == expected


@pytest.mark.parametrize("after,expected", [
    ("Label retained. Package will ship on Friday for pickup.",
     "Package will ship on Friday for pickup."),
    ("New depot. Label retained. Use the freight gate after noon.",
     "New depot.\nUse the freight gate after noon."),
    ("Open early. Close late.", "Open early. Close late."),
])
def test_a_large_rewrite_does_not_credit_an_unchanged_sentence(after, expected):
    before = "Label retained. Schedule a meeting in the office."
    assert changed_words(diff([before], [after])) == expected


def table(rows, cost):
    return [
        f"| Item {i} | Venue {i % 9} | {12 + i % 5} | {cost + i % 7} | Notes for row {i} |"
        for i in range(rows)
    ]


def test_changed_words_on_a_large_table_edit():
    """300 rows pair by shared words (repeats tell row 0 from row 225); 1,000 rows are above
    PAIR_CAP, so no word is credited. The new costs occur in no removed line."""
    body = diff(table(300, 30), table(300, 900))
    start = time.perf_counter()
    words = changed_words(body)
    assert changed_words(diff(table(1000, 30), table(1000, 31))) is None
    assert time.perf_counter() - start < 1
    assert words.splitlines() == [str(900 + i % 7) for i in range(300)]


def test_changed_words_credits_no_word_above_the_cap(monkeypatch):
    """A moved line does not count toward PAIR_CAP; above it no word is credited."""
    body = diff(["Book the hall", "x", "Pay the band"], ["Pay the band", "x", "Book the barn"])
    monkeypatch.setattr(cards_b_diff, "PAIR_CAP", 2)
    assert changed_words(body) == "barn"
    monkeypatch.setattr(cards_b_diff, "PAIR_CAP", 1)
    assert changed_words(body) is None


@pytest.mark.parametrize(
    "weak,strong", [("dis_9", "dis_10"), ("dil_1", "dil_9"), ("dil_6", "dil_7")]
)
def test_nested_praise_keeps_the_stronger_step_and_refills_in_order(weak, strong):
    rows = [
        Step(weak, "yes", ("M2",), "medium"),
        Step("other", "yes", ("M1",), "hard"),
        Step(strong, "yes", ("M2", "M2"), "medium"),
        Step("last", "yes", ("M3",), "easy"),
    ]
    assert pick_did_well(rows) == ["other", strong, "last"]


@pytest.mark.parametrize(
    "left,right",
    [
        ((), ()),
        (("M1",), ()),
        (("M1",), ("M2",)),
        (("M1",), ("M1", "M2")),
        (("M1", "M2"), ("M1",)),
        (("F1", "F2"), ("F2", "F1")),
    ],
)
def test_nested_praise_requires_a_single_shared_act(left, right):
    rows = [Step("dil_6", "yes", left, "easy"), Step("dil_7", "yes", right, "easy")]
    assert pick_did_well(rows) == ["dil_6", "dil_7"]


def test_nested_praise_requires_credit_and_does_not_collapse_the_whole_chain():
    rows = [Step(key, "yes", ("M1",), "easy") for key in ("dis_8", "dis_9", "dis_10")]
    assert pick_did_well(rows) == ["dis_8", "dis_10"]
    rows[-1] = Step("dis_10", "cannot_assess", ("M1",), "easy")
    assert pick_did_well(rows) == ["dis_8", "dis_9"]


@pytest.mark.parametrize(
    "ranked,expected",
    [
        (["a", "b", "dil_6", "dil_7"], ["a", "b", "dil_7"]),
        (["a", "b", "dil_6", "c", "dil_7"], ["a", "b", "dil_7"]),
        (["dil_6", "dil_7", "dil_1", "x", "y", "dil_9"], ["dil_7", "x", "dil_9"]),
        (["dil_1", "x", "dil_6", "dil_7", "y", "dil_9"], ["x", "dil_7", "dil_9"]),
    ],
)
def test_nested_praise_keeps_each_stronger_partner_at_the_limit(ranked, expected):
    acts = {"dil_6": "M1", "dil_7": "M1", "dil_1": "M2", "dil_9": "M2"}
    rows = [Step(key, "yes", (acts.get(key, f"M{i + 3}"),), "easy") for i, key in enumerate(ranked)]
    assert pick_did_well(rows) == expected


def test_nested_praise_preserves_distinct_actions_at_the_limit():
    rows = [
        Step("dil_6", "yes", ("M1",), "hard"),
        Step("dil_7", "yes", ("M2",), "hard"),
        Step("dil_1", "yes", ("M3",), "medium"),
        Step("other", "yes", ("M4",), "medium"),
        Step("dil_9", "yes", ("M3",), "easy"),
    ]
    assert pick_did_well(rows) == ["dil_6", "dil_7", "dil_9"]
