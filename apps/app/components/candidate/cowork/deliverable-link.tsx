"use client"

import { use, useState } from "react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Spinner } from "@/components/ui/spinner"
import { artifactBasename, type CoworkArtifact, type CoworkDeliverable } from "@/lib/aiw/cowork-workspace"
import { cn } from "@/lib/utils"

import { FileTypeIcon } from "./ext-chip"
import { WorkspacePausedContext } from "./workspace-paused"

// Deliverable linking (owner design A+B combined). One shadcn Dialog, two entry
// points: a deliverable slot opens it to link ahead of Submit, and Submit opens
// the same dialog for the first unlinked slot when nothing is linked yet. It
// lists the outputs eligible for the slot, plus the ones another slot holds as
// disabled rows with the reason; selection is a radio, and the primary action
// links (and, from the Submit fallback, links then submits).

// L115 wording (owner pick, 4 Oct 2026)
const heldReason = (slotLabel: string) => `Linked to ${slotLabel}`

type LinkOption = { output: CoworkArtifact; heldBy: string | null }

function fileExtension(name: string): string {
  const leaf = artifactBasename(name)
  const dot = leaf.lastIndexOf(".")
  return dot > 0 ? leaf.slice(dot + 1) : ""
}

function LinkDialogBody({
  deliverable,
  options,
  confirmLabel,
  confirmVariant,
  submitting,
  error,
  onConfirm,
}: {
  deliverable: CoworkDeliverable
  options: LinkOption[]
  confirmLabel: string
  confirmVariant: "primary" | "warning"
  submitting: boolean
  error: string | null
  onConfirm: (artifactId: string) => void
}) {
  // Fresh per open (the popup remounts when it opens), so it pre-selects the
  // slot's current link and lets the candidate change it.
  const [selectedId, setSelectedId] = useState<string | null>(deliverable.selectedArtifactId)
  return (
    <>
      <DialogHeader>
        {/* L149: the right padding keeps the title clear of the close button. */}
        <DialogTitle className="pr-8">Select the artifact to submit as your {deliverable.label}</DialogTitle>
      </DialogHeader>
      <RadioGroup
        value={selectedId ?? ""}
        onValueChange={(value) => setSelectedId(String(value))}
        aria-label={`Outputs for ${deliverable.label}`}
        className="gap-1.5"
      >
        {options.map(({ output, heldBy }) => (
          <label
            key={output.artifactId}
            className={heldBy
              ? "flex min-h-10 cursor-not-allowed items-center gap-2.5 rounded-[var(--radius-control)] px-2 py-1.5"
              : "flex min-h-10 cursor-pointer items-center gap-2.5 rounded-[var(--radius-control)] px-2 py-1.5 hover:bg-[var(--color-accent-tint)]"}
          >
            <RadioGroupItem value={output.artifactId!} disabled={heldBy !== null} />
            {/* L149: the Outputs list's type icon, not a text badge. */}
            <span aria-hidden="true">
              <FileTypeIcon ext={output.ext} deck={output.deck} className="mt-0 text-[var(--color-muted)]" />
            </span>
            <span className="min-w-0 flex-1">
              {/* Only the filename names the radio; the icon and meta are decorative
                  (base UI labels the radio from this label's visible text). */}
              <span className="block truncate text-[15px] text-[var(--color-label)]">
                {artifactBasename(output.name)}
              </span>
              <span aria-hidden="true" className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[11px] tabular-nums text-[var(--color-muted)]">
                {output.revisionNumber ? <span>Revision {output.revisionNumber}</span> : null}
                <span>{output.updatedAt}</span>
              </span>
              {/* The reason is part of the radio's name, so it is read with the file. */}
              {heldBy ? (
                <span className="mt-0.5 block text-[12px] text-[var(--color-body)]">{heldReason(heldBy)}</span>
              ) : null}
            </span>
          </label>
        ))}
      </RadioGroup>
      {error ? (
        <p role="alert" className="text-[14px] leading-[1.4] text-[var(--color-ruby)]">
          {error}
        </p>
      ) : null}
      <DialogFooter>
        <DialogClose render={<Button type="button" variant="neutral" disabled={submitting} />}>
          Cancel
        </DialogClose>
        <Button
          type="button"
          variant={confirmVariant}
          disabled={!selectedId || submitting}
          aria-busy={submitting || undefined}
          onClick={() => {
            if (selectedId) onConfirm(selectedId)
          }}
        >
          {/* In flight the caller's label stays, so a link step never reads as a submit. */}
          {submitting ? <Spinner className="size-3.5" /> : null}
          {confirmLabel}
        </Button>
      </DialogFooter>
    </>
  )
}

export function DeliverableLinkDialog({
  open,
  onOpenChange,
  deliverable,
  outputs,
  confirmLabel,
  confirmVariant = "primary",
  submitting = false,
  error = null,
  onConfirm,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  deliverable: CoworkDeliverable
  outputs: CoworkArtifact[]
  confirmLabel: string
  confirmVariant?: "primary" | "warning"
  submitting?: boolean
  error?: string | null
  onConfirm: (artifactId: string) => void
}) {
  const paused = use(WorkspacePausedContext)
  const eligibleArtifactIds = new Set(deliverable.eligibleArtifactIds)
  const heldByArtifactId = new Map(
    deliverable.linkedElsewhere.map((held) => [held.artifactId, held.deliverableLabel]),
  )
  const options = outputs.flatMap((output): LinkOption[] => {
    if (!output.artifactId) return []
    if (eligibleArtifactIds.has(output.artifactId)) return [{ output, heldBy: null }]
    const heldBy = heldByArtifactId.get(output.artifactId)
    return heldBy ? [{ output, heldBy }] : []
  })
  return (
    <Dialog open={open && !paused} onOpenChange={onOpenChange}>
      <DialogContent className="gap-5" closeDisabled={submitting}>
        <LinkDialogBody
          key={`${deliverable.key}:${deliverable.selectedArtifactId ?? ""}`}
          deliverable={deliverable}
          options={options}
          confirmLabel={confirmLabel}
          confirmVariant={confirmVariant}
          submitting={submitting}
          error={error}
          onConfirm={onConfirm}
        />
      </DialogContent>
    </Dialog>
  )
}

export function DeliverableSlot({
  deliverable,
  outputs,
  onSelect,
  locked = false,
}: {
  deliverable: CoworkDeliverable
  outputs: CoworkArtifact[]
  onSelect?: (deliverableKey: string, artifactId: string) => void
  // While any deliverable-selection mutation is in flight, every slot is inert so
  // a slow link can't race a second selection against stale state.
  locked?: boolean
}) {
  const [open, setOpen] = useState(false)
  const linkedTitle = deliverable.selectedArtifactTitle
  const linkedArtifact = deliverable.selectedArtifactId
    ? outputs.find((output) => output.artifactId === deliverable.selectedArtifactId)
    : undefined
  const linkedExt = linkedArtifact?.ext ?? (linkedTitle ? fileExtension(linkedTitle) : "")
  const linkedName = linkedTitle ? artifactBasename(linkedTitle) : null
  const label = <span className="col-start-2 min-w-0 text-[15px] font-medium leading-[1.35] text-[var(--color-label)]">{deliverable.label}</span>
  const fileIcon = <FileTypeIcon ext={linkedExt} deck={linkedArtifact?.deck} className={cn("col-start-1 row-start-1 mt-0 size-[18px] self-center justify-self-center text-[var(--color-body)]", linkedName !== deliverable.label && "row-span-2")} />

  // A linked file named as its slot shows one line, the file icon and the
  // name (L743); any other linked file shows on its own line under the label.
  const content = linkedName === deliverable.label ? (
    <>
      {fileIcon}
      {label}
    </>
  ) : (
    <>
      {label}
      {linkedName ? (
        <>
          {fileIcon}
          <span className="col-start-2 wrap-anywhere text-[14px] leading-[1.35] text-[var(--color-body)]">{linkedName}</span>
        </>
      ) : null}
    </>
  )

  const rowClassName =
    "grid h-auto min-h-9 w-full grid-cols-[20px_minmax(0,1fr)] content-center items-start justify-start gap-x-2.5 gap-y-1 whitespace-normal rounded-[var(--radius-control)] px-2 py-1.5 text-left"

  if (!onSelect) {
    return (
      <div id={`cowork-deliverable-${deliverable.key}`} className={rowClassName}>
        {content}
      </div>
    )
  }

  return (
    <>
      <Button
        type="button"
        variant="quiet"
        id={`cowork-deliverable-${deliverable.key}`}
        aria-label={
          linkedTitle ? `Change the artifact for ${deliverable.label}` : `Link an artifact to ${deliverable.label}`
        }
        disabled={locked}
        onClick={() => setOpen(true)}
        className={`${rowClassName} hover:bg-[var(--color-accent-tint)]`}
      >
        {content}
      </Button>
      <DeliverableLinkDialog
        open={open}
        onOpenChange={setOpen}
        deliverable={deliverable}
        outputs={outputs}
        confirmLabel="Link"
        onConfirm={(artifactId) => {
          setOpen(false)
          onSelect(deliverable.key, artifactId)
        }}
      />
    </>
  )
}
