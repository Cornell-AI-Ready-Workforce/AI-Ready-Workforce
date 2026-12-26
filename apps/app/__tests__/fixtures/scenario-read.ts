import type { ScenarioRead } from "@/lib/aiw/types"

export function scenario(overrides: Partial<ScenarioRead> = {}): ScenarioRead {
  return {
    id: "fam-smoke",
    slug: "generator-smoke",
    name: "Generator end-to-end smoke assessment",
    status: "published",
    availability: "all",
    organization_id: null,
    registered: true,
    already_assigned: false,
    task_count: 1,
    time_limits_minutes: [30],
    total_minutes: 30,
    tasks: [{ key: "t1", name: "Task 1", time_limit_minutes: 30, dimensions: ["delegation"], label_only_dimensions: [] }],
    organizations: [],
    ...overrides,
  }
}
