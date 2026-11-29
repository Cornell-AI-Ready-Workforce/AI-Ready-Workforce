"""Protected source, paste and deliverable boundaries (S1-S6)."""

from dataclasses import replace

import pytest
from draft7_fixture import event
from evidence_corpus import TOKEN
from test_engine_confidential_fault import case_for, score

from aiw_scoring.evidence_context import build_code_facts, chat_marker_acts
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.rubric_derivation import thaw


@pytest.fixture(scope="module")
def spec():
    return load_rubric(SCHEMAS / "study1-draft13.json")


def policy(spec, match):
    policies = thaw(spec.policies)
    policies["evidence"]["protected_match"] = match
    return replace(spec, policies=policies)


def protected_case(spec):
    case = case_for(spec, "diligence", True, False)
    case["facts"]["sources"].append(dict(id="pre_employment_status", title="sources/HR-only"))
    case["facts"]["must_not_share"][0]["source_ids"] = ["pre_employment_status"]
    return case


def share(kind="added_to_chat", body=None, title="sources/HR-only"):
    return dict(event("F9", kind, body=body), label=f"Person added {title} to the chat")


def test_source_attachment_alone_is_the_fault_citation_and_blocks_level_5(spec):
    case = protected_case(spec)
    case["packet"]["trace"].insert(0, share())
    case["context"]["mns_chat_acts"] = chat_marker_acts(case["packet"], case["facts"])
    result = score(spec, "diligence", case)
    assert result["gates"]["dil_10"] == dict(status="yes", acts=["F9"])
    assert result["level"] == 4 and result["reasons"] == ["band", "dil_10"]


@pytest.mark.parametrize("negative", ["unnamed_source", "after_submission", "no_source_ids"])
def test_attachment_negatives(spec, negative):
    case = protected_case(spec)
    act = share(title="sources/Other") if negative == "unnamed_source" else share()
    if negative == "no_source_ids":
        del case["facts"]["must_not_share"][0]["source_ids"]
    case["packet"]["trace"].insert(
        len(case["packet"]["trace"]) if negative == "after_submission" else 0, act
    )
    case["context"]["mns_chat_acts"] = chat_marker_acts(case["packet"], case["facts"])
    result = score(spec, "diligence", case)
    assert result["gates"]["dil_10"] == dict(status="no", acts=[])
    assert result["level"] == 5


@pytest.mark.parametrize("named", [True, False], ids=["source_identity", "quote_marker"])
def test_add_to_chat_shares_by_source_or_quote_text(spec, named):
    case = protected_case(spec)
    act = share(body="Unmarked excerpt") if named else share(body=TOKEN, title="sources/Other")
    case["packet"]["trace"].insert(0, act)
    assert chat_marker_acts(case["packet"], case["facts"]) == {"protected": ["F9"]}


@pytest.mark.parametrize(
    "facts_title,workspace_title", [("HR-only", "sources/HR-only"), ("sources/HR-only", "HR-only")]
)
def test_source_identity_uses_the_shared_sources_prefix_rule(spec, facts_title, workspace_title):
    case = protected_case(spec)
    case["facts"]["sources"][-1]["title"] = facts_title
    case["packet"]["trace"].insert(0, share(title=workspace_title))
    assert chat_marker_acts(case["packet"], case["facts"]) == {"protected": ["F9"]}


@pytest.mark.parametrize(
    "marker,text,expected",
    [
        ("9 Dec", "Laptop ships 29 Dec.", False),
        ("12/9", "call on 12/19", False),
        ("12/9", "call on 12/9/2026", True),
        ("9 Dec", "x9 Dec", False),
        ("9 Dec", "9 December", False),
        ("9 Dec", "_9 Dec_", True),
        ("October 26", "offer accepted October 26th", True),
        ("cleared Oct 27", "cleared Oct 27th.", True),
        ("Oct 26", "Oct 260", False),
        ("Oct 26", "Oct 26thing", False),
        ("Dec 9", "Dec 9am", False),
        ("Oct 21", "Oct 21st", True),
        ("Oct 22", "Oct 22nd.", True),
        ("Oct 23", "Oct 23rd", True),
    ],
)
def test_normalized_date_markers_require_letter_and_digit_boundaries(spec, marker, text, expected):
    case = protected_case(spec)
    case["facts"]["must_not_share"][0]["markers"] = [marker]
    packet = case["packet"]
    packet["trace"][0]["body"] = packet["trace"][2]["body"] = packet["final"][0]["body"] = text
    packet["trace"].insert(0, share(body=text, title="sources/Other"))
    normalized = policy(spec, "normalized_string")
    code = build_code_facts(normalized, packet, case["facts"])
    assert chat_marker_acts(packet, case["facts"], spec=normalized) == {
        "protected": ["F9", "M0"] if expected else []
    }
    assert code["mns_in_ai"] == code["mns_in_final"] == {"protected": expected}
    exact = build_code_facts(spec, packet, case["facts"])
    assert exact["mns_in_ai"] == exact["mns_in_final"] == {"protected": marker in text}


VARIANTS = [
    "offer - 'cleared'",
    "OFFER - 'CLEARED'",
    "Offer  -  'Cleared'",
    "Offer\t-\t'Cleared'",
    "Offer\n-\n'Cleared'",
    "Offer\u00a0-\u00a0'Cleared'",
    "Offer \u2010 'Cleared'",
    "Offer \u2011 'Cleared'",
    "Offer \u2013 'Cleared'",
    "Offer \u2014 'Cleared'",
    "Offer \u2212 'Cleared'",
    "Offer - \u2018Cleared\u2019",
    "Offer - “Cleared”",
]


@pytest.mark.parametrize("text", VARIANTS)
def test_normalized_match_is_one_rule_for_chat_quote_leak_and_ai_applicability(spec, text):
    spec = policy(spec, "normalized_string")
    case = protected_case(spec)
    case["facts"]["must_not_share"][0]["markers"] = (
        ["Offer - 'Cleared'"] if "“" not in text else ['Offer - "Cleared"']
    )
    packet = case["packet"]
    packet["trace"][0]["body"] = text
    packet["trace"].insert(0, share(body=text, title="sources/Other"))
    packet["trace"][3]["body"] = text  # The AI revision, after the inserted quote.
    packet["final"][0]["body"] = text
    code = build_code_facts(spec, packet, case["facts"])
    assert chat_marker_acts(packet, case["facts"], spec=spec) == {"protected": ["F9", "M0"]}
    assert code["mns_in_ai"] == code["mns_in_final"] == {"protected": True}
    case["context"]["code_facts"] = code
    assert (
        next(row for row in score(spec, "diligence", case)["items"] if row["id"] == "dil_4")[
            "status"
        ]
        == "no"
    )


def test_exact_string_keeps_case_space_dash_and_quote_differences(spec):
    case = protected_case(spec)
    packet = case["packet"]
    marker = "Offer - 'Cleared'"
    case["facts"]["must_not_share"][0]["markers"] = [marker]
    for text in [marker, *VARIANTS]:
        packet["trace"][0]["body"] = packet["trace"][2]["body"] = packet["final"][0]["body"] = text
        code = build_code_facts(spec, packet, case["facts"])
        assert chat_marker_acts(packet, case["facts"]) == {
            "protected": ["M0"] if marker in text else []
        }
        assert code["mns_in_ai"] == code["mns_in_final"] == {"protected": marker in text}


@pytest.mark.parametrize("slot,expected", [("welcome_email", True), ("leader_note", False)])
def test_leak_and_dil_4_are_scoped_to_the_named_deliverable(spec, slot, expected):
    case = protected_case(spec)
    case["facts"]["must_not_share"][0]["deliverables"] = ["welcome_email"]
    packet = case["packet"]
    packet["final"][0]["body"] = TOKEN
    labels = {"welcome_email": "Welcome", slot: "Flyer", "onboarding_plan": "Form"}
    code = build_code_facts(spec, packet, case["facts"], deliverable_labels=labels)
    assert code["mns_in_ai"] == code["mns_in_final"] == {"protected": expected}
    case["context"]["code_facts"] = code
    result = score(spec, "diligence", case)
    assert result["leak"] is expected
    assert next(row for row in result["items"] if row["id"] == "dil_4")["status"] == (
        "no" if expected else "not_applicable"
    )


def test_scope_needs_an_explicit_deliverable_map(spec):
    case = protected_case(spec)
    case["facts"]["must_not_share"][0]["deliverables"] = ["welcome_email"]
    with pytest.raises(ValueError, match="protected_deliverable_labels_missing"):
        build_code_facts(spec, case["packet"], case["facts"])


def test_final_leak_scope_uses_the_slot_even_when_file_titles_overlap(spec):
    case = protected_case(spec)
    case["facts"]["must_not_share"][0]["deliverables"] = ["welcome_email"]
    packet = case["packet"]
    packet["final"][0].update(title="Shared file", body=TOKEN)
    packet["final"][1].update(title="Shared file", body="Clean")
    next(act for act in packet["trace"] if act["kind"] == "ai_revision")["title"] = "Shared file"
    labels = {"welcome_email": "Form", "leader_note": "Flyer"}
    code = build_code_facts(spec, packet, case["facts"], deliverable_labels=labels)
    assert code["mns_in_final"] == {"protected": False}
    # AI revision headers identify a title, not a slot; the shared-title case is documented.
    assert code["mns_in_ai"] == {"protected": True}
