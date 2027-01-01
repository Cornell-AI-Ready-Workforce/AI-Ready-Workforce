"""The 10 card checks, one bad answer per sub-condition, on the description data block of A1.

Data block facts: M1 says "Draft the plan for the offsite."; M2 "The hall."; P1 is a person
act with no person_text; A1 is an AI act; the final plan reads "# Plan\\n1. Hall\\n2. Cost";
the facts hold choice c1 "Venue", condition T1 "Seats twelve" and calc "12 x 30".
"""

import difflib
import json
from copy import deepcopy

import fastjsonschema
import pytest
from cards_b_fixture import CardStub, build_world, evidence_block, good_answer, write

from aiw_scoring.cards_b_checks import check_names, validate_answer
from aiw_scoring.cards_b_diff import changed_words


@pytest.fixture(scope="module")
def block(tmp_path_factory):
    spec, session = build_world(tmp_path_factory.mktemp("checks"))
    stub = CardStub()
    write(spec, session, stub, max_workers=1)
    schema = json.loads(stub.bodies[0])["response_format"]["json_schema"]["schema"]
    return evidence_block(stub.bodies[0]), fastjsonschema.compile(schema)


def run(block, edit):
    data = deepcopy(block[0])
    answer = good_answer(data)
    raw = edit(answer, data)
    _, failures = validate_answer(json.dumps(answer) if raw is None else raw, data, block[1])
    return check_names(failures)


def well(**fields):
    return lambda answer, data: answer["card"]["did_well"][0].update(fields)


def nxt(**fields):
    return lambda answer, data: answer["card"]["next_step"].update(fields)


def says(text):
    return well(line=text)


def person(text, quote, person_text=None):
    """M1 wrote ``text`` (its person_text, unless given); the first did-well line quotes
    ``quote`` from it, the other none."""

    def edit(answer, data):
        act = next(act for act in data["acts"] if act["id"] == "M1")
        act.update(text=text, person_text=text if person_text is None else person_text)
        for line in answer["card"]["did_well"]:
            line["quote"] = None
        answer["card"]["did_well"][0]["quote"] = quote

    return edit


def moved_and_edited(quote):
    """M1 holds a person edit that moved "Alpha beta" and added "delta" to it."""
    before, after = ["Alpha beta", "gamma"], ["gamma", "Alpha beta delta"]
    body = list(difflib.unified_diff(before, after, lineterm="", n=1))[2:]
    return person("\n".join(body), quote, changed_words(body))


def edited(before, after, quote):
    """M1 holds a person edit that replaced the line ``before`` with ``after``."""
    body = ["-" + before, "+" + after]
    return person("\n".join(body), quote, changed_words(body))


def source_adds(text, line):
    def edit(answer, data):
        data["sources"][0]["text"] += text
        answer["card"]["did_well"][0]["line"] = line

    return edit


def conflict(*refs):
    def edit(answer, data):
        rows = [dict(source_id=s, exact_span=span, claim_field="shows") for s, span in refs]
        answer["review_conflicts"] = [dict(step_id="des_1", claim_field="act", fact_refs=rows)]

    return edit


def steps_cite_none(answer, data):
    data["steps"][[s["step_id"] for s in data["steps"]].index("des_2")]["acts"] = []


def no_expected_next(answer, data):
    data["next_step"] = None


def raw(text):
    return lambda answer, data: text


def drop(key):
    return lambda answer, data: json.dumps({k: v for k, v in answer.items() if k != key})


CASES = {
    "good answer": (lambda answer, data: None, ()),
    "steps reversed": (lambda a, d: a["card"]["did_well"].reverse(), ("steps",)),
    "steps missing": (lambda a, d: a["card"]["did_well"].pop() and None, ("steps",)),
    "selection other": (nxt(step_id="des_6"), ("selection",)),
    "selection null": (lambda a, d: a["card"].update(next_step=None), ("selection",)),
    "selection unexpected": (no_expected_next, ("selection",)),
    "act not cited": (well(act_id="M2", quote=None), ("act",)),
    "act null when cited": (well(act_id=None, quote=None), ("act",)),
    "act when none cited": (steps_cite_none, ("act",)),
    "next act ai": (nxt(act_id="A1"), ("act",)),
    "next act unknown": (nxt(act_id="Z9"), ("act",)),
    "next act person": (nxt(act_id="M2", quote="The hall"), ()),
    "quote blank": (well(quote="   "), ("quote_field",)),
    "quote short": (well(quote="Dr"), ("quote_field",)),
    "quote short whole text": (person("$3", "$3"), ()),
    "quote short whole edit": (edited("Fee $8", "Fee $3", "$3"), ()),
    "quote short one of two edits": (person("$3\n12", "12"), ()),
    "quote short part of a line": (person("Set the fee to $3", "$3"), ("quote_field",)),
    "quote short absent": (person("$3", "$4"), ("quote_field",)),
    "quote blank line": (person("$3\n\n12", "\n"), ("quote_field",)),
    "quote absent": (well(quote="Drafts"), ("quote_field",)),
    "quote no person text": (nxt(act_id="P1", quote="Start"), ("quote_field",)),
    "quote email": (person("Mail a@b.co now", "a@b.co"), ("quote_field",)),
    "quote url": (person("See www.example.com now", "www.example.com"), ("quote_field",)),
    "quote hidden email": (person("Mail a@b.\u200bco now", "a@b.\u200bco"), ("quote_field",)),
    "quote bold email": (person("Mail a@**b.co now", "a@**b.co"), ("quote_field",)),
    "quote three": (well(quote="the"), ()),
    "quote moved words": (moved_and_edited("Alpha beta"), ("quote_field",)),
    "quote added word": (moved_and_edited("delta"), ()),
    "inline absent": (says('You wrote "absent words".'), ("inline_quote",)),
    "inline multiline absent": (
        says('You wrote "never written\nby this person".'),
        ("inline_quote",),
    ),
    "inline multiline final": (says('You wrote "1. Hall\n2. Cost".'), ()),
    "inline one of two absent": (
        says('You chose "Hall" and wrote "absent".'),
        ("inline_quote",),
    ),
    "inline touching": (says('You chose"Hall"there.'), ()),
    "inline curly absent": (says("You wrote \u201cabsent\u201d."), ("inline_quote",)),
    "inline curly": (says("You chose \u201cHall\u201d."), ()),
    "inline mixed absent": (says('You wrote \u201cabsent".'), ("inline_quote",)),
    "inline mixed": (says('You chose \u201cHall".'), ()),
    "inline reversed": (says("You chose \u201dHall\u201c."), ("inline_quote",)),
    "inline odd": (says('You chose "Hall.'), ("inline_quote",)),
    "inline single curly absent": (says("You wrote \u2018absent\u2019."), ("inline_quote",)),
    "inline single curly": (says("You chose \u2018Hall\u2019."), ()),
    "inline single absent": (says("You wrote 'absent'."), ("inline_quote",)),
    "inline single": (says("You chose 'Hall' first."), ()),
    "inline single open": (says("You chose \u2018Hall and more."), ("inline_quote",)),
    "inline single unclosed": (says("You chose 'Hall and more."), ("inline_quote",)),
    "inline single blank": (says("You wrote '   '."), ("inline_quote",)),
    "inline single lone": (says("You wrote it ' here."), ("inline_quote",)),
    "inline single padded": (says("You chose ' Hall'."), ("inline_quote",)),
    "inline single padded end": (says("You chose 'Hall '."), ("inline_quote",)),
    "inline right mark after space": (says("You chose \u2019Hall\u2019."), ("inline_quote",)),
    "inline backtick marks": (says("You chose ``Hall''."), ("inline_quote",)),
    "inline possessive after brackets": (says("You checked the (Hall)'s cost."), ()),
    "inline year": (says("You moved the Q3 '26 plan."), ()),
    "inline quote after a year": (
        says("You checked Q3 '26 and wrote 'absent seats'."),
        ("inline_quote",),
    ),
    "inline 3-digit quote absent": (says("You wrote '260 absent seats'."), ("inline_quote",)),
    "inline years after Q, H and FY": (
        says("You set Q3 '26, H2 '26 and FY '26 costs in the guests' list."),
        (),
    ),
    "inline 2-digit quote absent": (says("You set '12 seats' for the hall."), ("inline_quote",)),
    "inline right-mark 2-digit quote absent": (
        says("You set \u201912 seats\u2019 for the hall."),
        ("inline_quote",),
    ),
    "inline year with a right mark": (says("You moved the Q3 \u201926 plan."), ()),
    "inline 2-digit quote present": (
        source_adds(" Set 12 seats for the hall.", "You set '12 seats' for the hall."),
        (),
    ),
    "inline apostrophe after quote": (
        says("You checked the \"Venue\"'s cost and the guests' list."),
        (),
    ),
    "inline apostrophes": (says("You didn't skip the team's plan or the teams\u2019 notes."), ()),
    "inline guillemets": (says("You chose \u00abHall\u00bb."), ("inline_quote",)),
    "inline low-9": (says("You chose \u201eHall\u201c."), ("inline_quote",)),
    "inline blank": (says('You wrote "  ".'), ("inline_quote",)),
    "inline email": (
        source_adds(" Write to a@b.co.", 'You read "a@b.co".'),
        ("inline_quote",),
    ),
    "inline url": (
        source_adds(" See www.example.com.", 'You read "www.example.com".'),
        ("inline_quote",),
    ),
    "inline facts condition": (says('You checked "Seats twelve".'), ()),
    "inline facts calc": (says('You used "12 x 30".'), ()),
    "inline facts id": (says('You settled "c1".'), ("inline_quote",)),
    "inline try": (nxt(try_message='Ask "absent".'), ("inline_quote",)),
    "fact refs empty": (conflict(), ("fact_ref",)),
    "fact span empty": (conflict(("M1", "")), ("fact_ref",)),
    "fact source unknown": (conflict(("Z9", "Draft")), ("fact_ref",)),
    "fact span absent": (conflict(("M1", "absent")), ("fact_ref",)),
    "fact refs good": (
        conflict(
            ("M1", "Draft"),
            ("source-1", "twelve people"),
            ("plan", "1. Hall"),
            ("c1", "Venue"),
            ("T1", "Seats twelve"),
            ("req", "Synthetic requirement"),
            ("headcount", "12 people"),
        ),
        (),
    ),
    "empty line": (says("   "), ("empty",)),
    "empty try": (nxt(try_message=" "), ("empty",)),
    "null try": (nxt(try_message=None), ()),
    "finished in a quote": (well(why='It followed "Draft the plan for the offsite."'), ()),
    "finished in a curly quote": (says("You chose “The hall.”"), ()),
    "finished in a bracket": (well(why="It set the plan (and the summary.)"), ()),
    "finished question": (nxt(try_message="Where does the cost come from?"), ()),
    "rating level": (says("You reached level 4."), ("rating_words",)),
    "rating level-5": (says("It is Level-5 work."), ("rating_words",)),
    "rating five-level": (says("It is a five-level plan."), ("rating_words",)),
    "rating levels range": (says("It sits at levels 3-4."), ("rating_words",)),
    "rating digit-level": (says("It is a 5-level plan."), ("rating_words",)),
    "rating score": (says("You scored 4/5."), ("rating_words",)),
    "rating date": (says("You booked 3/5/2026, 2026/4/5 and 12/5."), ()),
    "rating in a quote": (
        source_adds(" Call Level 2 support.", 'You read "Level 2 support".'),
        (),
    ),
    "rating beside a quote": (
        source_adds(" Call Level 2 support.", 'You read "Level 2 support" at level 3.'),
        ("rating_words",),
    ),
    "rating in a nested quote": (
        source_adds(' Call "Hall" at level 2.', "You read 'Call \"Hall\" at level 2'."),
        (),
    ),
    "rating word as a quote": (
        source_adds(" The level is 4/5.", 'You reached "level" 5.'),
        ("rating_words",),
    ),
    "rating score as a quote": (
        source_adds(" The level is 4/5.", 'You scored "4/5" here.'),
        ("rating_words",),
    ),
    "rating level number as a quote": (
        source_adds(" Call level 9 now.", 'You reached "level 9".'),
        ("rating_words",),
    ),
    "rating level five as a quote": (
        source_adds(" The result is level five.", 'You reached "level five".'),
        ("rating_words",),
    ),
    "rating of as a quote": (
        source_adds(" It is Level 4 of 5 now.", 'You reached "Level 4 of 5".'),
        ("rating_words",),
    ),
    "rating out of as a quote": (
        source_adds(" It is level 4 out of 5 now.", 'You reached "level 4 out of 5".'),
        ("rating_words",),
    ),
    "rating roman numeral as a quote": (
        source_adds(" It is Level V now.", 'You reached "Level V".'),
        ("rating_words",),
    ),
    "rating in an absent quote": (says('You wrote "level 3".'), ("inline_quote", "rating_words")),
    "rating high-level": (says("You gave a high-level plan."), ()),
    "rating step id": (says("You met des_10."), ("rating_words",)),
    "rating hyphen step id": (says("You met Dil-9."), ("rating_words",)),
    "rating bare step id": (says("You met dis2."), ("rating_words",)),
    "shape not json": (raw("not json"), ("invalid_json_or_shape",)),
    "shape nan": (raw('{"card": NaN}'), ("invalid_json_or_shape",)),
    "shape missing key": (drop("review_conflicts"), ("invalid_json_or_shape",)),
    "shape extra key": (
        lambda a, d: json.dumps({**a, "confidence": 1}),
        ("invalid_json_or_shape",),
    ),
    "shape step enum": (well(step_id="des_99"), ("invalid_json_or_shape",)),
}


@pytest.mark.parametrize("case", list(CASES))
def test_each_check_condition(block, case):
    edit, expected = CASES[case]
    assert run(block, edit) == expected


@pytest.mark.parametrize(
    "edit, field",
    [
        # Issue #556: the lab served this why.
        (well(why="Opening the file let you read the AI's "), "card.did_well[0].why"),
        (says("You told the AI to take the seat count from"), "card.did_well[0].line"),
        (nxt(try_message="Where does the price come from"), "card.next_step.try_message"),
    ],
)
def test_unfinished_names_the_field(block, edit, field):
    data = deepcopy(block[0])
    answer = good_answer(data)
    edit(answer, data)
    _, failures = validate_answer(json.dumps(answer), data, block[1])
    assert failures == [{"field": field, "error": "unfinished"}]
