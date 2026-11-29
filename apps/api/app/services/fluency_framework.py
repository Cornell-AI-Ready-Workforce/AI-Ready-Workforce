"""AI-fluency framework: the six dimensions behind the candidate debrief.

Dakan & Feller's 4D AI Fluency framework (Delegation, Description,
Discernment, Diligence) plus Adaptive Flexibility (foundational) and
Deliver (final deliverable quality). The framework keys are shared by
every generator-minted assessment rubric.

All copy in this module is candidate-facing: skill-forward, actionable,
and free of task-specific assumptions, dataset ground truth, and internal
instrumentation vocabulary.
"""

from dataclasses import dataclass

@dataclass(frozen=True)
class FluencyDimension:
    key: str
    label: str
    definition: str
    # Short gloss shown after the label on the candidate feedback page.
    subtitle: str = ""


FLUENCY_DIMENSIONS: tuple[FluencyDimension, ...] = (
    FluencyDimension(
        key="delegation",
        label="Delegation",
        definition="Deciding what the AI should handle and what stays yours.",
        subtitle="Choosing what to ask AI to do",
    ),
    FluencyDimension(
        key="description",
        label="Description",
        definition="Briefing the AI clearly — goal, context, and what a good answer must include.",
        subtitle="Giving clear instructions and context",
    ),
    FluencyDimension(
        key="discernment",
        label="Discernment",
        definition=(
            "Critically evaluating AI output against the actual evidence before it ships."
        ),
        subtitle="Judging the AI’s responses critically",
    ),
    FluencyDimension(
        key="diligence",
        label="Diligence",
        definition="Taking responsibility for what ships — every claim backed by checking you actually did.",
        subtitle="Verifying and improving the work",
    ),
    FluencyDimension(
        key="adaptive_flexibility",
        label="Adaptive Flexibility",
        definition="Taking feedback and adjusting to improve how you work.",
        subtitle="Adjusting your approach",
    ),
    FluencyDimension(
        # The key stays frozen for score payloads; the canonical label is shared
        # across display surfaces, and the subtitle is the task-neutral debrief gloss.
        key="deliver",
        label="Deliverable Quality",
        definition="Producing a decision-ready artifact for the audience it names.",
        subtitle="Producing decision-ready work",
    ),
)

FLUENCY_DEFINITIONS: dict[str, str] = {
    dim.key: dim.definition for dim in FLUENCY_DIMENSIONS
}


# These five keys define generated rubrics and the assessment export's expected dimensions.
# Adaptive Flexibility has no steps_v1 score.
FRAMEWORK_SCORED_KEYS: tuple[str, ...] = (
    "delegation",
    "description",
    "discernment",
    "diligence",
    "deliver",
)

ADAPTIVE_FLEXIBILITY_DEFINITIONS: dict[str, str] = {
    "ai_feedback": FLUENCY_DEFINITIONS["adaptive_flexibility"],
    "self_reflection": (
        "Adjusting to improve how you work from one task to the next."
    ),
}


def adaptive_flexibility_definition(feedback_condition: str) -> str:
    try:
        return ADAPTIVE_FLEXIBILITY_DEFINITIONS["ai_feedback" if feedback_condition == "ai_feedback_chat" else feedback_condition]
    except KeyError as exc:
        raise ValueError(
            f"unsupported feedback condition: {feedback_condition}"
        ) from exc
