"""Run-arm vocabulary, shared by run policies and operator scenario assignment."""
from typing import Literal

FeedbackCondition = Literal["self_reflection", "ai_feedback", "ai_feedback_chat"]
ConditionAssignment = Literal["fixed", "randomized"]
