// steps_v1 (AI Fluency Scorer) fixture debriefs, in the shape of
// apps/api/app/services/steps_feedback.py: the four process dimensions only
// (no Deliverable Quality, L489), an "N/5" level, writer B lines keyed by step
// id with no move and no observation, and on Task 2 a ready Adaptive
// Flexibility result with the code's change line, no level, the steps that
// went from no to yes, hardest first (L505), and the backend's sentence on them
// (L533). Arm 1 Task 1 reads the self-reflection status, not a debrief.

import type { AssessmentDebriefSnapshot } from "@/actions/assessment-runs"
import type {
  AssessmentDebrief,
  FeedbackCondition,
  FeedbackLine,
  FluencyDimensionSection,
  SelfReflectionDimension,
  SelfReflectionStatus,
} from "@/lib/aiw/types"

function line(stepId: string, overrides: Partial<FeedbackLine> & Pick<FeedbackLine, "line">): FeedbackLine {
  return { move_id: null, line_id: stepId, quote: null, observation: null, why: "", try_message: null, is_top_tip: false, ...overrides }
}

const DIMENSIONS: Omit<SelfReflectionDimension, "definition">[] = [
  { key: "delegation", label: "Delegation", subtitle: "Choosing what to ask AI to do" },
  { key: "description", label: "Description", subtitle: "Giving clear instructions and context" },
  { key: "discernment", label: "Discernment", subtitle: "Judging the AI’s responses critically" },
  { key: "diligence", label: "Diligence", subtitle: "Verifying and improving the work" },
]

const TASK1_LEVELS: Record<string, number> = { delegation: 3, description: 4, discernment: 2, diligence: 3 }
const TASK2_LEVELS: Record<string, number> = { delegation: 4, description: 4, discernment: 3, diligence: 4 }

const LINES: Record<string, Pick<FluencyDimensionSection, "did_well" | "improve">> = {
  delegation: {
    did_well: [line("del_2", { line: "You picked the supplier yourself and told the AI why.", quote: "Go with Quillhaven Freight Co. They ship on Mondays.", why: "The order email names your pick and your reason." })],
    improve: [line("del_5", { line: "Ask the AI to check the order sheet before you send it.", why: "The sheet went out with no check.", try_message: "Check the order sheet against the price list and list what differs." })],
  },
  description: {
    did_well: [line("des_1", { line: "You told the AI who reads the email.", quote: "Priya reads this on her phone between site visits.", why: "The draft opened with the delivery date." })],
    improve: [],
  },
  discernment: {
    did_well: [],
    improve: [line("dis_3", { line: "Follow up on the pallet count: get it fixed, or keep it and say why.", quote: "ok", why: "The final sheet still lists 14 pallets.", try_message: "Fix the pallet count in the order sheet, or tell me why 14 is right." })],
  },
  diligence: {
    did_well: [line("dil_2", { line: "You checked the unit price against the price list.", quote: "Is $3.40 the price on the list?", why: "The AI corrected it to $3.10." })],
    improve: [line("dil_6", { line: "Open the order sheet after the AI’s last change.", why: "The last change moved the delivery to Tuesday.", try_message: "Show me the final order sheet in full.", is_top_tip: true })],
  },
}

function stepsSections(levels: Record<string, number>, prior: Record<string, number> | null): FluencyDimensionSection[] {
  return DIMENSIONS.map((dimension) => ({
    ...dimension,
    ...LINES[dimension.key],
    definition: `What ${dimension.label} measures.`,
    score: levels[dimension.key] / 5,
    score_out_of_5: levels[dimension.key],
    ...(prior ? { prior_attempt_score: prior[dimension.key] / 5 } : {}),
  }))
}

// The plain names of dis_1 and dil_9 in step_questions.json.
export const STEPS_AF_NAMES = [
  "Questions an AI claim: asks whether it is true or where it comes from",
  "Names a source to check a thing that matters against",
]

// af_steps_line's sentence for dis_1 and dil_9 (steps_feedback.py, L533).
export const STEPS_LINE =
  "In this task you asked whether something the AI said was true or where it came from and checked a key detail against a source. In Task 1 you did neither."

export const STEPS_TOP_TIP = "Open the order sheet after the AI’s last change."

// adaptive_flexibility_definition in fluency_framework.py, per arm.
export const STEPS_AF_DEFINITION = "Taking feedback and adjusting to improve how you work."
export const STEPS_AF_ARM1_DEFINITION = "Adjusting to improve how you work from one task to the next."

function stepsDebrief(overrides: Partial<AssessmentDebrief>): AssessmentDebrief {
  return {
    session_id: "session-1",
    feedback_instance_id: null,
    feedback_condition: "ai_feedback",
    improvement_bonus: true,
    self_reflection_recorded: false,
    self_reflection_dimensions: [],
    self_reflection: null,
    overall_score: 0.6,
    overall_score_out_of_5: 3,
    run_id: "run-1",
    attempt_group_id: "group-1",
    attempt_index: 1,
    attempt_role: "baseline_evidence",
    source_session_id: null,
    source_pack_variant: null,
    participant_id: "participant-1",
    participant_email: "candidate@example.test",
    fluency_sections: stepsSections(TASK1_LEVELS, null),
    internal_report_path: null,
    next_attempt_start_url: "/assessment/start?token=task-2-token",
    next_attempt_label: "Start Task 2",
    feedback_reaction_recorded: false,
    bonus_reminder_variant: "improve",
    feedback_chat: null,
    adaptive_flexibility_v3: null,
    top_tip: { line: STEPS_TOP_TIP },
    card_check: { status: "ok" },
    ...overrides,
  }
}

function snapshot(debrief: AssessmentDebrief): AssessmentDebriefSnapshot {
  return { state: "ready", debrief, selfAssessment: null, participantId: "candidate-1", organizationId: "org-1", error: null }
}

/** Task 1 report, arms 2 and 3: the overall is the mean of the four levels, 3. */
export function stepsTask1Snapshot(
  feedbackCondition: Exclude<FeedbackCondition, "self_reflection">,
  overrides: Partial<AssessmentDebrief> = {},
): AssessmentDebriefSnapshot {
  return snapshot(
    stepsDebrief({
      feedback_condition: feedbackCondition,
      feedback_chat: feedbackCondition === "ai_feedback_chat" ? { available: true, opened: false } : null,
      ...overrides,
    }),
  )
}

/**
 * Task 2 report: levels rose in 3 of 4 dimensions; no top tip, no bonus line
 * (L506). A null `stepsLine` means no step went from no to yes.
 */
export function stepsTask2Snapshot(
  feedbackCondition: FeedbackCondition,
  afLine = "Your level rose in 3 of 4 dimensions since Task 1.",
  stepsLine: string | null = STEPS_LINE,
): AssessmentDebriefSnapshot {
  return snapshot(
    stepsDebrief({
      feedback_condition: feedbackCondition,
      attempt_index: 2,
      attempt_role: "final_memo",
      next_attempt_start_url: null,
      next_attempt_label: null,
      self_reflection_recorded: true,
      bonus_reminder_variant: null,
      overall_score: 0.75,
      overall_score_out_of_5: 4,
      fluency_sections: stepsSections(TASK2_LEVELS, TASK1_LEVELS).map((section) => ({
        ...section,
        improve: section.improve.map((item) => ({ ...item, is_top_tip: false })),
      })),
      top_tip: null,
      adaptive_flexibility_v3: {
        status: "ready",
        level_status: "not_applicable",
        af_line: afLine,
        definition: feedbackCondition === "self_reflection" ? STEPS_AF_ARM1_DEFINITION : STEPS_AF_DEFINITION,
        subtitle: "Adjusting your approach",
        steps: stepsLine
          ? [
              { step_id: "dis_1", name: STEPS_AF_NAMES[0] },
              { step_id: "dil_9", name: STEPS_AF_NAMES[1] },
            ]
          : [],
        steps_line: stepsLine,
      },
    }),
  )
}

/**
 * A one-task report of a unit that scores Description only (L760): one card,
 * no overall score and no top tip (steps_feedback.py).
 */
export function stepsOneSkillSnapshot(): AssessmentDebriefSnapshot {
  return snapshot(
    stepsDebrief({
      attempt_role: "single",
      improvement_bonus: false,
      bonus_reminder_variant: null,
      next_attempt_start_url: null,
      next_attempt_label: null,
      overall_score: null,
      overall_score_out_of_5: null,
      fluency_sections: stepsSections(TASK1_LEVELS, null).filter((section) => section.key === "description"),
      top_tip: null,
    }),
  )
}

/** Arm 1 (`self_reflection`) Task 1: the reflection page status. */
export function stepsArm1ReflectionStatus(overrides: Partial<SelfReflectionStatus> = {}): SelfReflectionStatus {
  return {
    self_assessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
    session_id: "session-1",
    attempt_index: 1,
    feedback_condition: "self_reflection",
    improvement_bonus: true,
    overall_score_out_of_5: 3,
    score_state: "ready",
    score_stage: null,
    score_error_detail: null,
    recorded: false,
    recorded_at: null,
    reflection: null,
    feedback_reaction_recorded: false,
    dimensions: DIMENSIONS.map((dimension) => ({ ...dimension, definition: `${dimension.label}.` })),
    next_attempt_start_url: "/assessment/start?token=task-2-token",
    next_attempt_label: "Start Task 2",
    bonus_reminder_variant: "improve",
    ...overrides,
  }
}
