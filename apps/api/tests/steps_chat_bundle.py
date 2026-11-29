"""A hand-built steps_v1 feedback chat bundle, in the shape that steps_chat.steps_chat_record returns (L539).

Unit tests of the shared tip checks and chat reply checks use it in place of the retired moves_v1 bundle builder.
Each call returns a new copy.
"""
from copy import deepcopy

from aiw_scoring.engine_api import step_questions

from app.services.steps_chat import STEPS_CHAT_VERSION

LABELS = dict(primary_label="plan", email_label="email", primary_source_label="request email")
SOURCE_ID = "art-library-rules"


def _move(move_id, dimension, made, quote=None, **extra):
    return dict(move_id=move_id, dimension=dimension, made=made, quote=quote, rule=step_questions()[move_id], **extra)


_BUNDLE = dict(
    version=STEPS_CHAT_VERSION, rule_version="fixture", task_version="pack-v3", task_prompt="Prepare a library display.",
    feedback_labels=LABELS,
    messages=[dict(message_id="c1", role="candidate", body="Draft the sign only.", note=None,
                   created_at="2026-10-01T12:00:00+00:00", order=0),
              dict(message_id="a1", role="assistant", body="I updated the sign.", note=None,
                   created_at="2026-10-01T12:00:05+00:00", order=1)],
    sources=[dict(source_id=SOURCE_ID, title="library_rules.txt", plain_title="library rules",
                  text="The display can hold 12 books.", version="pack-v3")],
    final_files=[dict(slot_id="plan", artifact_id="linked-plan", revision_id="r2", text="The display has 10 books."),
                 dict(slot_id="email", artifact_id="linked-email", revision_id="r3", text="The display is proposed.")],
    revisions=[], events=[],
    moves=[_move("des_1", "description", True, "Draft the sign only."),
           _move("del_6", "delegation", False),
           _move("dis_1", "discernment", False),
           _move("dil_6", "diligence", False, final_review={"plan": [], "email": []}),
           _move("dil_9", "diligence", False)],
    prompt_labels=[], plan_items=[], judges={},
    scores={"description": {"shown": 3}, "delegation": {"shown": 2}, "discernment": {"shown": 2},
            "diligence": {"shown": 2}, "overall": {"shown": 2}},
    served_feedback=None,
)


def steps_chat_bundle():
    return deepcopy(_BUNDLE)


def steps_chat_record(bundle=None, *, setup=("c1",), later=()):
    """The chat record that feedback_chat reads: the bundle, the message windows and the served cards."""
    return dict(feedback_bundle=steps_chat_bundle() if bundle is None else bundle,
                scoring_evidence=dict(setup_prompt_ids=list(setup), later_prompt_ids=list(later)), cards={})
