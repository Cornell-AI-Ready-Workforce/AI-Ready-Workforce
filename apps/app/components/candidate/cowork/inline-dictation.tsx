"use client"

import { useId } from "react"
import { MicIcon, SquareIcon, XIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type {
  CandidateWorkspaceDictationTranscription,
  WorkspaceDictationMode,
} from "@/lib/aiw/types"

import { useDictation } from "./use-dictation"

const BLOCKED_MIC_DESCRIPTION = "Microphone blocked in browser settings"

export function InlineDictation({
  mode,
  value,
  disabled,
  onValueChange,
  onBusyChange,
  onTranscribe,
}: {
  mode: WorkspaceDictationMode
  value: string
  disabled: boolean
  onValueChange: (value: string) => void
  onBusyChange: (busy: boolean) => void
  onTranscribe: (
    audio: Blob,
    durationMs: number,
  ) => Promise<CandidateWorkspaceDictationTranscription>
}) {
  const blockedDescriptionId = useId()
  const { state, error, blocked, start, stop, cancel } = useDictation({
    value,
    disabled,
    onValueChange,
    onBusyChange,
    onTranscribe,
  })

  if (mode === "off") return null

  if (state === "recording") {
    return (
      <div className="flex shrink-0 items-center gap-1.5" role="status" aria-live="polite">
        <span className="text-[13px] font-medium text-[var(--color-ruby)]">Recording…</span>
        <Button type="button" variant="neutral" size="sm" onClick={stop} aria-label="Stop recording">
          <SquareIcon className="size-3" aria-hidden="true" />
          Stop
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={cancel} aria-label="Cancel dictation">
          <XIcon className="size-3.5" aria-hidden="true" />
        </Button>
      </div>
    )
  }

  if (state === "requesting" || state === "transcribing") {
    return (
      <div className="flex shrink-0 items-center gap-1.5" role="status" aria-live="polite">
        <span className="text-[13px] text-[var(--color-body)]">
          {state === "requesting" ? "Starting microphone…" : "Transcribing…"}
        </span>
        {state === "requesting" ? (
          <Button type="button" variant="ghost" size="sm" onClick={cancel} aria-label="Cancel dictation">
            <XIcon className="size-3.5" aria-hidden="true" />
          </Button>
        ) : null}
      </div>
    )
  }

  if (state === "ready") {
    return (
      <div className="flex shrink-0 items-center gap-1.5" role="status" aria-live="polite">
        <span className="text-[13px] text-[var(--color-body)]">Transcript ready</span>
        <Button type="button" variant="ghost" size="sm" onClick={cancel} aria-label="Cancel dictation">
          <XIcon className="size-3.5" aria-hidden="true" />
        </Button>
      </div>
    )
  }

  const microphoneButton = (
    <Button
      type="button"
      variant="quiet"
      size="icon"
      disabled={disabled || blocked}
      focusableWhenDisabled={blocked}
      aria-describedby={blocked ? blockedDescriptionId : undefined}
      onClick={() => void start()}
      aria-label="Start dictation"
      className="rounded-full aria-disabled:pointer-events-auto aria-disabled:cursor-not-allowed"
    >
      <MicIcon className="size-4" aria-hidden="true" />
    </Button>
  )

  return (
    <div className="flex min-w-0 shrink-0 items-center gap-1.5">
      {blocked ? (
        <>
          <span id={blockedDescriptionId} className="sr-only">{BLOCKED_MIC_DESCRIPTION}</span>
          <Tooltip>
            <TooltipTrigger render={microphoneButton} />
            <TooltipContent>{BLOCKED_MIC_DESCRIPTION}</TooltipContent>
          </Tooltip>
        </>
      ) : microphoneButton}
      {error ? (
        <span role="alert" className="max-w-64 text-[12px] leading-[1.35] text-[var(--color-ruby)]">
          {error}
        </span>
      ) : null}
    </div>
  )
}
