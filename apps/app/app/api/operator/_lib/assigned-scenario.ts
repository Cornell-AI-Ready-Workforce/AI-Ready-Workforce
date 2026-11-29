import type { AssignedScenario } from "@/lib/aiw/types"
import { isDateTime, isInteger, isRecord } from "@/app/api/operator/_lib/validate"

export function parseAssignedScenario(value: unknown): AssignedScenario | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.scenario_id !== "string" ||
    typeof value.scenario_slug !== "string" ||
    typeof value.scenario_name !== "string" ||
    typeof value.task_family_id !== "string" ||
    typeof value.run_id !== "string" ||
    typeof value.assigned_by !== "string" ||
    !isDateTime(value.assigned_at) ||
    !(value.removed_at === null || isDateTime(value.removed_at)) ||
    !isInteger(value.source_version, 1) ||
    !(value.mode === "pinned" || value.mode === "follow_latest") ||
    !isInteger(value.task_count, 0) ||
    !isInteger(value.links_issued, 0) ||
    !(value.total_minutes === null || (typeof value.total_minutes === "number" && Number.isFinite(value.total_minutes) && value.total_minutes >= 0)) ||
    !(value.condition_assignment === "fixed" || value.condition_assignment === "randomized") ||
    !(value.feedback_condition === null || value.feedback_condition === "ai_feedback" ||
      value.feedback_condition === "ai_feedback_chat" || value.feedback_condition === "self_reflection")
  ) return null
  return {
    id: value.id, scenario_id: value.scenario_id, scenario_slug: value.scenario_slug,
    scenario_name: value.scenario_name, task_family_id: value.task_family_id, run_id: value.run_id,
    assigned_by: value.assigned_by, assigned_at: value.assigned_at, removed_at: value.removed_at,
    source_version: value.source_version, mode: value.mode, task_count: value.task_count, links_issued: value.links_issued,
    total_minutes: value.total_minutes, condition_assignment: value.condition_assignment,
    feedback_condition: value.feedback_condition,
  }
}
