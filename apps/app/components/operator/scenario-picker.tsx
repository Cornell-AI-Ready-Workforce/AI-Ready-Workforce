"use client"

import { DecisionMarker } from "@/components/portal/decision-marker"
import { DECISION } from "@/components/portal/decisions"
import { taskMeta } from "@/components/portal/portal-format"
import { Badge } from "@/components/ui/badge"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { StatusBadge } from "@/components/ui/status-badge"
import { describeScenarioStatus } from "@/lib/aiw/status-display"
import { cn } from "@/lib/utils"

export type ScenarioPublishState = "published" | "draft" | "retired"

export interface PickerScenario {
  id: string
  name: string
  taskCount: number
  /** Total time limit in minutes; null when the scenario has none. */
  minutes: number | null
  status: ScenarioPublishState
  /** Already assigned to the org (Add scenario only). */
  assigned?: boolean
}

export interface ScenarioPickerProps {
  scenarios: PickerScenario[]
  value: string | null
  onValueChange: (scenarioId: string) => void
}

/**
 * Radio-list scenario picker shared by Add scenario and Upload CSV. Drafts and
 * already-assigned scenarios are listed but cannot be picked.
 */
export function ScenarioPicker({ scenarios, value, onValueChange }: ScenarioPickerProps) {
  const hasDraft = scenarios.some((scenario) => scenario.status === "draft")

  return (
    <fieldset className="m-0 flex min-w-0 flex-col gap-1.5 border-0 p-0">
      <legend className="mb-1.5 inline-flex items-center p-0 text-portal-small font-medium text-[var(--color-label)]">
        Scenario
        {hasDraft ? <DecisionMarker tip={DECISION.drafts} /> : null}
      </legend>
      <div className="max-h-[372px] overflow-y-auto rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)]">
        {scenarios.length === 0 ? (
          <div className="px-3.5 py-4 text-[var(--color-body)]">No assigned scenarios</div>
        ) : (
          <RadioGroup
            aria-label="Scenario"
            value={value}
            onValueChange={(next) => onValueChange(String(next))}
            className="flex flex-col gap-0"
          >
            {scenarios.map((scenario) => {
              const disabled = scenario.status === "draft" || Boolean(scenario.assigned)
              return (
                // The row label wraps its radio, so the control is associated.
                // react-doctor-disable-next-line react-doctor/label-has-associated-control
                <label
                  key={scenario.id}
                  className={cn(
                    "flex min-w-0 items-center gap-3 border-t border-[var(--color-border-default)] px-3.5 py-3 first:border-t-0",
                    disabled
                      ? "cursor-not-allowed"
                      : "cursor-pointer hover:bg-[var(--color-accent-tint)] has-[[data-checked]]:bg-[var(--ops-accent-soft)]",
                  )}
                >
                  <RadioGroupItem value={scenario.id} disabled={disabled} className="size-[18px] border-[var(--color-border-control)]" />
                  <span className="flex min-w-0 flex-auto flex-col gap-0.5">
                    <span
                      className={cn(
                        "font-medium [overflow-wrap:anywhere]",
                        disabled ? "text-[var(--color-body)]" : "text-[var(--color-heading)]",
                      )}
                    >
                      {scenario.name}
                    </span>
                    <span className="text-portal-small tabular-nums text-[var(--color-body)]">
                      {taskMeta(scenario.taskCount, scenario.minutes)}
                    </span>
                  </span>
                  {scenario.assigned ? (
                    <Badge variant="neutral" size="portal">
                      Assigned
                    </Badge>
                  ) : (
                    <StatusBadge display={describeScenarioStatus(scenario.status)} size="portal" />
                  )}
                </label>
              )
            })}
          </RadioGroup>
        )}
      </div>
    </fieldset>
  )
}
