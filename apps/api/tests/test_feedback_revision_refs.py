"""An exact quotation of a submitted document and the person's edits are different evidence."""

from types import SimpleNamespace

import pytest

from app.services import feedback_assistant as feedback
from app.services import steps_chat
from steps_chat_bundle import steps_chat_bundle
from test_feedback_assistant import CONTEXT, ObservedSmoke, tip


def _edited_file():
    data = steps_chat_bundle()
    final, other = data["final_files"]
    retained = final["text"]
    preceding = data["messages"][0]["body"]
    following = other["text"]
    revisions = [
        dict(artifact_id=final["artifact_id"], revision_id="r1", parent_revision_id=None, created_by_actor="assistant",
             created_from_changeset_id="cs", created_at=data["messages"][0]["created_at"], content=retained),
        dict(artifact_id=final["artifact_id"], revision_id=final["revision_id"], parent_revision_id="r1",
             created_by_actor="candidate", creation_reason="candidate_edit", created_at=data["messages"][1]["created_at"],
             content="\n".join((preceding, retained, following))),
    ]
    data["final_files"][0], = steps_chat._final_files([final], revisions)
    data["revisions"] = steps_chat._revisions(
        SimpleNamespace(events=[], artifact_revisions=revisions), data["messages"], data["sources"], data["final_files"],
    )
    return data, retained


@pytest.mark.parametrize("source_id", ["plan", "r2"])
@pytest.mark.parametrize("quote", ["retained", "joined_additions"])
def test_checker_verifies_a_document_quote_against_the_document(source_id, quote):
    data, retained = _edited_file()
    additions = data["revisions"][-1]["added_lines"]
    text = retained if quote == "retained" else additions
    assert (text in data["final_files"][0]["text"]) == (quote == "retained")
    ref = dict(source_id=source_id, exact_span=text, claim_field="meaning_supported")

    def cite(purpose, payload):
        assert purpose.endswith("_check")
        payload["checks"][0]["evidence_refs"] = [ref]

    provider = ObservedSmoke(cite)
    item = tip(move_id="dis_1", message=retained)
    accepted, ledger = feedback.validate_and_repair_tips([item], data, provider, CONTEXT, [])
    assert not feedback.valid_ref(ref, data, candidate=True)
    if quote == "retained":
        assert accepted == [item] and len(provider.calls) == 1
    else:
        assert not accepted and len(provider.calls) == 2
        assert ledger[0]["final_failures"] == ["check_reference"]


def test_checker_and_repair_can_cite_an_earlier_revision():
    data, text = _edited_file()
    ref = dict(source_id="r1", exact_span=text, claim_field="meaning_supported")

    def request_repair(purpose, payload):
        if purpose.endswith("_check"):
            payload["checks"][0]["evidence_refs"] = [ref]
            if len(provider.calls) == 1:
                payload["checks"][0]["rule_met"] = "fail"
        else:
            payload["tips"][0].update(message=text, fact_refs=[dict(ref, claim_field="message")])

    provider = ObservedSmoke(request_repair)
    item = tip(move_id="dis_1", message=text)
    accepted, ledger = feedback.validate_and_repair_tips([item], data, provider, CONTEXT, [])
    assert ledger[0]["status"] == "repaired" and accepted[0].fact_refs[0].source_id == "r1"
    check, repair, recheck = (call[2] for call in provider.calls)
    assert check["system_message"] == recheck["system_message"]


def test_a_visible_draft_can_support_a_number_without_crediting_its_last_editor():
    data = steps_chat_bundle()
    plan, email = data["final_files"]
    original = plan["text"]

    def revision(rid, parent, actor, reason, text, second):
        return dict(artifact_id=plan["artifact_id"], revision_id=rid, parent_revision_id=parent,
                    created_by_actor=actor, creation_reason=reason, content=text,
                    created_at=f"2026-10-01T12:00:0{second}+00:00")

    revisions = [
        revision("r0", None, "assistant", "import", original, 0),
        revision("r1", "r0", "candidate", "candidate_edit", original + "\n" + email["text"], 3),
        revision("r2", "r1", "candidate", "candidate_edit", data["sources"][0]["text"], 8),
    ]
    plan.update(steps_chat._final_files([plan], revisions)[0])
    data["revisions"] = steps_chat._revisions(
        SimpleNamespace(events=[], artifact_revisions=revisions), data["messages"], data["sources"], data["final_files"],
    )
    earlier, final = data["revisions"]
    assert earlier["revision_id"] == "r1" and original not in earlier["added_lines"]
    assert final["revision_id"] == "r2" and original not in plan["text"]
    ref = dict(source_id="r1", exact_span=original, claim_field="message")
    assert feedback.valid_ref(ref, data, fact=True) and not feedback.valid_ref(ref, data, candidate=True)
    item = tip(move_id="dis_1", message=f'Is this true? "{original}"', fact_refs=[ref])
    provider = ObservedSmoke()
    checked, _ = feedback.validate_and_repair_tips([item], data, provider, CONTEXT, [])
    assert checked == [item] and [call[0] for call in provider.calls] == ["feedback_assistant_tip_check"]
    assert "unsupported_token" in feedback.local_tip_failures(item, data | {"revisions": [final]})


@pytest.mark.parametrize("first_actor", ["assistant", "system"])
def test_edit_does_not_turn_an_inherited_phrase_into_the_persons_words(first_actor):
    inherited = "Inspect the return labels"
    _assert_edit_spans(inherited + " on Monday.", inherited + " on Friday.", inherited, ["Friday"], first_actor)


def _assert_edit_spans(before, after, inherited, added, first_actor):
    from test_feedback_chat import generate, reply

    data = steps_chat_bundle()
    final = data["final_files"][0]
    revisions = [
        dict(artifact_id=final["artifact_id"], revision_id="r1", parent_revision_id=None,
             created_by_actor=first_actor, created_from_changeset_id="cs" if first_actor == "assistant" else None,
             created_at=data["messages"][0]["created_at"], content=before),
        dict(artifact_id=final["artifact_id"], revision_id="r2", parent_revision_id="r1",
             created_by_actor="candidate", creation_reason="candidate_edit", created_at=data["messages"][1]["created_at"],
             content=after),
    ]
    data["final_files"][0], = steps_chat._final_files([final], revisions)
    data["revisions"] = steps_chat._revisions(
        SimpleNamespace(events=[], artifact_revisions=revisions), data["messages"], data["sources"], data["final_files"],
    )
    for reader in ("chat", "tips"):
        visible = feedback.feedback_reader_input(data, reader=reader)["revisions"][-1]
        assert all(span in visible["added_lines"] for span in added)
        assert set(visible) == {"revision_id", "created_at", "artifact_id", "parent_revision_id",
                                "created_by_actor", "added_lines", "content_ref"}
    for span in [*added, inherited]:
        ref = dict(source_id="r2", exact_span=span, claim_field="answer")
        answer = reply(f'The document says "{span}".')
        answer.update(review_kind="move_label", flagged_move_id="del_6", evidence_refs=[ref])
        result = generate(answer, data)
        assert result.status == "delivered" and feedback.valid_ref(ref, data, fact=True)
        assert feedback.valid_ref(ref, data, candidate=True) is (span in added)
        assert result.reply.review_kind == ("move_label" if span in added else None)


@pytest.mark.parametrize("before,reason,expected", [
    ("Label retained. Schedule a meeting in the office.", "candidate_edit", "Package will ship on Friday for pickup."),
    ("An earlier draft.", "candidate_restore", ""),
    (None, "candidate_edit", ""),
])
def test_chat_preserves_sentence_exclusions_and_requires_an_available_parent(before, reason, expected):
    data = steps_chat_bundle()
    after = "Label retained. Package will ship on Friday for pickup."
    revisions = [
        dict(artifact_id="file", revision_id="start", created_by_actor="system", content=before,
             created_at=data["messages"][0]["created_at"]),
        dict(artifact_id="file", revision_id="end", created_by_actor="candidate", creation_reason=reason,
             content=after, parent_revision_id="start", created_at=data["messages"][1]["created_at"]),
    ]
    edit, = steps_chat._revisions(SimpleNamespace(events=[], artifact_revisions=revisions), [], [], [])
    assert edit["added_lines"] == expected
    assert edit["content"] == after


@pytest.mark.parametrize("before,after,inherited,added", [
    ("Guests need badges — retain wet goods only in the main room by midday",
     "Guests need badges — I independently checked whether a larger group could join next Monday instead.",
     "Guests need badges", ["I independently checked whether a larger group could join next Monday"]),
    ("Display index for several older products | no open flames | count all boxes again",
     "Changed freight route | no open flames | assigned new contacts for each depot",
     "no open flames", ["Changed freight route", "assigned new contacts"]),
    ("Long opening description with additional inventory cost cap 340 and delivery details below",
     "Weekly budget update cost cap 340 print alternate copies for two departments",
     "cost cap 340", ["Weekly budget update", "print alternate copies"]),
    ("Deposit 340\nUse the room on floor 120", "Deposit 340\nUse the room on floor 340",
     "Use the room", ["340"]),
])
def test_chat_move_review_needs_a_new_span_even_when_most_of_the_line_changed(before, after, inherited, added):
    _assert_edit_spans(before, after, inherited, added, "system")


@pytest.mark.parametrize("before,after,inherited", [
    ("The safety inspection covered each appliance in the depot. Findings cover the past day.",
     "Each percentage shows the share of all 80 appliances in the depot with a new defect.", "in the depot"),
    ("In one category deliveries arrive late; results do not cover all regions.",
     "41 arrive in one category and 9 in two.", "in one category"),
])
def test_chat_accepts_a_new_statement_containing_a_retained_phrase(before, after, inherited):
    _assert_edit_spans(before, after, inherited, [after], "assistant")
