import { Fragment, useState } from "react"

import { Prose } from "@/components/ui/prose"
import { Button } from "@/components/ui/button"
import { useElapsedSeconds } from "@/hooks/use-elapsed-seconds"
import { sanitizeQuotingText } from "@/lib/aiw/candidate-feedback-sanitize"
import type { FeedbackChatMessage } from "@/lib/aiw/types"

const ASSISTANT_NAME = "Feedback assistant"
const RESPONDING = "Thinking…"
const STILL_WORKING = "Still writing. This can take a minute."
const REPLY_FAILED = "The reply failed. Try again."
export const SEND_FAILED = "Your message couldn’t be sent. Try again."

// The messages read at the steps report's 14 px text scale (owner pick, 5 Oct 2026).
function YouMessage({ text }: { text: string }) {
  return (
    <div className="ml-auto flex max-w-[92%] flex-col gap-1 rounded-[12px] rounded-tr-[4px] bg-[var(--color-accent)] px-3 py-2.5 text-[var(--color-invert)]">
      <span className="text-[11px] font-medium uppercase tracking-[0.1em] opacity-80">You</span>
      <p className="whitespace-pre-wrap break-words text-[14px] leading-[1.5]">{text}</p>
    </div>
  )
}

function AssistantMessage({ text }: { text: string }) {
  return (
    <div className="mr-auto flex max-w-[92%] flex-col gap-1 rounded-[12px] rounded-tl-[4px] bg-[var(--color-surface-subtle)] px-3 py-2.5">
      <span className="text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--color-body)]">{ASSISTANT_NAME}</span>
      <Prose body={text} variant="report" />
    </div>
  )
}

// Only a failure that happens while the chat is open is an alert. A screen reader
// would announce an older one again each time the chat opens.
function ChatFailure({
  text,
  isNew,
  onRetry,
  retryDisabled,
}: {
  text: string
  isNew: boolean
  onRetry: (() => void) | null
  retryDisabled: boolean
}) {
  return (
    <div
      role={isNew ? "alert" : undefined}
      className="mr-auto flex max-w-[92%] flex-col items-start gap-2 rounded-[12px] rounded-tl-[4px] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-3 py-2.5"
    >
      <p className="text-[14px] leading-[1.5] text-[var(--color-heading)]">{text}</p>
      {onRetry ? (
        <Button type="button" variant="neutral" size="sm" disabled={retryDisabled} onClick={onRetry}>
          Retry
        </Button>
      ) : null}
    </div>
  )
}

// Deterministic job-running row (DESIGN §8: named state and elapsed time, no
// animated dots). The row for a send still on its way anchors the clock at
// mount; a stored pending reply anchors it at its `created_at`, so the clock
// survives a reload.
function AssistantResponding({ startedAt }: { startedAt?: number }) {
  const elapsedSeconds = useElapsedSeconds(startedAt)
  return (
    <div role="status" className="mr-auto flex items-center gap-2 text-[14px] text-[var(--color-body)]">
      <span className="size-1.5 shrink-0 rounded-full bg-[var(--color-accent)]" aria-hidden="true" />
      {elapsedSeconds >= 60 ? STILL_WORKING : RESPONDING}
      <span className="tabular-nums" aria-hidden="true">
        {elapsedSeconds}s
      </span>
    </div>
  )
}

// Keeps the newest message in view. The sentinel is keyed by the item count and
// the last reply's status, so it remounts (and this ref runs) exactly when the
// list grows or a pending reply ends.
function scrollParentToEnd(node: HTMLDivElement | null): void {
  const body = node?.parentElement
  if (body) body.scrollTop = body.scrollHeight
}

function lastCandidateText(messages: FeedbackChatMessage[]): string | null {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index]
    if (message.role === "candidate" && message.text) return message.text
  }
  return null
}

// A question that never reached the Feedback assistant while another draft sat
// in the composer. It stays in the list with its own Retry until that Retry runs.
export interface UnsentMessage {
  /** Rises with each failed send. */
  id: number
  text: string
}

// The message list. A pending reply shows the running row in its place, and
// nothing once the chat is closed, because it will not be answered here. Only
// the last failed reply offers Retry, which resends the question before it. A
// delivered reply with no text reads as failed. The send still on its way
// sits right after the stored rows, where its stored rows land, so the handoff
// does not move it.
export function ChatTranscript({
  messages,
  pendingText,
  unsent,
  canSend,
  closed,
  limitReached,
  onSend,
  onRetryUnsent,
}: {
  messages: FeedbackChatMessage[]
  pendingText: string | null
  unsent: UnsentMessage[]
  canSend: boolean
  closed: boolean
  /** At the limit a Retry would only be refused, so no failed reply or unsent question offers one. */
  limitReached: boolean
  onSend: (text: string) => void
  onRetryUnsent: (message: UnsentMessage) => void
}) {
  // The list mounts with the loaded history each time the chat opens.
  const [atOpen] = useState(() => ({
    finishedIds: new Set(messages.filter((message) => message.status !== "pending").map((message) => message.id)),
    lastUnsentId: unsent.at(-1)?.id ?? 0,
  }))
  const last = messages.at(-1)
  const retryText =
    !limitReached && last?.role === "assistant" && (last.status === "failed" || !sanitizeQuotingText(last.text))
      ? lastCandidateText(messages)
      : null
  return (
    <>
      {messages.map((message) => {
        if (message.role === "candidate") return <YouMessage key={message.id} text={message.text ?? ""} />
        if (message.status === "pending") {
          return closed ? null : <AssistantResponding key={message.id} startedAt={Date.parse(message.created_at)} />
        }
        const text = message.status === "delivered" ? sanitizeQuotingText(message.text) : null
        if (text) return <AssistantMessage key={message.id} text={text} />
        return (
          <ChatFailure
            key={message.id}
            text={REPLY_FAILED}
            isNew={!atOpen.finishedIds.has(message.id)}
            onRetry={message === last && retryText ? () => onSend(retryText) : null}
            retryDisabled={!canSend}
          />
        )
      })}
      {pendingText === null ? null : (
        <>
          <YouMessage text={pendingText} />
          <AssistantResponding />
        </>
      )}
      {unsent.map((message) => (
        <Fragment key={`unsent-${message.id}`}>
          <YouMessage text={message.text} />
          <ChatFailure
            text={SEND_FAILED}
            isNew={message.id > atOpen.lastUnsentId}
            onRetry={limitReached ? null : () => onRetryUnsent(message)}
            retryDisabled={!canSend}
          />
        </Fragment>
      ))}
      <div
        key={`${messages.length}-${last?.status}-${pendingText === null ? 0 : 1}-${unsent.map((message) => message.id).join(".")}`}
        ref={scrollParentToEnd}
        aria-hidden="true"
      />
    </>
  )
}
