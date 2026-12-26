"use client"

import { type CoworkArtifact, type CoworkTask } from "@/lib/aiw/cowork-workspace"
import { Button } from "@/components/ui/button"

import { Eyebrow } from "./bits"
import { DeliverableSlot } from "./deliverable-link"
import { preloadFileViewerPane } from "./load-file-viewer-pane"

// Left brief (Cowork Workspace — Build Spec, §"Left brief"). 288px canvas
// surface, three stacked sections (title · Task · Deliverables) with a
// single divider above Deliverables — no nested cards. Each deliverable is a
// slot the candidate links an output to through the shared linking dialog
// (owner design A+B).

export function LeftBrief({
  task,
  footer,
  outputs,
  artifacts = [],
  onArtifactOpen,
  selectionPendingKey = null,
  selectionError = null,
  deliverablesInert = false,
  onDeliverableSelectionChange,
}: {
  task: CoworkTask
  footer?: React.ReactNode
  outputs: CoworkArtifact[]
  artifacts?: CoworkArtifact[]
  onArtifactOpen?: (artifactId: string, title: string) => void
  selectionPendingKey?: string | null
  selectionError?: string | null
  // The Task 1 tour runs: Submit would end the session, and a new link could
  // change the file the tour points at. Inert, so the tour's last step still
  // shows both as they are (L751).
  deliverablesInert?: boolean
  onDeliverableSelectionChange?: (deliverableKey: string, artifactId: string) => void
}) {
  const selectionPending = selectionPendingKey !== null
  const primarySource = task.primarySource
    ? artifacts.find((artifact) => artifact.materialId === task.primarySource?.materialId)
    : undefined
  const primarySourceIndex = task.primarySource
    ? task.objective.indexOf(task.primarySource.label)
    : -1
  const primarySourceButton = task.primarySource ? (
    <Button
      type="button"
      variant="ghost"
      size="xs"
      aria-label={`Open ${task.primarySource.label}`}
      disabled={!primarySource?.artifactId || !onArtifactOpen}
      onClick={() => {
        if (primarySource?.artifactId && onArtifactOpen && task.primarySource) {
          onArtifactOpen(primarySource.artifactId, task.primarySource.label)
        }
      }}
      onPointerEnter={preloadFileViewerPane}
      onFocus={preloadFileViewerPane}
      className="inline h-auto whitespace-normal border-transparent p-0 text-left text-[15px] font-medium text-[var(--color-accent)] underline underline-offset-4 hover:bg-transparent disabled:cursor-not-allowed disabled:text-[var(--color-muted)]"
    >
      {task.primarySource.label}
    </Button>
  ) : null

  return (
    <aside className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-[var(--color-canvas)]">
      <div className="min-h-0 flex-1 overflow-y-auto ops-scroll-region" tabIndex={0} aria-label="Task instructions">
        <div id="cowork-tour-task">
          {/* Title */}
          <section className="flex flex-col gap-2 px-5 pt-4 pb-2">
            <h1 className="text-pretty text-[20px] font-medium leading-[1.25] tracking-[-0.015em] text-[var(--color-heading)]">
              {task.title}
            </h1>
          </section>

          {/* Task text */}
          <section className="flex flex-col gap-2 px-5 pt-2.5 pb-4">
            <Eyebrow>Task</Eyebrow>
            <p className="whitespace-pre-wrap text-[15px] leading-[1.6] text-[var(--color-label)]">
              {task.primarySource && primarySourceIndex >= 0 ? (
                <>
                  {task.objective.slice(0, primarySourceIndex)}
                  {primarySourceButton}
                  {task.objective.slice(primarySourceIndex + task.primarySource.label.length)}
                </>
              ) : task.objective}
            </p>
            {task.primarySource && primarySourceIndex < 0 ? primarySourceButton : null}
          </section>
        </div>
      </div>

      {/* Deliverables and Submit: one tour anchor, so the last step spotlights
          both. The cap lives on the wrapper because a percentage max-height on
          the section stops resolving once it sits in a box with no definite
          height of its own. */}
      <div id="cowork-tour-deliverables" inert={deliverablesInert} className="flex max-h-[45%] min-h-0 shrink-0 flex-col">
        <section aria-busy={selectionPending || undefined} className="flex min-h-0 flex-col gap-1.5 overflow-y-auto px-3 py-3 ops-scroll-region" tabIndex={0} aria-label="Deliverables">
          <Eyebrow className="px-2">Deliverables</Eyebrow>
          <div className="flex flex-col gap-0.5">
            {task.deliverables.map((deliverable) => (
              <DeliverableSlot
                key={deliverable.key}
                deliverable={deliverable}
                outputs={outputs}
                onSelect={onDeliverableSelectionChange}
                locked={selectionPending}
              />
            ))}
          </div>
          {selectionPending ? (
            <p role="status" className="text-[12px] text-[var(--color-body)]">Saving deliverable…</p>
          ) : null}
          {selectionError ? (
            <p role="alert" className="text-[12px] leading-[1.4] text-[var(--color-ruby)]">{selectionError}</p>
          ) : null}
        </section>

        {footer ? <div className="shrink-0 px-5 pb-4 pt-1">{footer}</div> : null}
      </div>
    </aside>
  )
}
