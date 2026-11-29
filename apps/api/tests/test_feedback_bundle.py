"""The two feedback readers project one frozen steps chat bundle."""
from copy import deepcopy

import pytest

from app.services.feedback_assistant import (Tip, evidence_texts, feedback_reader_input, feedback_response_schema,
                                             inline_schema, quote_texts)
from steps_chat_bundle import LABELS, steps_chat_bundle


def test_bundle_freezes_labels_for_every_reader():
    bundle = steps_chat_bundle()
    for reader in ("tips", "chat"):
        projected = feedback_reader_input(bundle, reader=reader)
        assert projected["feedback_labels"] == LABELS
        projected["feedback_labels"]["primary_label"] = "Changed reader label"
    assert bundle["feedback_labels"] == LABELS


@pytest.mark.parametrize("reader", ["tips", "chat"])
def test_feedback_readers_keep_step_rules_and_omit_retained_closest_message(reader):
    bundle = steps_chat_bundle()
    bundle["moves"][0]["closest_message"] = dict(message_id="c1", body="Draft the sign only.")
    snapshot = deepcopy(bundle)
    projected = feedback_reader_input(bundle, reader=reader)
    assert projected["moves"] == [{key: value for key, value in move.items() if key != "closest_message"}
                                  for move in snapshot["moves"]]
    assert bundle == snapshot


def test_tip_schema_offers_only_bundle_step_ids_and_plan_items():
    bundle = steps_chat_bundle()
    bundle["plan_items"] = [dict(item_id="date", verdict="wrong", evidence="date_set", conditions=[])]
    properties = feedback_response_schema(Tip, bundle)["properties"]
    assert properties["move_id"]["enum"] == ["des_1", "del_6", "dis_1", "dil_6", "dil_9"]
    assert properties["plan_item_id"]["enum"] == ["date", None]


def test_chat_reader_projects_reasons_shown_scores_and_served_feedback_only():
    bundle = steps_chat_bundle()
    bundle["judges"] = {"delegation": {"runs": [dict(level=1, reason="No evidence", quotes=["Draft the sign only."])]}}
    bundle["scores"]["delegation"]["level"] = 2
    bundle["scores"]["deliver"] = {"shown": 3}
    bundle["served_feedback"] = {"text": "EXACT_SERVED_TEXT", "cards": {}}
    snapshot = deepcopy(bundle)
    chat = feedback_reader_input(bundle, reader="chat")
    tips = feedback_reader_input(bundle, reader="tips")
    assert set(chat) == {"version", "rule_version", "task_version", "task_prompt", "feedback_labels", "messages", "sources",
                         "final_files", "revisions", "events", "moves", "prompt_labels", "plan_items", "judges", "scores",
                         "served_feedback"}
    assert chat["messages"] == tips["messages"] == snapshot["messages"]
    assert chat["sources"] == tips["sources"] == snapshot["sources"]
    assert chat["judges"] == {"delegation": {"runs": [dict(reason="No evidence", quotes=["Draft the sign only."])]}}
    assert chat["scores"] == {key: {"shown": value["shown"]} for key, value in snapshot["scores"].items() if key != "deliver"}
    assert chat["served_feedback"] == snapshot["served_feedback"]
    assert bundle == snapshot
    with pytest.raises(ValueError, match="^feedback_reader_invalid$"):
        feedback_reader_input(bundle, reader="cards")


def test_only_chat_projects_spreadsheet_sources_as_titles_without_mutating_bundle():
    bundle = steps_chat_bundle()
    bundle["sources"] = [
        dict(source_id="rooms", title="Rooms.xlsx", plain_title="Rooms", version="pack-v3", text="12 tables"),
        dict(source_id="bookings", title="bookings.CSV", plain_title="bookings", version="pack-v3", text="3 bookings"),
        dict(source_id="email", title="Request email", plain_title="Request email", version="pack-v3", text="14 tables"),
    ]
    snapshot = deepcopy(bundle)
    chat = feedback_reader_input(bundle, reader="chat")
    assert chat["sources"] == [{**source, "text": text} for source, text in
                               zip(snapshot["sources"], ("Rooms.xlsx", "bookings.CSV", "14 tables"))]
    assert feedback_reader_input(bundle, reader="tips")["sources"] == snapshot["sources"]
    assert bundle == snapshot


def test_evidence_texts_resolve_revision_content_refs_and_candidate_added_lines():
    bundle = steps_chat_bundle()
    bundle["revisions"] = [
        dict(revision_id="r1", artifact_id="linked-plan", created_by_actor="assistant", content_ref="r2"),
        dict(revision_id="r0", artifact_id="linked-plan", created_by_actor="candidate", content="Seed text.",
             added_lines="Added line."),
    ]
    texts = evidence_texts(bundle)
    assert texts["r1"] == ("The display has 10 books.", "assistant")
    assert texts["r0"] == ("Added line.", "candidate")
    assert {key: quote_texts(bundle)[key] for key in ("r1", "r0")} == {"r1": "The display has 10 books.", "r0": "Seed text."}


def test_inline_schema_preserves_properties_named_like_metadata():
    schema = inline_schema({"type": "object", "title": "Root", "properties": {
        key: {"type": "string", "title": "Label", "default": "", "format": "text"}
        for key in ("title", "format", "default")}})
    assert schema == {"type": "object", "properties": dict.fromkeys(("title", "format", "default"), {"type": "string"})}
