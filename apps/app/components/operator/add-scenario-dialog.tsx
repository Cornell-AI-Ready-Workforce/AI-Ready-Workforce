"use client"

import { useState } from "react"

import { ScenarioPicker, type PickerScenario } from "@/components/operator/scenario-picker"
import { DialogCancelButton, PortalDialog, PortalDialogForm } from "@/components/portal/portal-dialog"
import { FieldError, PendingButton, PortalField } from "@/components/portal/portal-form"
import { SegmentedControl } from "@/components/portal/segmented-control"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import { TWO_TASK_ARM_REASON, conditionAssignmentOptions, feedbackConditionOptions } from "@/lib/aiw/run-arm"
import type { ConditionAssignment, FeedbackCondition } from "@/lib/aiw/types"

/** The run arm chosen at assignment; `feedbackCondition` is null when randomized. */
export interface ScenarioArm {
  conditionAssignment: ConditionAssignment
  feedbackCondition: FeedbackCondition | null
}

export interface AddScenarioDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** The whole library; rows the org already has carry `assigned`. */
  scenarios: PickerScenario[]
  /** The scenario options are loading. */
  loading?: boolean
  pending?: boolean
  /** Server-side failure detail. */
  error?: string
  onSubmit: (scenarioId: string, arm: ScenarioArm) => void
}

/** "Add scenario" dialog for an organization's assigned list. */
export function AddScenarioDialog({ open, onOpenChange, ...formProps }: AddScenarioDialogProps) {
  return (
    <PortalDialog open={open} onOpenChange={onOpenChange} locked={formProps.pending}>
      <AddScenarioForm {...formProps} />
    </PortalDialog>
  )
}

function AddScenarioForm({
  scenarios,
  loading = false,
  pending = false,
  error,
  onSubmit,
}: Omit<AddScenarioDialogProps, "open" | "onOpenChange">) {
  const [selected, setSelected] = useState<string | null>(null)
  const [missing, setMissing] = useState(false)
  // Fixed · AI feedback is the default at assignment, as before the arm was selectable.
  const [assignment, setAssignment] = useState<ConditionAssignment>("fixed")
  const [arm, setArm] = useState<FeedbackCondition>("ai_feedback")
  const message = missing ? "Select a scenario." : error
  // A one-task scenario lists Randomized and Self-reflection, disabled with the reason (L576, Dialog A).
  const oneTask = scenarios.find((scenario) => scenario.id === selected)?.taskCount === 1
  const assignmentOptions = conditionAssignmentOptions.map((option) => ({ ...option, disabled: oneTask && option.value === "randomized" }))

  return (
    <PortalDialogForm
      title="Add scenario"
      locked={pending}
      onSubmit={() => {
        if (!selected) {
          setMissing(true)
          return
        }
        onSubmit(selected, { conditionAssignment: assignment, feedbackCondition: assignment === "fixed" ? arm : null })
      }}
      footer={
        <>
          <DialogCancelButton />
          <PendingButton variant="primary" size="portal" pending={pending}>
            Add scenario
          </PendingButton>
        </>
      }
    >
      {loading ? (
        <div role="status" className="flex justify-center py-6">
          <Spinner aria-label="Loading scenarios" className="size-5" />
        </div>
      ) : (
        <ScenarioPicker
          scenarios={scenarios}
          value={selected}
          onValueChange={(id) => {
            setSelected(id)
            setMissing(false)
            // A one-task scenario moves Randomized or Self-reflection to Fixed · AI feedback.
            if (scenarios.find((scenario) => scenario.id === id)?.taskCount === 1 && (assignment === "randomized" || arm === "self_reflection")) {
              setAssignment("fixed")
              setArm("ai_feedback")
            }
          }}
        />
      )}
      <div className="flex min-w-0 flex-col items-start gap-1.5">
        <span className="text-portal-small font-medium text-[var(--color-label)]">Assignment</span>
        <SegmentedControl label="Assignment" options={assignmentOptions} value={assignment} onValueChange={setAssignment} />
        {oneTask ? <span className="text-portal-micro text-[var(--color-body)]">Randomized: {TWO_TASK_ARM_REASON}</span> : null}
      </div>
      {assignment === "fixed" ? (
        <PortalField label="Arm" htmlFor="add-scenario-arm">
          <Select value={arm} items={feedbackConditionOptions} onValueChange={(value) => setArm(value as FeedbackCondition)}>
            <SelectTrigger id="add-scenario-arm" size="portal" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {feedbackConditionOptions.map((option) =>
                option.value === "self_reflection" && oneTask ? (
                  <SelectItem key={option.value} value={option.value} disabled>
                    <span className="flex flex-col gap-0.5">
                      {option.label}
                      <span className="text-portal-micro text-[var(--color-body)]">{TWO_TASK_ARM_REASON}</span>
                    </span>
                  </SelectItem>
                ) : (
                  <SelectItem key={option.value} value={option.value}>
                    {option.label}
                  </SelectItem>
                ),
              )}
            </SelectContent>
          </Select>
        </PortalField>
      ) : null}
      {message ? <FieldError alert>{message}</FieldError> : null}
    </PortalDialogForm>
  )
}
