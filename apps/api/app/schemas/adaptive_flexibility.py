"""The Adaptive Flexibility card of a Task 2 debrief (adaptive_flexibility_v3).

A steps_v1 card holds steps (L505): up to 2 steps that were no in Task 1 and yes in Task 2,
each by its plain question, and steps_line, the L533 sentence that names them (null with no
step). These models left contracts.py so that the steps field did not grow it (file size
baseline).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class AdaptiveStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str
    name: str


class _AdaptiveFlexibilityResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["generating", "ready", "failed"]
    failure_code: str | None = None
    af_line: str | None = None
    level: Literal["minimal", "moderate", "strong"] | None = None
    level_label: str | None = None
    level_status: Literal["generating", "ready", "failed", "not_applicable"] | None = None
    explanation: str | None = None


class AdaptiveFlexibilityV3(_AdaptiveFlexibilityResult):
    definition: str
    subtitle: str
    # steps_v1 only (L505, L533): a steps card always sends both, steps_line as null with no step.
    steps: list[AdaptiveStep] | None = None
    steps_line: str | None = None
