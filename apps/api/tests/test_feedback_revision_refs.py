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
    if quote == "retained":
        assert not feedback.valid_ref(ref, data, candidate=True)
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
    assert "earlier revisions" in check["system_message"] and "earlier revisions" in repair["system_message"]
    fields = check["response_schema"]["properties"]["checks"]["items"]["properties"]
    source = fields["evidence_refs"]["items"]["properties"]["source_id"]
    assert "earlier revisions" in source["description"]
    assert "earlier revisions" not in feedback.TipEvidenceRef.model_fields["source_id"].description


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
    assert feedback.local_tip_failures(item, data | {"version": "feedback_v2"}) == ["unsupported_token"]
