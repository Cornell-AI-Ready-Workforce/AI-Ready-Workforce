"""Acceptance gate for separately ratified feedback constants and the platform intro cut.

The PI wording comparison of the legacy debrief renderer retired with the legacy and moves_v1 scorers (L539).
The fixed platform intro pair was superseded by the user's 2026-07-26 candidate-surface cut T1.
"""

from pathlib import Path

from app.services.fluency_framework import FLUENCY_DIMENSIONS

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CANDIDATE_FEEDBACK_VIEW = (
    _REPO_ROOT
    / "apps"
    / "app"
    / "components"
    / "candidate"
    / "session-feedback-view.tsx"
)
_RATIFIED_DELIVERABLE_QUALITY_SUBTITLE = "Producing decision-ready work"


def test_candidate_feedback_platform_intro_matches_user_cut_t1() -> None:
    source = _CANDIDATE_FEEDBACK_VIEW.read_text(encoding="utf-8")

    assert "FEEDBACK_INTRO_A1" not in source
    assert "FEEDBACK_INTRO_A2" not in source
    # The owner removed the framework intro line on 2026-08-31:
    # the feedback view renders no framework framing on either attempt.
    assert "FRAMEWORK_INTRO_A1" not in source
    assert "FRAMEWORK_INTRO_A2" not in source
    assert "Scored on the 4D AI fluency framework" not in source
    assert "survey files" not in source


def test_ratified_debrief_constants_are_pinned_independently_of_pi_doc() -> None:
    subtitles = {dimension.key: dimension.subtitle for dimension in FLUENCY_DIMENSIONS}
    assert subtitles["deliver"] == _RATIFIED_DELIVERABLE_QUALITY_SUBTITLE
