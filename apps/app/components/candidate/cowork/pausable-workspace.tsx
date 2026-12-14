"use client"

import type { ClipboardEventHandler, ReactNode, Ref } from "react"

import { PausedPage } from "./paused-page"
import type { useTimeboxPause } from "./use-timebox-pause"
import { WorkspacePausedContext } from "./workspace-paused"

// L743: while paused, the paused page covers the workspace. The workspace stays
// mounted under it and inert, so a typed message or an unsaved draft is still
// there after Resume. Its dialogs render in a portal outside it, so each reads
// WorkspacePausedContext and stays off screen.
export function PausableWorkspace({
  timebox,
  sectionRef,
  onPasteCapture,
  children,
}: {
  timebox: ReturnType<typeof useTimeboxPause>
  sectionRef: Ref<HTMLElement>
  onPasteCapture: ClipboardEventHandler<HTMLElement>
  children: ReactNode
}) {
  const { paused } = timebox
  return (
    <WorkspacePausedContext value={paused}>
      <section
        ref={sectionRef}
        aria-label="Candidate workspace"
        onPasteCapture={onPasteCapture}
        inert={paused}
        aria-hidden={paused || undefined}
        className="flex h-screen w-full flex-col overflow-hidden bg-[var(--color-canvas)] text-[var(--color-heading)]"
      >
        {children}
      </section>
      {paused ? (
        <PausedPage
          remainingSeconds={timebox.remainingSeconds}
          resuming={timebox.pending === "resume"}
          error={timebox.resumeError}
          onResume={() => void timebox.resume()}
        />
      ) : null}
    </WorkspacePausedContext>
  )
}
