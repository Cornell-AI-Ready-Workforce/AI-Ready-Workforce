"use client"

import { use, useRef, useState } from "react"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { buttonVariants } from "@/components/ui/button-variants"
import { Spinner } from "@/components/ui/spinner"
import { isCandidateSessionPaused, isCandidateSessionTimeExpired } from "@/lib/aiw/candidate-client"
import { artifactBasename, type CoworkArtifact, type CoworkDeliverable } from "@/lib/aiw/cowork-workspace"
import { handOffAssessmentResults } from "@/lib/aiw/page-timings"
import type { FeedbackCondition } from "@/lib/aiw/types"

import { DeliverableLinkDialog } from "./deliverable-link"
import { WorkspacePausedContext } from "./workspace-paused"

// Deliverable submit control for the live Cowork Workspace (WS2 crit 6/7). Submit
// is terminal and irreversible → the confirming dialog action carries the
// Warning variant and the panel button the Dark one (DESIGN §4). Every async phase
// shows a deterministic job-running label (DESIGN §5 / candidate rules). Submit
// with an unlinked deliverable opens the shared linking dialog for the first
// unlinked slot (owner design B). Submit needs every slot linked (card 71): each
// confirm links its slot and opens the next unlinked one; the last one submits.

export interface CoworkSubmitResult {
  ok: boolean
  error?: string
  redirectUrl?: string
  // The server found an unlinked slot; the slots were re-read.
  deliverableUnlinked?: boolean
  // The re-read slots that `error` belongs to, when the parent re-read them.
  validationKey?: string
  // Another tab paused the timer; the parent re-read the state, which shows the
  // paused page (L743).
  paused?: true
}

export interface LinkedDeliverables {
  validationKey: string
  deliverables: CoworkDeliverable[]
}

// Terminal footer for a submitted/scored Cowork Workspace session (ADR 0014,
// worklist item 3): reopening a submitted session must render a terminal state
// with a link to feedback, never a live Submit button (which would 409/re-score).
export function SubmittedSessionFooter({
  sessionId,
  feedbackCondition,
  studyExit,
}: {
  sessionId: string
  feedbackCondition: FeedbackCondition
  studyExit?: boolean
}) {
  return (
    <div className="flex flex-col gap-2">
      <p className="text-[15px] font-medium text-[var(--color-heading)]">
        Submitted — your work can&apos;t be changed.
      </p>
      <SubmittedSessionLink sessionId={sessionId} feedbackCondition={feedbackCondition} studyExit={studyExit} />
    </div>
  )
}

// The one next step of a submitted session, shared by the footer and the
// time-up dialog (L615).
export function SubmittedSessionLink({
  sessionId,
  feedbackCondition,
  studyExit = false,
}: {
  sessionId: string
  feedbackCondition: FeedbackCondition
  studyExit?: boolean
}) {
  // Control arm: Task 1 feedback is withheld, so the terminal action carries the
  // candidate to their own reflection instead of a debrief they must not see.
  // A study exit shows no feedback in either arm: its /feedback page holds the
  // final rating and the return to the survey.
  const toReflection = feedbackCondition === "self_reflection" && !studyExit
  return (
    <a
      href={`/session/${sessionId}/${toReflection ? "reflection" : "feedback"}`}
      className={buttonVariants({ variant: "primary" })}
    >
      {toReflection || studyExit ? "Continue" : "View your feedback"}
    </a>
  )
}

// The linking dialog closes once every slot is linked, so the panel button
// carries the running state while the submit is pending.
function SubmitPanelButton({
  running,
  disabled,
  onClick,
}: {
  running: boolean
  disabled: boolean
  onClick: () => void
}) {
  return (
    <Button
      type="button"
      variant="dark"
      className="h-9 w-full rounded-[var(--radius-card)]"
      disabled={disabled}
      aria-busy={running || undefined}
      onClick={onClick}
    >
      {running ? (
        <>
          <Spinner aria-hidden="true" className="size-3.5" />
          Submitting…
        </>
      ) : (
        "Submit"
      )}
    </Button>
  )
}

// The terminal confirm: every slot's file, the error of a refused submit, and
// Submit now. It stays off screen while the timer is paused (L743).
function SubmitConfirmDialog({
  open,
  onOpenChange,
  deliverables,
  error,
  submitting,
  onSubmit,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  deliverables: CoworkDeliverable[]
  error: string | null
  submitting: boolean
  onSubmit: () => void
}) {
  const paused = use(WorkspacePausedContext)
  const cancelRef = useRef<HTMLButtonElement>(null)
  return (
    <AlertDialog open={open && !paused} onOpenChange={onOpenChange}>
      <AlertDialogContent initialFocus={cancelRef}>
        <AlertDialogHeader>
          <AlertDialogTitle>Submit your deliverables?</AlertDialogTitle>
          <AlertDialogDescription>
            This sends your current deliverables for scoring.
          </AlertDialogDescription>
        </AlertDialogHeader>
        {deliverables.length > 0 ? (
          <ul className="flex flex-col gap-1 text-[14px] leading-[1.4] text-[var(--color-body)]">
            {deliverables.map((deliverable) => {
              const linkedName = deliverable.selectedArtifactTitle ? artifactBasename(deliverable.selectedArtifactTitle) : null
              return (
                <li key={deliverable.key}>
                  <span className="font-medium text-[var(--color-heading)]">{deliverable.label}</span>
                  {/* A linked file named as its slot shows the name once, as in DeliverableSlot (L743). */}
                  {linkedName === deliverable.label ? null : <>{" — "}{linkedName}</>}
                </li>
              )
            })}
          </ul>
        ) : null}
        {error ? (
          <p role="alert" className="text-[14px] leading-[1.4] text-[var(--color-ruby)]">
            {error}
          </p>
        ) : null}
        <AlertDialogFooter>
          <AlertDialogCancel ref={cancelRef} disabled={submitting}>
            Keep working
          </AlertDialogCancel>
          <AlertDialogAction
            type="button"
            variant="warning"
            disabled={submitting}
            aria-busy={submitting}
            onClick={onSubmit}
          >
            {submitting ? (
              <>
                <Spinner className="size-3.5" />
                Submitting…
              </>
            ) : (
              "Submit now"
            )}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

type SubmitPhase = "idle" | "linking" | "submitting" | "submitted" | "error"

export function SubmitDeliverables({
  onSubmit,
  onLink,
  deliverables,
  outputs,
  validationKey,
  loading = false,
  locked = false,
}: {
  onSubmit: () => Promise<CoworkSubmitResult>
  onLink: (deliverableKey: string, artifactId: string) => Promise<LinkedDeliverables>
  deliverables: CoworkDeliverable[]
  outputs: CoworkArtifact[]
  validationKey: string
  loading?: boolean
  // True while a deliverable-selection mutation is in flight anywhere; Submit
  // stays inert so a slow slot link can't race a second link-and-submit chain.
  locked?: boolean
}) {
  const [phase, setPhase] = useState<SubmitPhase>("idle")
  const [error, setError] = useState<{ validationKey: string; message: string } | null>(null)
  const [dialog, setDialog] = useState<"confirm" | "link" | null>(null)
  const isSubmitting = phase === "submitting"
  // A link from the Submit path is in flight too: every control stays inert.
  const inFlight = isSubmitting || phase === "linking"
  const visibleError = error?.validationKey === validationKey ? error.message : null

  // The first slot with nothing linked yet decides the flow: any unlinked slot
  // routes Submit through the linking dialog; all-linked goes straight to the
  // terminal confirm. The server's submit 409 stays the final authority.
  const unlinked = deliverables.filter((deliverable) => deliverable.selectedArtifactId == null)
  const firstUnlinked = unlinked[0]
  // Only the last unlinked slot's confirm submits; an earlier one only links.
  const confirmSubmits = unlinked.length === 1

  const closeDialog = (nextPhase: "idle" | "submitted") => {
    setDialog(null)
    setError(null)
    setPhase(nextPhase)
  }

  const applyResult = (result: CoworkSubmitResult, submittedValidationKey: string) => {
    if (result.ok) {
      if (result.redirectUrl && typeof window !== "undefined") {
        window.location.assign(result.redirectUrl)
      }
      closeDialog("submitted")
      return
    }
    setError({ validationKey: submittedValidationKey, message: result.error ?? "Submit failed." })
    setPhase("error")
  }

  const submit = async (submittedValidationKey: string) => {
    // The results wait starts at the submit; the feedback page the accepted
    // submit loads ends it (lib/aiw/page-timings).
    const submittedAt = performance.now()
    let result: CoworkSubmitResult
    try {
      result = await onSubmit()
    } catch (caught) {
      result = { ok: false, error: caught instanceof Error ? caught.message : "Submit failed." }
    }
    if (result.ok && result.redirectUrl) handOffAssessmentResults(submittedAt, result.redirectUrl)
    if (result.paused) {
      closeDialog("idle")
      return
    }
    if (result.deliverableUnlinked) {
      // The parent re-read the slots: link the first unlinked one, no error.
      setDialog("link")
      setPhase("idle")
      return
    }
    if (!result.ok) {
      // The confirmation shows the error with every slot's file; the linking
      // dialog unmounts once its slot is linked.
      setDialog("confirm")
    }
    applyResult(result, result.validationKey ?? submittedValidationKey)
  }

  const runSubmit = async () => {
    if (inFlight || phase === "submitted") return
    // No submit request while a slot is unlinked.
    if (firstUnlinked) {
      setDialog("link")
      return
    }
    setPhase("submitting")
    setError(null)
    await submit(validationKey)
  }

  const handleFallbackConfirm = async (artifactId: string) => {
    if (!firstUnlinked || inFlight || phase === "submitted") return
    setPhase("linking")
    setError(null)
    let linked: LinkedDeliverables
    try {
      linked = await onLink(firstUnlinked.key, artifactId)
    } catch (caught) {
      // A deadline race routes the whole surface forward (parent flips read-only);
      // don't render it here as a submit error.
      if (isCandidateSessionTimeExpired(caught)) return
      // Another tab paused the timer: the parent re-reads, and the paused page
      // replaces this attempt (L743).
      if (isCandidateSessionPaused(caught)) {
        closeDialog("idle")
        return
      }
      setError({
        validationKey,
        message: caught instanceof Error ? caught.message : "Submit failed.",
      })
      setPhase("error")
      return
    }
    // The re-read slots decide: another unlinked slot keeps the dialog open on
    // that slot; the submit runs only from the last slot's confirm.
    const stillUnlinked = linked.deliverables.some((deliverable) => deliverable.selectedArtifactId == null)
    if (!confirmSubmits || stillUnlinked) {
      if (stillUnlinked) {
        setDialog("link")
        setPhase("idle")
      } else {
        closeDialog("idle")
      }
      return
    }
    setPhase("submitting")
    await submit(linked.validationKey)
  }

  const dismiss = (open: boolean) => {
    if (!open && !inFlight) closeDialog("idle")
  }

  const handleSubmitClick = () => {
    if (loading || inFlight || locked) return
    if (firstUnlinked) {
      setError(null)
      setDialog("link")
      return
    }
    setDialog("confirm")
  }

  if (phase === "submitted") {
    return (
      <p className="text-[15px] font-medium text-[var(--color-success)]" aria-live="polite">
        Submitted
      </p>
    )
  }

  return (
    <>
      <SubmitPanelButton
        running={isSubmitting}
        // Never gated on deliverable content. `disabled` debounces the in-flight
        // request and holds while a deliverable-selection mutation settles.
        disabled={loading || inFlight || locked}
        onClick={handleSubmitClick}
      />
      {firstUnlinked ? (
        <DeliverableLinkDialog
          open={dialog === "link"}
          onOpenChange={dismiss}
          deliverable={firstUnlinked}
          outputs={outputs}
          confirmLabel={confirmSubmits ? (inFlight ? "Submitting…" : "Submit") : "Link"}
          confirmVariant={confirmSubmits ? "warning" : "primary"}
          submitting={inFlight}
          error={visibleError}
          onConfirm={handleFallbackConfirm}
        />
      ) : null}
      <SubmitConfirmDialog
        open={dialog === "confirm"}
        onOpenChange={dismiss}
        deliverables={deliverables}
        error={visibleError}
        submitting={isSubmitting}
        onSubmit={() => void runSubmit()}
      />
    </>
  )
}
