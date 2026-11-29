// Runtime checks of the conversation read's assistant turns: the active turn
// with its live progress, and the assistant_turn item of an ended turn (L530).
// Each check returns the problem message, or null for a well-formed value.

// Date.parse alone accepts bare numeric-like strings ("0", "2026") as valid
// dates, so require RFC3339/ISO date-time syntax before checking parseability.
const RFC3339_DATE_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/

const TURN_OUTCOMES = new Set(["completed", "stopped", "failed"])

// The same check as cowork-workspace.ts; a shared import would make the two modules import each other.
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function isDateTime(value: unknown): boolean {
  return typeof value === "string" && RFC3339_DATE_TIME.test(value) && Number.isFinite(Date.parse(value))
}

function stepProblem(step: unknown): string | null {
  const context = "Malformed workspace conversation turn step"
  if (!isRecord(step)) return `${context}: expected an object`
  if (step.kind === "model") {
    if (step.heading !== null && (typeof step.heading !== "string" || step.heading.length === 0)) {
      return `${context}: "heading" must be a non-empty string or null`
    }
  } else if (step.kind === "tool") {
    if (typeof step.label !== "string" || step.label.length === 0) return `${context}: "label" must be a non-empty string`
  } else {
    return `${context}: unknown kind "${String(step.kind)}"`
  }
  if (!isDateTime(step.started_at)) return `${context}: "started_at" must be an RFC3339 date-time`
  if (step.ended_at !== null && !isDateTime(step.ended_at)) {
    return `${context}: "ended_at" must be an RFC3339 date-time or null`
  }
  if (step.ended_at !== null && Date.parse(step.ended_at as string) < Date.parse(step.started_at as string)) {
    return `${context}: "ended_at" is before "started_at"`
  }
  return null
}

function stepsProblem(steps: unknown, context: string): string | null {
  if (!Array.isArray(steps)) return `${context}: expected steps[]`
  for (const step of steps) {
    const problem = stepProblem(step)
    if (problem) return problem
  }
  return null
}

export function activeTurnProblem(activeTurn: unknown): string | null {
  if (!isRecord(activeTurn)) return 'Malformed workspace conversation: "active_turn" must be an object or null'
  const context = "Malformed workspace conversation active turn"
  for (const key of ["request_message_id", "assistant_turn_id", "started_at"]) {
    if (typeof activeTurn[key] !== "string") return `${context}: missing "${key}"`
  }
  for (const key of ["request_message_id", "assistant_turn_id"]) {
    if ((activeTurn[key] as string).length === 0) return `${context}: "${key}" must be non-empty`
  }
  if (!isDateTime(activeTurn.started_at)) return `${context}: "started_at" must be an RFC3339 date-time`
  if ("retry_of_assistant_turn_id" in activeTurn) {
    const retryOfAssistantTurnId = activeTurn.retry_of_assistant_turn_id
    if (typeof retryOfAssistantTurnId !== "string" || retryOfAssistantTurnId.length === 0) {
      return `${context}: "retry_of_assistant_turn_id" must be a non-empty string when present`
    }
  }
  if (!isRecord(activeTurn.progress)) return `${context}: expected progress`
  const { steps } = activeTurn.progress
  const problem = stepsProblem(steps, `${context} progress`)
  if (problem) return problem
  // A live turn runs one step at a time: only its newest step may still run.
  if ((steps as Record<string, unknown>[]).slice(0, -1).some((step) => step.ended_at === null)) {
    return `${context} progress: only the last step may be open`
  }
  return null
}

export function assistantTurnItemProblem(item: Record<string, unknown>): string | null {
  const context = "Malformed workspace conversation assistant turn"
  for (const key of ["assistant_turn_id", "request_message_id"]) {
    const value = item[key]
    if (typeof value !== "string" || value.length === 0) return `${context}: "${key}" must be a non-empty string`
  }
  for (const key of ["started_at", "ended_at"]) {
    if (!isDateTime(item[key])) return `${context}: "${key}" must be an RFC3339 date-time`
  }
  if (typeof item.outcome !== "string" || !TURN_OUTCOMES.has(item.outcome)) {
    return `${context}: unknown outcome "${String(item.outcome)}"`
  }
  return stepsProblem(item.steps, context)
}
