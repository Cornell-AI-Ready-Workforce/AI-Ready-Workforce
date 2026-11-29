from __future__ import annotations

from collections.abc import Mapping
from typing import Any


CANDIDATE_WORKSPACE_RUNTIME = "candidate_workspace"
ASSESSMENT_SIMULATOR_ASSESSMENT_TYPES = frozenset(
    {
        "assessment_core_task_assessment_v1",
        "assessment_survey_signal_assessment_v1",
    }
)


def is_cowork_workspace_session(
    policy: Mapping[str, Any] | None,
) -> bool:
    """Mirror the candidate route's Cowork Workspace discriminator."""
    resolved_policy = policy if isinstance(policy, Mapping) else {}
    runtime = resolved_policy.get("workspace_runtime")
    assessment_type = resolved_policy.get("assessment_type")

    if assessment_type in ASSESSMENT_SIMULATOR_ASSESSMENT_TYPES:
        return False
    return runtime == CANDIDATE_WORKSPACE_RUNTIME
