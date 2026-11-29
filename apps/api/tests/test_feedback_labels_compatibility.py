"""Feedback label contracts stay strict: a missing label is never supplied from stored data."""
import pytest

from app.services.feedback_assistant import feedback_reader_input
from app.services.feedback_labels import (
    feedback_labels_for_bundle, feedback_labels_from_flow_config, feedback_labels_from_snapshot, validated_feedback_labels)
from steps_chat_bundle import LABELS, steps_chat_bundle
from retired_rows import LEGACY, MOVES


def test_flow_config_labels_resolve_per_task():
    config = dict(deliverable_roles=dict(working_session_plan="primary", update_to_dana="email", update_to_yusuf="email"),
                  deliverable_labels=dict(working_session_plan="plan", update_to_dana="email", update_to_yusuf="note"),
                  primary_source_label="request email")
    # Each task labels its own slots (L547); two slots of one task with one role need one label.
    assert feedback_labels_from_flow_config(config, {"working_session_plan", "update_to_dana"}) == LABELS
    with pytest.raises(ValueError, match="^feedback_label_conflict:email$"):
        feedback_labels_from_flow_config(config, {"working_session_plan", "update_to_dana", "update_to_yusuf"})


@pytest.mark.parametrize("protocol", [MOVES, LEGACY, "steps_v1"])
def test_snapshot_without_labels_fails_explicitly(protocol, caplog):
    # Labels are per task (L547): the pack names the task's visible slots.
    materials = [dict(id=slot, metadata=dict(candidate_visible=True, deliverable=slot))
                 for slot in ("working_session_plan", "update_to_dana")]
    snapshot = dict(snapshot_version="1.0", flow_config=dict(scoring_protocol=protocol), pack=dict(materials=materials))
    with caplog.at_level("INFO"), pytest.raises(ValueError, match="^feedback_label_required:primary_label$"):
        feedback_labels_from_snapshot(snapshot)
    assert "feedback_labels_compatibility" not in caplog.text
    snapshot["flow_config"].update(deliverable_roles=dict(working_session_plan="primary", update_to_dana="email"),
        deliverable_labels=dict(working_session_plan="plan", update_to_dana="email"), primary_source_label="request email")
    assert feedback_labels_from_snapshot(snapshot) == LABELS


@pytest.mark.parametrize("version, labels", [
    ("steps_chat_v1", None), ("feedback_v1", None), ("feedback_v2", {"primary_label": "plan"})])
def test_bundle_missing_labels_fails_explicitly(version, labels, caplog):
    data = steps_chat_bundle()
    data["version"] = version
    data.pop("feedback_labels")
    if labels is not None:
        data["feedback_labels"] = labels
    with caplog.at_level("INFO"):
        with pytest.raises(ValueError, match="^feedback_label_required:"):
            feedback_labels_for_bundle(data)
        for reader in ("tips", "chat"):
            with pytest.raises(ValueError, match="^feedback_label_required:"):
                feedback_reader_input(data, reader=reader)
    assert "feedback_labels_compatibility" not in caplog.text


@pytest.mark.parametrize("value", ["{email_label}"])
def test_label_with_braces_is_rejected(value):
    with pytest.raises(ValueError, match="^feedback_label_braces:primary_label$"):
        validated_feedback_labels({**LABELS, "primary_label": value})
