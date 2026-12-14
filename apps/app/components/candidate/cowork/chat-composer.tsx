"use client"

import { useRef, useState } from "react"
import { ArrowUpIcon, SquareIcon, XIcon } from "lucide-react"

import { Textarea } from "@/components/ui/textarea"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { useMountEffect } from "@/hooks/use-mount-effect"

import { stripWorkspaceFolderPrefix } from "@/lib/aiw/cowork-workspace"
import { cn } from "@/lib/utils"
import type {
  CandidateWorkspaceContextItem,
  CandidateWorkspaceDictationTranscription,
  WorkspaceDictationMode,
} from "@/lib/aiw/types"

import {
  AttachButton,
  DropOverlay,
  MoreFilesChip,
  SourceChip,
  SourceListBox,
  useComposerAttachments,
  useTrayRow,
  type AttachableSource,
  type ComposerAttachments,
} from "./attach-sources"
import { IconButton } from "./bits"
import { InlineDictation } from "./inline-dictation"

const STARTING_HINT_DELAY_MS = 120_000

// Pinned composer (L609: two rows, which replaced the L354 pill).

// The suggested prompt and its own send for Try it. While `pending` (the
// workspace state has not loaded) the hint only keeps its space.
type StartingPrompt = { text: string; send: () => Promise<boolean> | void; pending?: boolean }

function StartingPromptHint({
  prompt,
  disabled,
  below,
  suppressed,
  onSuppress,
}: {
  prompt: StartingPrompt
  disabled: boolean
  below: boolean
  suppressed: boolean
  onSuppress: () => void
}) {
  const [visible, setVisible] = useState(false)

  useMountEffect(() => {
    const timeoutId = window.setTimeout(() => setVisible(true), STARTING_HINT_DELAY_MS)
    return () => window.clearTimeout(timeoutId)
  })

  const shown = visible && !suppressed && !prompt.pending
  // Under the composer the strip keeps its space while it is hidden, so opening
  // it moves nothing (L734).
  if (!shown && !below) return null

  return (
    <div
      aria-live="polite"
      inert={!shown}
      className={cn(
        "grid grid-cols-[minmax(0,1fr)_auto_auto] items-start gap-2 rounded-[var(--radius-control)] border border-[var(--color-accent-soft)] bg-[var(--color-accent-tint)] py-2 pl-3 pr-1.5 shadow-[var(--shadow-soft)]",
        below ? "mt-2" : "order-first mb-2",
        !shown && "invisible",
      )}
    >
      <div className="min-w-0 leading-[1.3]">
        <p className="text-[13px] font-semibold text-[var(--color-heading)]">
          Need something to start with?
        </p>
        <p className="mt-1 whitespace-normal text-[13px] leading-[1.5] text-[var(--color-label)]">{prompt.text}</p>
      </div>
      <Button
        type="button"
        variant="dark"
        disabled={disabled}
        onClick={() => {
          onSuppress()
          // Try it is an ordinary send, so it obeys the same gate as the
          // composer's own Send: a lost connection sends nothing.
          if (disabled) return
          void prompt.send()
        }}
        className="h-7 px-3 text-[12px]"
      >
        Try it
      </Button>
      <IconButton
        label="Dismiss starting suggestion"
        onClick={onSuppress}
        icon={<XIcon className="size-3.5" aria-hidden="true" />}
      />
    </div>
  )
}

function StartingHintSlot({
  prompt,
  ...hint
}: { prompt: StartingPrompt | undefined } & Omit<Parameters<typeof StartingPromptHint>[0], "prompt">) {
  if (!prompt) return null
  // The hint mounts again when the load ends, so its two-minute timer starts then.
  return <StartingPromptHint key={String(prompt.pending)} prompt={prompt} {...hint} />
}

// The tray (attached sources, then Add to chat chips), the Queued badge, and
// the hold status: rows inside the box above the draft, without divider lines
// (L354). While the source list is open they sit below its box, with no file
// chips (L591).
function RowsAboveDraft({
  files,
  onRemoveFile,
  onOpenList,
  contextItems,
  removingContextId,
  onRemoveContext,
  queuedDraft,
  onQueueChange,
  holdStatus,
}: {
  files: AttachableSource[]
  onRemoveFile: (artifactId: string) => void
  onOpenList: () => void
  contextItems: CandidateWorkspaceContextItem[]
  removingContextId?: string | null
  onRemoveContext?: (contextItemId: string) => void
  queuedDraft: string | null
  onQueueChange?: (body: string | null) => void
  holdStatus: string | null
}) {
  const { rowRef, shown } = useTrayRow(files.length)
  if (files.length === 0 && contextItems.length === 0 && queuedDraft === null && !holdStatus) return null
  return (
    <div className="flex shrink-0 flex-col gap-1.5 px-3 pt-2.5">
      {files.length > 0 || contextItems.length > 0 ? (
        <div ref={rowRef} aria-label="Chat context" aria-live="polite" className="flex flex-wrap gap-2">
          {files.slice(0, shown).map((file) => (
            <SourceChip key={file.artifactId} file={file} onRemove={() => onRemoveFile(file.artifactId)} />
          ))}
          {shown < files.length ? <MoreFilesChip count={files.length - shown} onOpen={onOpenList} /> : null}
          {contextItems.map((item) => (
            <span key={item.context_item_id} className="inline-flex min-w-0 max-w-full items-center gap-2 rounded-[var(--radius-control)] bg-[var(--color-accent-tint)] px-2 py-1 text-[13px] text-[var(--color-heading)]">
              {/* L193: the label drops only a leading sources/ or outputs/ folder. */}
              <span className="font-medium">{stripWorkspaceFolderPrefix(item.source_label)}</span>
              <span className="max-w-64 truncate text-[var(--color-body)]">“{item.resolved_quote}”</span>
              <Button
                type="button"
                variant="ghost"
                size="icon-xs"
                aria-label={`Remove context from ${stripWorkspaceFolderPrefix(item.source_label)}: ${item.resolved_quote}`}
                disabled={!onRemoveContext || removingContextId === item.context_item_id}
                onClick={() => onRemoveContext?.(item.context_item_id)}
                className="size-5 border-transparent p-0 text-[var(--color-body)] hover:text-[var(--color-heading)]"
              >
                <XIcon className="size-3.5" aria-hidden="true" />
              </Button>
            </span>
          ))}
        </div>
      ) : null}
      {queuedDraft !== null ? (
        <div aria-live="polite" className="flex items-center gap-1">
          <Badge variant="accent">Queued</Badge>
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            aria-label="Remove queued message"
            onClick={() => onQueueChange?.(null)}
            className="size-5 border-transparent p-0 text-[var(--color-body)] hover:text-[var(--color-heading)]"
          >
            <XIcon className="size-3.5" aria-hidden="true" />
          </Button>
        </div>
      ) : null}
      {holdStatus ? (
        <div aria-live="polite" className="text-[13px] text-[var(--color-body)]">
          {holdStatus}
        </div>
      ) : null}
    </div>
  )
}

// The primary action: Stop while the running turn can be stopped, Send otherwise.
function SendOrStopButton({
  busy,
  onStop,
  stopPending,
  disabled,
  sendDisabled,
}: {
  busy: boolean
  onStop?: () => void
  stopPending: boolean
  disabled: boolean
  sendDisabled: boolean
}) {
  return busy && onStop ? (
    <Button
      type="button"
      variant="dark"
      size="icon"
      aria-label="Stop"
      aria-busy={stopPending}
      disabled={stopPending || disabled}
      onClick={onStop}
      className="rounded-full"
    >
      <SquareIcon className="size-3.5 fill-current" aria-hidden="true" />
    </Button>
  ) : (
    <Button
      type="submit"
      variant="dark"
      size="icon"
      aria-label="Send message"
      disabled={sendDisabled}
      className="rounded-full"
    >
      <ArrowUpIcon className="size-4" />
    </Button>
  )
}

export function Composer({
  id,
  onSend,
  busy = false,
  disabled = false,
  placeholder,
  contextItems = [],
  removingContextId,
  onRemoveContext,
  dictationMode = "off",
  onTranscribeDictation,
  startingPrompt,
  onStop,
  stopPending = false,
  queuedDraft = null,
  onQueueChange,
  holdStatus = null,
  attachments,
  hintBelow = false,
  onDictationBusyChange,
}: {
  id?: string
  // Resolves false when the send failed before the message was persisted, so the
  // composer can return the unsent text to the input. A void return (isolated
  // tests, non-workspace hosts) never triggers a restore.
  onSend: (body: string) => Promise<boolean> | void
  busy?: boolean
  // The workspace lost its connection to the backend: the draft stays mounted
  // and readable, but nothing can be sent, queued, or dictated until it returns.
  disabled?: boolean
  placeholder?: string
  contextItems?: CandidateWorkspaceContextItem[]
  removingContextId?: string | null
  onRemoveContext?: (contextItemId: string) => void
  dictationMode?: WorkspaceDictationMode
  onTranscribeDictation?: (
    audio: Blob,
    durationMs: number,
  ) => Promise<CandidateWorkspaceDictationTranscription>
  // The suggested prompt and its own send for Try it. The send is separate
  // from onSend because the workspace marks that message as its own
  // suggestion, not the candidate's prompt.
  startingPrompt?: StartingPrompt
  // Stops the running turn. Present only while one can be stopped; the primary
  // action stays Send otherwise.
  onStop?: () => void
  // The stop request is in flight (job-running state for the cancel call).
  stopPending?: boolean
  // The one draft queued to send when the running turn ends. Owned by the
  // workspace, which is the only place that observes a turn ending, so this
  // component stays free of an Effect that watches `busy`.
  queuedDraft?: string | null
  onQueueChange?: (body: string | null) => void
  // Why the sent message waits, shown while it waits, such as an open deck's save.
  holdStatus?: string | null
  // The + source list, the tray, and the drop from Files (L346, L531).
  attachments?: ComposerAttachments
  // The starting hint opens under the composer instead of above it: the empty
  // chat's centred composer (L734).
  hintBelow?: boolean
  // Told when a dictation starts or stops recording or transcribing: the
  // workspace holds the timer's pause button meanwhile (L743).
  onDictationBusyChange?: (busy: boolean) => void
}) {
  const [value, setValue] = useState("")
  const [dictationBusy, setDictationBusyState] = useState(false)
  const setDictationBusy = (busy: boolean) => {
    setDictationBusyState(busy)
    onDictationBusyChange?.(busy)
  }
  const [dictationGeneration, setDictationGeneration] = useState(0)
  const [startingHintSuppressed, setStartingHintSuppressed] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const {
    open: listOpen,
    setOpen: setListOpen,
    listId,
    plusRef,
    boxRef,
    trayFiles,
    removeFile,
    over: dropOver,
    formHandlers,
  } = useComposerAttachments(attachments, disabled, () => textareaRef.current?.focus())

  const updateValue = (nextValue: string) => {
    setValue(nextValue)
    if (nextValue.trim()) setStartingHintSuppressed(true)
  }

  // A queued draft is rendered from the workspace's copy so both agree on the
  // exact text that will be sent when the turn ends.
  const draft = queuedDraft ?? value
  const contextBusy = removingContextId != null

  const submit = (formData?: FormData) => {
    const formBody = formData?.get("message")
    const body = (typeof formBody === "string" ? formBody : draft).trim()
    if (!body || contextBusy || disabled) return
    setListOpen(false)
    if (busy) {
      if (!onQueueChange) return
      onQueueChange(body)
      setValue("")
      return
    }
    const sent = onSend(body)
    // An idle send consumes the queue rather than leaving it for the turn-end
    // owner to drain a second time.
    if (queuedDraft !== null) onQueueChange?.(null)
    setValue("")
    setDictationGeneration((current) => current + 1)
    setDictationBusy(false)
    // A send that fails before the message is persisted returns the typed text to
    // the composer — unless the candidate has already started a new draft, which
    // is left untouched. Runs in the submit handler, so no Effect watches the send.
    void Promise.resolve(sent).then((persisted) => {
      if (persisted === false) setValue((current) => (current.trim() ? current : body))
    })
  }

  const hint = (
    <StartingHintSlot
      prompt={startingPrompt}
      disabled={disabled}
      below={hintBelow}
      suppressed={startingHintSuppressed}
      onSuppress={() => setStartingHintSuppressed(true)}
    />
  )

  return (
    // The tour anchor is the draft box, with the hint when it sits above it.
    // Under the centred composer the hint and its kept space sit outside the
    // anchor, so the tour lights the draft box only (L734). The hint mounts
    // again when it changes place; the chat leaves the centred state only
    // with a message, which removes the hint.
    <div className="flex flex-col">
      <div id={id} className="flex flex-col">
        {/* L609: a rounded box of two rows, the draft across the full width on
            top and the controls under it. */}
        <form
          className="relative rounded-[var(--radius-composer)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] shadow-[var(--shadow-ambient)] has-[textarea:focus]:ring-2 has-[textarea:focus]:ring-[var(--color-accent)] has-[[role=listbox]:focus]:ring-2 has-[[role=listbox]:focus]:ring-[var(--color-accent)]"
          action={submit}
          {...formHandlers}
        >
        <SourceListBox
          attachments={attachments}
          open={listOpen}
          listId={listId}
          boxRef={boxRef}
          plusRef={plusRef}
          onDismiss={() => setListOpen(false)}
        >
          <RowsAboveDraft
            files={listOpen ? [] : trayFiles}
            onRemoveFile={removeFile}
            onOpenList={() => setListOpen(true)}
            contextItems={contextItems}
            removingContextId={removingContextId}
            onRemoveContext={onRemoveContext}
            queuedDraft={queuedDraft}
            onQueueChange={onQueueChange}
            holdStatus={holdStatus}
          />
        </SourceListBox>
        {/* The draft, then + and the mic at the left and Send at the right. */}
        <div className="flex flex-col gap-1.5 p-2">
          <Textarea
            ref={textareaRef}
            data-telemetry-target="composer"
            name="message"
            rows={1}
            value={draft}
            onChange={(e) =>
              queuedDraft !== null
                ? onQueueChange?.(e.target.value.trim() ? e.target.value : null)
                : updateValue(e.target.value)
            }
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault()
                e.currentTarget.form?.requestSubmit()
              } else if (e.key === "Escape") {
                e.currentTarget.blur()
              }
            }}
            placeholder={placeholder ?? "Ask AI Assistant"}
            aria-label="Ask the AI Assistant"
            disabled={dictationBusy || disabled}
            className="max-h-40 min-h-9 w-full resize-none border-0 bg-transparent px-2.5 pt-2 pb-1.5 text-[16px] leading-[1.5] text-[var(--color-label)] shadow-none outline-none placeholder:text-[var(--color-muted)] focus-visible:border-0 focus-visible:ring-0"
          />
          <div className="flex items-center gap-1.5">
            <AttachButton
              attachments={attachments}
              open={listOpen}
              disabled={disabled}
              listId={listId}
              buttonRef={plusRef}
              onToggle={() => setListOpen((open) => !open)}
            />
            {dictationMode !== "off" && onTranscribeDictation ? (
              // As tall as Send, so each dictation state centres on it.
              <div className="flex min-h-9 shrink-0 items-center">
                <InlineDictation
                  key={dictationGeneration}
                  mode={dictationMode}
                  value={value}
                  disabled={busy || disabled}
                  onValueChange={updateValue}
                  onBusyChange={setDictationBusy}
                  onTranscribe={onTranscribeDictation}
                />
              </div>
            ) : null}
            <div className="ml-auto">
              <SendOrStopButton
                busy={busy}
                onStop={onStop}
                stopPending={stopPending}
                disabled={disabled}
                sendDisabled={!draft.trim() || busy || dictationBusy || contextBusy || disabled}
              />
            </div>
          </div>
        </div>
        {dropOver ? <DropOverlay /> : null}
        </form>
        {hintBelow ? null : hint}
      </div>
      {hintBelow ? hint : null}
    </div>
  )
}
