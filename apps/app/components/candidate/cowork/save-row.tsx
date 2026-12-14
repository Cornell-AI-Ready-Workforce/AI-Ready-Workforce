"use client"

import { use, useRef, useState } from "react"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"

import { WorkspacePausedContext } from "./workspace-paused"

/**
 * An editor's Cancel (L635): it asks first in the close dialog's component,
 * and Discard runs onDiscard. Keep editing and Escape give focus back to Cancel.
 */
export function CancelDraftButton({ disabled, onDiscard }: { disabled: boolean; onDiscard: () => void }) {
  const [asking, setAsking] = useState(false)
  const cancelRef = useRef<HTMLButtonElement>(null)
  const paused = use(WorkspacePausedContext)
  return (
    <>
      <Button ref={cancelRef} type="button" variant="neutral" disabled={disabled} onClick={() => setAsking(true)}>Cancel</Button>
      <AlertDialog open={asking && !paused} onOpenChange={setAsking}>
        <AlertDialogContent finalFocus={cancelRef}>
          <AlertDialogHeader>
            <AlertDialogTitle>Discard unsaved changes?</AlertDialogTitle>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep editing</AlertDialogCancel>
            <AlertDialogAction variant="dark" onClick={() => {
              setAsking(false)
              onDiscard()
            }}>Discard</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}

/** A type-on-page editor's Save row (a deck's, an output's), shown while its draft is dirty. */
export function DeckSaveRow({
  saving,
  failed,
  error,
  disabled,
  onCancel,
  onSave,
}: {
  saving: boolean
  failed: boolean
  error: string | null
  disabled: boolean
  onCancel: () => void
  onSave: () => void
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div aria-live="polite" className="text-[14px] text-[var(--color-body)]">
        {saving ? "Saving revision…" : null}
        {error ? <span role="alert">{error}</span> : null}
      </div>
      {/* Save comes before Cancel in focus order; on screen Cancel stays left.
          A Save that cannot save stays focusable and ignores a press, so it stays the stop before Cancel. */}
      <div className="flex flex-row-reverse gap-2">
        <Button type="button" variant="dark" disabled={saving || disabled} focusableWhenDisabled onClick={onSave}>
          {failed ? "Retry Save" : "Save"}<span className="sr-only"> (Ctrl+S or Cmd+S)</span>
        </Button>
        <CancelDraftButton disabled={saving} onDiscard={onCancel} />
      </div>
    </div>
  )
}
