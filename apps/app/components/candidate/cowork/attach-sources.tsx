"use client"

import { useCallback, useId, useRef, useState, type DragEvent, type KeyboardEvent, type ReactNode, type RefObject } from "react"
import { CheckIcon, PlusIcon, XIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { useMountEffect } from "@/hooks/use-mount-effect"
import { artifactBasename, type CoworkArtifact } from "@/lib/aiw/cowork-workspace"
import { cn } from "@/lib/utils"

import { FileTypeIcon } from "./ext-chip"
import type { ChangedArtifactLabel } from "./inline-change-set-card"

// Attach sources from the composer (L346, L531, L591): the + list inside the
// composer, the tray chips, the drop from Files, and the chips on a sent message.

// A source row in Files carries its artifact id under this type while dragged.
export const SOURCE_DRAG_TYPE = "application/x-aiw-source-artifact-id"

export type AttachableSource = CoworkArtifact & { artifactId: string }

// The workspace owns the tray, so the send that takes it also clears it.
export type ComposerAttachments = {
  sources: AttachableSource[]
  // The tray, in attach order.
  attachedIds: string[]
  onChange: (attachedIds: string[]) => void
}

// The count line under the open list, in the owner's wording (L591).
export const ATTACHED_COUNT_LINE = "{count} attached"

// An attached source: in the tray with a remove button and a fixed width cap
// (L591), on a sent message without either. A name wider than the chip ends in
// an ellipsis, and the full name shows on hover.
export function SourceChip({ file, onRemove }: { file: ChangedArtifactLabel; onRemove?: () => void }) {
  const name = artifactBasename(file.name)
  return (
    <span className={cn("inline-flex h-7 min-w-0 items-center gap-1.5 rounded-[var(--radius-control)] bg-[var(--color-accent-tint)] pl-2 text-[13px] text-[var(--color-heading)]", onRemove ? "max-w-48 pr-1" : "max-w-full pr-2")}>
      <FileTypeIcon ext={file.ext} deck={file.deck} className="mt-0 size-3.5 text-[var(--color-accent)]" />
      <span title={name} className="min-w-0 truncate font-medium">{name}</span>
      {onRemove ? (
        <Button
          type="button"
          variant="ghost"
          size="icon-xs"
          aria-label={`Remove ${name}`}
          onClick={onRemove}
          className="size-5 border-transparent p-0 text-[var(--color-body)] hover:text-[var(--color-heading)]"
        >
          <XIcon className="size-3.5" aria-hidden="true" />
        </Button>
      ) : null}
    </span>
  )
}

// The composer's +: shown only where the composer can attach, and disabled
// while there is no source to attach.
export function AttachButton({
  attachments,
  open,
  disabled,
  listId,
  buttonRef,
  onToggle,
}: {
  attachments?: ComposerAttachments
  open: boolean
  disabled: boolean
  listId: string
  buttonRef: RefObject<HTMLButtonElement | null>
  onToggle: () => void
}) {
  if (!attachments) return null
  return (
    <Button
      ref={buttonRef}
      type="button"
      variant="quiet"
      size="icon"
      // The tour's composer step rings this button (L592).
      data-cowork-tour-attach
      aria-label="Attach sources"
      aria-haspopup="listbox"
      aria-expanded={open}
      aria-controls={open ? listId : undefined}
      disabled={disabled || attachments.sources.length === 0}
      onClick={onToggle}
      className={cn(
        "rounded-full text-[var(--color-body)] hover:bg-[var(--color-surface-subtle)]",
        open && "bg-[var(--color-accent-tint-hi)] text-[var(--color-accent)] hover:bg-[var(--color-accent-tint-hi)] hover:text-[var(--color-accent)]",
      )}
    >
      <PlusIcon className="size-5" aria-hidden="true" />
    </Button>
  )
}

// L591: closed, the tray shows the files that fit two rows of chips at their
// cap, then "+N". Counting every chip at its cap keeps them in two rows.
const CHIP_CAP_PX = 192 // max-w-48
const CHIP_GAP_PX = 8 // gap-2

export function useTrayRow(fileCount: number) {
  const [width, setWidth] = useState(0)
  // A callback ref, as in table-scroll.tsx: the row's width follows the panel.
  const rowRef = useCallback((node: HTMLDivElement | null) => {
    if (!node) return
    const observer = new ResizeObserver(() => setWidth(node.clientWidth))
    observer.observe(node)
    setWidth(node.clientWidth)
    return () => observer.disconnect()
  }, [])
  const perRow = Math.max(1, Math.floor((width + CHIP_GAP_PX) / (CHIP_CAP_PX + CHIP_GAP_PX)))
  return { rowRef, shown: fileCount > 2 * perRow ? 2 * perRow - 1 : fileCount }
}

// The "+N" chip's screen-reader name, in the owner's wording (L591).
function moreFilesLabel(count: number): string {
  return count === 1 ? "Show 1 more attached file" : `Show ${count} more attached files`
}

// The tray's last chip when files are left out: it opens the list.
export function MoreFilesChip({ count, onOpen }: { count: number; onOpen: () => void }) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      aria-label={moreFilesLabel(count)}
      aria-haspopup="listbox"
      onClick={onOpen}
      className="h-7 rounded-[var(--radius-control)] bg-[var(--color-accent-tint)] px-2 text-[13px] font-semibold text-[var(--color-accent)]"
    >
      +{count}
    </Button>
  )
}

// L591: while the list is open, it keeps a fixed-height box with a count line
// under it, and picked files show only as checks. The other rows above the
// draft follow the box, and a press on them keeps the list open. Closed, they
// render on their own.
export function SourceListBox({
  attachments,
  open,
  listId,
  boxRef,
  plusRef,
  onDismiss,
  children,
}: {
  attachments?: ComposerAttachments
  open: boolean
  listId: string
  boxRef: RefObject<HTMLDivElement | null>
  plusRef: RefObject<HTMLButtonElement | null>
  onDismiss: () => void
  children: ReactNode
}) {
  const rowsRef = useRef<HTMLDivElement>(null)
  if (!open || !attachments) return children
  return (
    <>
      <div ref={boxRef} className="flex max-h-[300px] flex-col">
        <SourceList id={listId} attachments={attachments} insideRefs={[boxRef, rowsRef, plusRef]} onDismiss={onDismiss} />
        <p aria-live="polite" className="shrink-0 border-t border-[var(--color-border-default)] px-3.5 pb-1 pt-1.5 text-[13px] text-[var(--color-body)]">
          {ATTACHED_COUNT_LINE.replace("{count}", String(attachments.attachedIds.length))}
        </p>
      </div>
      <div ref={rowsRef} className="contents">
        {children}
      </div>
    </>
  )
}

// The source list inside the composer. It mounts only while open, so it takes
// focus on mount, and a press outside the given boxes closes it.
function SourceList({
  id,
  attachments,
  insideRefs,
  onDismiss,
}: {
  id: string
  attachments: ComposerAttachments
  insideRefs: RefObject<HTMLElement | null>[]
  onDismiss: () => void
}) {
  const { sources, attachedIds, onChange } = attachments
  const inTray = new Set(attachedIds)
  // L706: no row is the cursor when the list opens. An arrow key shows it; a
  // click moves it to the clicked row and hides it until the next arrow key.
  const [active, setActive] = useState(-1)
  const [keyboard, setKeyboard] = useState(false)
  const cursor = keyboard && active < sources.length ? active : -1
  const listRef = useRef<HTMLDivElement>(null)
  useMountEffect(() => {
    listRef.current?.focus()
    const dismissOutside = (event: PointerEvent) => {
      const target = event.target
      if (target instanceof Node && !insideRefs.some((ref) => ref.current?.contains(target))) onDismiss()
    }
    document.addEventListener("pointerdown", dismissOutside, true)
    return () => document.removeEventListener("pointerdown", dismissOutside, true)
  })
  const optionId = (index: number) => `${id}-option-${index}`
  // A row toggles: a click attaches it, a second click takes it out of the tray.
  const toggle = (artifactId: string) =>
    onChange(inTray.has(artifactId) ? attachedIds.filter((attached) => attached !== artifactId) : [...attachedIds, artifactId])
  // Only the arrow keys scroll the list; a pick never moves it (L531). The first
  // arrow shows the cursor on the clicked row, or at the end the arrow points to.
  const move = (step: number) => {
    const count = sources.length
    const first = active >= 0 && active < count ? active : step > 0 ? 0 : count - 1
    const next = cursor >= 0 ? (cursor + step + count) % count : first
    setActive(next)
    setKeyboard(true)
    document.getElementById(optionId(next))?.scrollIntoView?.({ block: "nearest" })
  }
  return (
    <div
      ref={listRef}
      id={id}
      role="listbox"
      aria-label="Sources"
      aria-multiselectable="true"
      tabIndex={0}
      aria-activedescendant={cursor >= 0 ? optionId(cursor) : undefined}
      onKeyDown={(event) => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault()
          if (sources.length > 0) move(event.key === "ArrowDown" ? 1 : -1)
        } else if (event.key === "Enter") {
          event.preventDefault()
          if (cursor >= 0) toggle(sources[cursor].artifactId)
        }
      }}
      className="min-h-0 flex-1 overflow-y-auto p-1.5 outline-none scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent"
    >
      {sources.map((source, index) => {
        const attached = inTray.has(source.artifactId)
        return (
          <div
            key={source.artifactId}
            id={optionId(index)}
            role="option"
            aria-selected={attached}
            aria-label={artifactBasename(source.name)}
            onClick={() => {
              setActive(index)
              setKeyboard(false)
              toggle(source.artifactId)
            }}
            // L706: a picked row is tinted with an accent bar on its left edge;
            // hover is half that tint; the cursor is a ring, never a fill.
            className={cn(
              "relative flex min-h-9 cursor-pointer items-center gap-2.5 rounded-[var(--radius-control)] px-2 py-1 text-[15px] text-[var(--color-label)]",
              attached
                ? "bg-[var(--color-accent-tint)] font-medium before:absolute before:inset-y-0 before:left-0 before:w-[3px] before:rounded-l-[var(--radius-control)] before:bg-[var(--color-accent)]"
                : "hover:bg-[var(--color-accent-tint)]/50",
              index === cursor && "shadow-[inset_0_0_0_1.5px_var(--color-accent)]",
            )}
          >
            <FileTypeIcon ext={source.ext} deck={source.deck} className="mt-0 text-[var(--color-muted)]" />
            <span className="min-w-0 flex-1 truncate">{artifactBasename(source.name)}</span>
            {attached ? <CheckIcon className="size-4 shrink-0 text-[var(--color-accent)]" aria-hidden="true" /> : null}
          </div>
        )
      })}
    </div>
  )
}

// The composer's attach state: the open list, the tray's files, and the form
// handlers for Esc and for a source dragged from Files onto the composer (L346).
export function useComposerAttachments(
  attachments: ComposerAttachments | undefined,
  disabled: boolean,
  onDropped: () => void,
) {
  const [open, setOpen] = useState(false)
  const [over, setOver] = useState(false)
  const listId = useId()
  const plusRef = useRef<HTMLButtonElement>(null)
  const boxRef = useRef<HTMLDivElement>(null)
  const sourceById = new Map(attachments?.sources.map((source) => [source.artifactId, source]))
  const attachedIds = attachments?.attachedIds ?? []
  const trayFiles = attachedIds.flatMap((artifactId) => sourceById.get(artifactId) ?? [])
  const removeFile = (artifactId: string) =>
    attachments?.onChange(attachedIds.filter((attached) => attached !== artifactId))
  const carriesSource = (event: DragEvent<HTMLFormElement>) =>
    Boolean(attachments) && !disabled && Array.from(event.dataTransfer.types).includes(SOURCE_DRAG_TYPE)
  return {
    open,
    setOpen,
    listId,
    plusRef,
    boxRef,
    trayFiles,
    removeFile,
    over,
    formHandlers: {
      onKeyDown: (event: KeyboardEvent<HTMLFormElement>) => {
        if (event.key !== "Escape" || !open) return
        event.preventDefault()
        setOpen(false)
        plusRef.current?.focus()
      },
      onDragOver: (event: DragEvent<HTMLFormElement>) => {
        if (!carriesSource(event)) return
        event.preventDefault()
        event.dataTransfer.dropEffect = "copy"
        setOver(true)
      },
      onDragLeave: (event: DragEvent<HTMLFormElement>) => {
        const into = event.relatedTarget
        if (!(into instanceof Node && event.currentTarget.contains(into))) setOver(false)
      },
      // A drop adds a source that is not in the tray yet; it never removes one.
      onDrop: (event: DragEvent<HTMLFormElement>) => {
        if (!carriesSource(event)) return
        event.preventDefault()
        setOver(false)
        const artifactId = event.dataTransfer.getData(SOURCE_DRAG_TYPE)
        if (sourceById.has(artifactId) && !attachedIds.includes(artifactId)) {
          attachments?.onChange([...attachedIds, artifactId])
        }
        onDropped()
      },
    },
  }
}

// Covers the composer while a source is dragged over it. Pointer events pass
// through, so leaving the composer is measured against the composer's own children.
export function DropOverlay() {
  return (
    <div className="pointer-events-none absolute -inset-px z-10 flex items-center justify-center gap-2 rounded-[inherit] border-2 border-dashed border-[var(--color-accent)] bg-[var(--color-surface-card)] text-[15px] font-medium text-[var(--color-accent)]">
      <PlusIcon className="size-4" aria-hidden="true" />
      Drop to attach
    </div>
  )
}
