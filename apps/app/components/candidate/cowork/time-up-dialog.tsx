"use client"

import { useState } from "react"

import { Dialog, DialogContent, DialogFooter, DialogTitle } from "@/components/ui/dialog"
import type { FeedbackCondition } from "@/lib/aiw/types"

import type { WorkspaceBackendState } from "./cowork-workspace-backend"
import { SubmittedSessionLink, type CoworkSubmitResult } from "./submit-deliverables"

// L615, L616: the time-up dialog. It opens when this visit saw a "running" poll
// while the workspace could change and a later poll reports "expired": the
// server submits the session on that read. It stays shut while a manual Submit
// runs or after it succeeds, and for a session that was over when the visit began.
export function useTimeUpDialog({
  progress,
  workspaceMutable,
  onSubmit,
}: {
  progress: WorkspaceBackendState["progress"] | undefined
  workspaceMutable: boolean
  onSubmit?: () => Promise<CoworkSubmitResult>
}) {
  const [sawLive, setSawLive] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const timeboxState = progress?.timebox_state
  const live = workspaceMutable && timeboxState === "running"
  // Stores what an earlier poll showed during render (React's adjust-state-on-
  // prop-change pattern), not in an Effect.
  if (!sawLive && live) setSawLive(true)
  // The mark is set before the submit request, so an "expired" poll that lands
  // while it runs keeps the dialog shut; a failed submit clears it.
  const trackSubmit = onSubmit
    ? async () => {
        setSubmitted(true)
        let result: CoworkSubmitResult
        try {
          result = await onSubmit()
        } catch (caught) {
          setSubmitted(false)
          throw caught
        }
        if (!result.ok) setSubmitted(false)
        return result
      }
    : undefined
  return {
    open: sawLive && !submitted && !dismissed && timeboxState === "expired",
    dismiss: () => setDismissed(true),
    onSubmit: trackSubmit,
    // True from the start of a manual Submit until it fails; a pause waits.
    submitting: submitted,
  }
}

export function TimeUpDialog({
  timeUp,
  sessionId,
  feedbackCondition,
  studyExit,
}: {
  timeUp: ReturnType<typeof useTimeUpDialog>
  sessionId: string
  feedbackCondition: FeedbackCondition
  studyExit?: boolean
}) {
  return (
    <Dialog
      open={timeUp.open}
      onOpenChange={(open) => {
        if (!open) timeUp.dismiss()
      }}
    >
      <DialogContent showCloseButton={false} className="text-center">
        <DialogTitle>Your saved work was submitted.</DialogTitle>
        <DialogFooter className="sm:justify-center">
          <SubmittedSessionLink sessionId={sessionId} feedbackCondition={feedbackCondition} studyExit={studyExit} />
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
