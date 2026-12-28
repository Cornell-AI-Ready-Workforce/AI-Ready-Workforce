import { Fragment } from "react"

import { Prose } from "@/components/ui/prose"
import { Button } from "@/components/ui/button"
import type { OldFailures } from "@/components/candidate/feedback-chat-old-failures"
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

// Only a new failure is an alert (feedback-chat-old-failures.ts).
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
// animated dots). The clock starts when the message was sent, or at a stored
// pending reply's `created_at`, so it survives a minimize and a reload.
function AssistantResponding({ startedAt }: { startedAt: number }) {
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

// The send that waits for its answer.
export interface PendingSend {
  text: string
  /** Epoch milliseconds. */
  startedAt: number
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
// does not move it. The rows the person has had before, such as the loaded
// history, stay outside the live region, so a screen reader reads only later ones.
export function ChatTranscript({
  messages,
  pendingSend,
  unsent,
  oldFailures,
  canSend,
  closed,
  limitReached,
  onSend,
  onRetryUnsent,
}: {
  messages: FeedbackChatMessage[]
  pendingSend: PendingSend | null
  unsent: UnsentMessage[]
  oldFailures: OldFailures
  canSend: boolean
  closed: boolean
  /** At the limit a Retry would only be refused, so no failed reply or unsent question offers one. */
  limitReached: boolean
  onSend: (text: string) => void
  onRetryUnsent: (message: UnsentMessage) => void
}) {
  const last = messages.at(-1)
  const retryText =
    !limitReached && last?.role === "assistant" && (last.status === "failed" || !sanitizeQuotingText(last.text))
      ? lastCandidateText(messages)
      : null
  const isOld = (message: FeedbackChatMessage) => oldFailures.replyIds.has(message.id)
  const storedRow = (message: FeedbackChatMessage) => {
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
        isNew={!isOld(message)}
        onRetry={message === last && retryText ? () => onSend(retryText) : null}
        retryDisabled={!canSend}
      />
    )
  }
  return (
    <>
      {messages.filter(isOld).map(storedRow)}
      {/* It mounts with the history, before any later row. While it is empty, the negative margin takes back the list's gap. */}
      <div aria-live="polite" className="flex flex-col gap-3 empty:-mb-3">
        {messages.filter((message) => !isOld(message)).map(storedRow)}
        {pendingSend === null ? null : (
          <>
            <YouMessage text={pendingSend.text} />
            <AssistantResponding startedAt={pendingSend.startedAt} />
          </>
        )}
        {unsent.map((message) => (
          <Fragment key={`unsent-${message.id}`}>
            <YouMessage text={message.text} />
            <ChatFailure
              text={SEND_FAILED}
              isNew={message.id > oldFailures.sendFailureId}
              onRetry={limitReached ? null : () => onRetryUnsent(message)}
              retryDisabled={!canSend}
            />
          </Fragment>
        ))}
      </div>
      <div
        key={`${messages.length}-${last?.status}-${pendingSend === null ? 0 : 1}-${unsent.map((message) => message.id).join(".")}`}
        ref={scrollParentToEnd}
        aria-hidden="true"
      />
    </>
  )
}
