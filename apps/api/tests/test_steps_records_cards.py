"""A served steps_v1 Task 1 row: the Task 2 mask reads the writer B cards the person saw (S11, G3)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from aiw_scoring.packets import FEEDBACK_MARK

from app.db.session import SessionLocal
from app.models.entities import FeedbackChatMessageModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.models.workspace import CandidateWorkspaceArtifactRevisionModel
from app.schemas.contracts import ScoreResult
from app.services import feedback_instances
from app.services.feedback_instances import serve_feedback_instance
from retired_rows import MOVES
from test_score_protocols import record, steps_result
from test_steps_records import CHAT, REPORT, SEED, _inputs, _packet, _refusal, _score, _update, pair  # noqa: F401


def _line(line, quote):
    return {"move_id": None, "line": line, "quote": quote, "observation": None, "why": "It sets the plan.",
            "try_message": None, "is_top_tip": False, "line_id": "des_1"}


SECTIONS = [
    {"key": "delegation", "did_well": [_line(REPORT, CHAT)], "improve": []},
    {"key": "description", "did_well": [], "improve": [_line("Name the deadline in the first message.", None)]},
]
TOP_TIP = {"line": "Name the deadline in the first message."}


def _steps_task1(pair, *, served_run=None):  # noqa: F811
    """Replace the moves_v1 Task 1 row with a served steps_v1 row and serve its cards."""
    _update(pair["t1"], ScoreRunModel, is_current=False)
    with SessionLocal.begin() as db:
        run_id = _score(db, pair["t1"], protocol="steps_v1", session_record=record())
        db.query(FeedbackChatMessageModel).filter(FeedbackChatMessageModel.session_id == pair["t1"]).delete()
        # Assessment run sessions retain served content; the fixture session does not opt in by default.
        row = db.get(SessionModel, pair["t1"])
        row.policy = {**row.policy, "raw_content_opt_in": True}
    score = ScoreResult.model_validate(steps_result(session_id=pair["t1"])).model_copy(
        update={"score_run_id": UUID(served_run or run_id)}
    )
    debrief = {"scoring_protocol": "steps_v1", "fluency_sections": SECTIONS, "top_tip": TOP_TIP}
    content = {"text": "Delegation: 4", "debrief": debrief}
    serve_feedback_instance(
        session_id=UUID(pair["t1"]), tenant_id="tenant_a", score=score, feedback_condition="ai_feedback", content=content
    )
    return run_id


def test_task2_masks_the_served_cards_and_keeps_their_quotes(pair):  # noqa: F811
    _steps_task1(pair)
    records, context = _inputs(pair["t2"])
    assert context.session_record == {
        "cards": {section["key"]: {"did_well": section["did_well"], "improve": section["improve"]} for section in SECTIONS},
        "top_tip": TOP_TIP,
    }
    text = _packet(records, context)
    # The card line is masked; its quote (CHAT) is the person's own words and stays.
    assert f"Please {FEEDBACK_MARK} and also {CHAT} now. Then {SEED}." in text
    assert REPORT not in text and text.count(FEEDBACK_MARK) == 1


def test_cards_of_another_run_are_refused(pair):  # noqa: F811
    _steps_task1(pair, served_run=str(uuid4()))
    assert _refusal(pair["t2"]) == "steps_task1_cards_run_mismatch"


def test_cards_whose_content_is_gone_are_refused(pair, monkeypatch):  # noqa: F811
    _steps_task1(pair)
    monkeypatch.setattr(feedback_instances, "read_feedback_content", lambda **_kwargs: None)
    assert _refusal(pair["t2"]) == "steps_task1_cards_unavailable"


def test_a_self_reflection_task1_masks_no_report(pair):  # noqa: F811
    _update(pair["t1"], ScoreRunModel, is_current=False)
    with SessionLocal.begin() as db:
        _score(db, pair["t1"], protocol="steps_v1", session_record=record())
        row = db.get(SessionModel, pair["t1"])
        row.policy = {**row.policy, "feedback_condition": "self_reflection"}
    records, context = _inputs(pair["t2"])
    assert context.session_record is None
    assert REPORT in _packet(records, context)


@pytest.mark.parametrize("protocol", [MOVES, "steps_v1"])
def test_a_purged_task1_revision_is_refused(pair, protocol):  # noqa: F811
    if protocol == "steps_v1":
        _steps_task1(pair)
    _update(pair["t1"], CandidateWorkspaceArtifactRevisionModel, content=None)
    assert _refusal(pair["t2"]) == "steps_task1_revision_purged"
