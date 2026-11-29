import type { ConditionAssignment, FeedbackCondition } from "@/lib/aiw/types"

export const feedbackConditionLabels: Record<FeedbackCondition, string> = {
  ai_feedback: "AI feedback",
  ai_feedback_chat: "AI feedback + chat",
  self_reflection: "Self-reflection",
}

// Fixed is the default (the Add scenario dialog and ScenarioAssignRequest):
// it pins every participant to one arm. Randomized assigns each participant
// an arm at random.
export const conditionAssignmentOptions: Array<{ value: ConditionAssignment; label: string }> = [
  { value: "randomized", label: "Randomized" },
  { value: "fixed", label: "Fixed" },
]

export const feedbackConditionOptions: Array<{ value: FeedbackCondition; label: string }> = [
  { value: "ai_feedback", label: feedbackConditionLabels.ai_feedback },
  { value: "ai_feedback_chat", label: feedbackConditionLabels.ai_feedback_chat },
  { value: "self_reflection", label: feedbackConditionLabels.self_reflection },
]

// Randomized and Self-reflection need a Task 2: assignment refuses them (409)
// for a one-task scenario (L569, L574).
export const TWO_TASK_ARM_REASON = "Needs a two-task scenario"

/** "Randomized", or "Fixed · <arm>" for a fixed run. */
export function runArmSummary(policy: {
  condition_assignment: ConditionAssignment
  /** Null on a randomized run (operator assignments report no arm there). */
  feedback_condition?: FeedbackCondition | null
}): string {
  if (policy.condition_assignment === "randomized") return "Randomized"
  return policy.feedback_condition ? `Fixed · ${feedbackConditionLabels[policy.feedback_condition]}` : "Fixed"
}
