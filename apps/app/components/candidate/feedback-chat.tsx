"use client"

import { createContext, Fragment, use, useRef, useState, type ReactNode } from "react"
import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowUpIcon } from "lucide-react"

import { Prose } from "@/components/ui/prose"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { useElapsedSeconds } from "@/hooks/use-elapsed-seconds"
import { useNarrowPage } from "@/hooks/use-narrow-page"
import { sanitizeQuotingText } from "@/lib/aiw/candidate-feedback-sanitize"
import { CandidateApiClient, CandidateApiError } from "@/lib/aiw/candidate-client"
import type {
  FeedbackChatClosedErrorCode,
  FeedbackChatMessage,
  FeedbackChatState,
  FluencyDimensionSection,
} from "@/lib/aiw/types"

// WS22 arm 3: the chat drawer beside the Task 1 report (owner mock
// feedback-chat-design.html, section `mock`). Owner pick 3A (15 Oct 2026,
// replaces L60): the drawer is open when the report loads, the person cannot
// hide it, and the report's load loads the history from GET …/feedback-chat.
// It starts with no messages and never blocks Begin Task 2. Each send is one
// POST that answers 202 with the stored question and a pending reply (L139);
// the drawer polls the history until no reply is pending. Owner pick 4B: each
// dimension card has a button that sends a message about that card.

// L139: the drawer polls the history this often while a reply is pending.
// L165: every second.
const POLL_INTERVAL_MS = 1000

const HEADING = "Chat about your feedback"
const ASSISTANT_NAME = "Feedback assistant"
const RESPONDING = "Thinking…"
const STILL_WORKING = "Still writing. This can take a minute."
const COMPOSER_LABEL = "Type a question"
const LOADING = "Loading the chat"
const LOAD_FAILED = "The chat couldn’t load."
const SEND_FAILED = "Your message couldn’t be sent. Try again."
const REPLY_FAILED = "The reply failed. Try again."
const TOO_LONG = "Your message is over 8,000 characters. Shorten it and send again."
const CLOSED = "The chat is closed."
const TALK_LABEL = "Let’s talk about this"

function talkMessage(dimensionLabel: string): string {
  return `Let’s talk about my feedback for ${dimensionLabel}`
}

// L90: the backend refuses a longer message with a 422, which the proxy turns
// into a generic error, so the drawer refuses it first. Counted in code points,
// as the backend counts them.
const MAX_MESSAGE_CHARACTERS = 8000

const CLOSED_ERROR_CODES: ReadonlySet<string> = new Set<FeedbackChatClosedErrorCode>([
  "feedback_chat_closed",
  "feedback_chat_not_in_arm",
  "feedback_chat_not_task_1",
  "feedback_chat_feedback_not_served",
  "feedback_chat_session_record_unavailable",
  "scoring_protocol_retired",
])

// Spec §6a: a closed or ineligible chat answers 409 with one of these codes.
// Retrying cannot help, so the drawer says the chat is closed instead.
function isChatClosedError(error: unknown): boolean {
  return error instanceof CandidateApiError && error.status === 409 && CLOSED_ERROR_CODES.has(error.errorCode)
}

// The backend refuses a message past the limit with this 409. The drawer then
// shows the limit line, as for a history load that reports the limit reached.
function isTurnLimitError(error: unknown): boolean {
  return error instanceof CandidateApiError && error.status === 409 && error.errorCode === "feedback_chat_turn_limit"
}

// Why the chat takes no more messages: it is closed for good, or every allowed
// message is sent. A refused send ends it before a load could report it.
type ChatEnd = "closed" | "limit" | null

function sendRefusal(error: unknown): ChatEnd {
  if (isChatClosedError(error)) return "closed"
  return isTurnLimitError(error) ? "limit" : null
}

function chatEnd(data: FeedbackChatState | undefined, loadError: unknown, refusedSend: ChatEnd): ChatEnd {
  if (refusedSend === "closed" || isChatClosedError(loadError) || data?.available === false) return "closed"
  if (data === undefined) return null
  return refusedSend === "limit" || data.candidate_message_count >= data.candidate_message_limit ? "limit" : null
}

// The line that ends the list once the chat takes no more messages. The limit
// line is mock-up 6b, After A.
function ChatEndStatus({ end, limit }: { end: ChatEnd; limit: number | undefined }) {
  if (end === null) return null
  return (
    <p role="status" className="text-[14px] text-[var(--color-body)]">
      {end === "closed" ? CLOSED : `You’ve sent all ${limit} messages.`}
    </p>
  )
}

// L139: a reply whose job has not finished. The server ends every pending row
// as delivered or failed, so the drawer never times one out itself.
function hasPendingReply(messages: FeedbackChatMessage[] | undefined): boolean {
  return messages?.some((message) => message.status === "pending") ?? false
}

// Nothing sends while a send waits for its answer or a stored reply is pending.
function awaitingReply(messages: FeedbackChatMessage[], pendingText: string | null): boolean {
  return pendingText !== null || hasPendingReply(messages)
}

// Suggestion chips (spec L55); one task has its own first chip (L576).
function feedbackChatChips(dimensionLabel: string | null, oneTask: boolean): string[] {
  return [
    oneTask ? "What can I do better next time I work with AI?" : "What can I try to score better next time?",
    ...(dimensionLabel ? [`Why did I lose points on ${dimensionLabel}?`] : []),
    "Help me understand this feedback",
  ]
}

type ChipDimension = Pick<FluencyDimensionSection, "label" | "score" | "score_out_of_5">

// The lowest-scoring dimension for the middle chip: exact score first, the
// shown score when the exact one is missing; the first one wins a tie.
function lowestScoringLabel(sections: ChipDimension[]): string | null {
  const rank = (section: (typeof sections)[number]) => section.score ?? (section.score_out_of_5 ?? 5) / 5
  let lowest: (typeof sections)[number] | null = null
  for (const section of sections) {
    if (!lowest || rank(section) < rank(lowest)) lowest = section
  }
  return lowest?.label ?? null
}

// At 1040 px and below the drawer sits in the report, before the reflection;
// above it the drawer is a column beside the report. The server and hydration
// renders take the column, and React then re-renders at the real width.
// The drawer reads at the steps report's 14 px text scale (owner pick, 5 Oct
// 2026). The composer stays 16 px: a smaller input makes iPhone Safari zoom in.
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
      <span className="text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--color-muted)]">{ASSISTANT_NAME}</span>
      <Prose body={text} variant="report" />
    </div>
  )
}

function ChatFailure({
  text,
  onRetry,
  retryDisabled,
}: {
  text: string
  onRetry: (() => void) | null
  retryDisabled: boolean
}) {
  return (
    <div
      role="alert"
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
      <span className="tabular-nums text-[var(--color-muted)]" aria-hidden="true">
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
interface UnsentMessage {
  id: number
  text: string
}

// The message list. A pending reply shows the running row in its place, and
// nothing once the chat is closed, because it will not be answered here. Only
// the last failed reply offers Retry, which resends the question before it. A
// delivered reply with no text reads as failed. The send still on its way
// sits right after the stored rows, where its stored rows land, so the handoff
// does not move it.
function ChatTranscript({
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

// The chips show only until the first message (pilot feedback item 09).
function ChatChips({
  source,
  messages,
  pendingText,
  unsent,
  disabled,
  onSend,
}: {
  source: FeedbackChatSource
  messages: FeedbackChatMessage[]
  pendingText: string | null
  unsent: UnsentMessage[]
  disabled: boolean
  onSend: (text: string) => void
}) {
  if (pendingText !== null || unsent.length > 0 || messages.some((message) => message.role === "candidate")) return null
  const chips = feedbackChatChips(lowestScoringLabel(source.dimensions), source.oneTask)
  return (
    <div className="flex flex-wrap gap-1.5 border-t border-border-default px-4 py-2.5">
      {chips.map((chip) => (
        <Button
          key={chip}
          type="button"
          variant="ghost"
          size="sm"
          disabled={disabled}
          onClick={() => onSend(chip)}
          className="h-auto whitespace-normal rounded-full border-[var(--color-accent)] bg-[var(--color-surface-card)] py-1 text-left text-[13px]"
        >
          {chip}
        </Button>
      ))}
    </div>
  )
}

export interface FeedbackChatSource {
  sessionId: string
  /** The 4D sections; the middle chip names the lowest-scoring one. */
  dimensions: ChipDimension[]
  oneTask: boolean
}

// The chat's one state owner, shared by the drawer and the cards' talk
// buttons. It mounts with the report, so the history loads, and the backend
// logs the chat as opened, when the report loads (owner pick 3A). With no
// source (the chat is not available, or it ended at the Task 2 launch) it
// loads nothing and returns null.
function useFeedbackChat(source: FeedbackChatSource | null) {
  const sessionId = source?.sessionId ?? null
  const client = sessionId === null ? null : new CandidateApiClient(sessionId)
  const queryClient = useQueryClient()
  const queryKey = ["feedback-chat", sessionId]
  const chat = useQuery({
    queryKey,
    queryFn: client === null ? skipToken : ({ signal }) => client.getFeedbackChat(signal),
    // Only a send and the poll change the history after the first load.
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    // A poll result replaces the list; polling stops once no reply is pending,
    // or once a load answers that the chat is closed (a later load cannot reopen it).
    refetchInterval: (query) =>
      !isChatClosedError(query.state.error) && hasPendingReply(query.state.data?.messages) ? POLL_INTERVAL_MS : false,
    retry: (failureCount, error) => failureCount < 1 && !isChatClosedError(error),
  })
  const [draft, setDraft] = useState("")
  // Mirrors `draft` for `send`, which reads it after an await.
  const draftRef = useRef("")
  const [pendingText, setPendingText] = useState<string | null>(null)
  const [unsent, setUnsent] = useState<UnsentMessage[]>([])
  const unsentIdRef = useRef(0)
  const [sendError, setSendError] = useState<string | null>(null)
  const [refusedSend, setRefusedSend] = useState<ChatEnd>(null)
  // `pendingText` is a render behind a synchronous second press, so the
  // re-entry guard is a ref.
  const inFlightRef = useRef(false)
  const narrow = useNarrowPage()
  const drawerRef = useRef<HTMLElement>(null)

  const messages = chat.data?.messages ?? []
  // A failed poll keeps the loaded history, so these read the data, not the
  // last fetch: the transcript, chips and composer stay as they were.
  const end = chatEnd(chat.data, chat.error, refusedSend)
  const available = chat.data !== undefined && end === null
  const canSend = available && !awaitingReply(messages, pendingText)

  function changeDraft(value: string): void {
    draftRef.current = value
    setDraft(value)
  }

  // Only a composer send clears the composer; a chip, a talk button or a Retry
  // leaves any draft in place. Only the Retry of an unsent question removes it;
  // other sends leave earlier unsent questions in the list.
  async function send(text: string, from: "composer" | "button" | UnsentMessage): Promise<void> {
    const body = text.trim()
    if (!body || !canSend || client === null || inFlightRef.current) return
    if (Array.from(body).length > MAX_MESSAGE_CHARACTERS) {
      setSendError(TOO_LONG)
      return
    }
    inFlightRef.current = true
    setPendingText(body)
    setSendError(null)
    if (typeof from === "object") setUnsent((current) => current.filter((message) => message.id !== from.id))
    if (from === "composer") changeDraft("")
    // No try/finally: the React Compiler cannot lower a finalizer clause.
    try {
      const turn = await client.sendFeedbackChatMessage(body)
      queryClient.setQueryData<FeedbackChatState>(queryKey, (current) =>
        current ? { ...current, messages: [...current.messages, turn.message, turn.reply] } : current,
      )
    } catch (error) {
      const refusal = sendRefusal(error)
      if (refusal) {
        setRefusedSend(refusal)
      } else if (draftRef.current.trim()) {
        unsentIdRef.current += 1
        const id = unsentIdRef.current
        setUnsent((current) => [...current, { id, text: body }])
      } else {
        setSendError(SEND_FAILED)
        changeDraft(body)
      }
    }
    inFlightRef.current = false
    setPendingText(null)
  }

  // Owner pick 4B: a card's button sends a plain message by the chips' path.
  // At 1040 px and below the drawer sits in the report; bring it into view.
  function talkAbout(dimensionLabel: string): void {
    void send(talkMessage(dimensionLabel), "button")
    if (!narrow) return
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    drawerRef.current?.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" })
  }

  if (source === null) return null
  return {
    chat,
    source,
    messages,
    end,
    available,
    canSend,
    draft,
    changeDraft,
    pendingText,
    unsent,
    sendError,
    send,
    talkAbout,
    narrow,
    drawerRef,
  }
}

const FeedbackChatContext = createContext<ReturnType<typeof useFeedbackChat>>(null)

// With a null source the drawer and the talk rows render nothing.
export function FeedbackChatProvider({ source, children }: { source: FeedbackChatSource | null; children: ReactNode }) {
  const chat = useFeedbackChat(source)
  return <FeedbackChatContext value={chat}>{children}</FeedbackChatContext>
}

// The drawer shows in one place at a time: in the column beside the report
// above 1040 px, and in the report, where the offer card was, at and below it.
// Outside a FeedbackChatProvider it renders nothing.
export function FeedbackChatDrawer({ placement }: { placement: "column" | "report" }) {
  const state = use(FeedbackChatContext)
  if (state === null || state.narrow !== (placement === "report")) return null
  const { chat, source, messages, end, available, canSend, draft, changeDraft, pendingText, unsent, sendError, send, drawerRef } =
    state
  const closed = end === "closed"

  return (
    <aside
      ref={drawerRef}
      aria-label="Chat about your feedback"
      // At every width the drawer is at least 460 px tall and at most 640 px or
      // the viewport height less 32 px, whichever is smaller, so a short screen
      // keeps the composer in view (L188). Above 1040 px it is a sticky column:
      // on load its top lines up with the report card's top, and while the page
      // scrolls it sticks 16 px below the viewport top.
      className="flex max-h-[min(640px,calc(100dvh_-_32px))] min-h-[460px] min-w-0 flex-col overflow-hidden rounded-[var(--radius-card)] border border-border-default bg-surface-card shadow-[var(--shadow-soft)] min-[1041px]:sticky min-[1041px]:top-4 min-[1041px]:self-start"
    >
      <div className="flex items-center gap-2 border-b border-border-default px-4 py-3">
        <h2 className="flex-1 text-[15px] font-medium text-[var(--color-heading)]">{HEADING}</h2>
      </div>
      <div aria-live="polite" className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
        {chat.isPending ? (
          <p role="status" className="text-[14px] text-[var(--color-body)]">{LOADING}</p>
        ) : null}
        {chat.isError && chat.data === undefined && !closed ? (
          <div role="alert" className="flex flex-col items-start gap-2">
            <p className="text-[14px] text-[var(--color-ruby)]">{LOAD_FAILED}</p>
            <Button type="button" variant="neutral" size="sm" disabled={chat.isFetching} onClick={() => void chat.refetch()}>
              Retry
            </Button>
          </div>
        ) : null}
        <ChatTranscript
          messages={messages}
          pendingText={pendingText}
          unsent={unsent}
          canSend={canSend}
          closed={closed}
          limitReached={end === "limit"}
          onSend={(text) => void send(text, "button")}
          onRetryUnsent={(message) => void send(message.text, message)}
        />
        <ChatEndStatus end={end} limit={chat.data?.candidate_message_limit} />
      </div>
      {available ? (
        <ChatChips
          source={source}
          messages={messages}
          pendingText={pendingText}
          unsent={unsent}
          disabled={!canSend}
          onSend={(text) => void send(text, "button")}
        />
      ) : null}
      {/* The workspace composer's box and keys (chat-composer.tsx), kept
          separate because that one carries context chips, queueing and dictation.
          The draft grows to six lines, then scrolls (pilot feedback item 10). Its
          32 px line box centres one line on the send button. */}
      <div className="px-4 py-2">
        <form
          className="flex items-end gap-2.5 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-3 py-2.5 shadow-[var(--shadow-soft)] has-[textarea:focus]:ring-2 has-[textarea:focus]:ring-[var(--color-accent)]"
          onSubmit={(event) => {
            event.preventDefault()
            void send(draft, "composer")
          }}
        >
          <Textarea
            rows={1}
            value={draft}
            onChange={(event) => changeDraft(event.target.value)}
            onKeyDown={(event) => {
              // Enter during IME composition confirms the composed text; it must not send.
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                event.currentTarget.form?.requestSubmit()
              }
            }}
            placeholder={COMPOSER_LABEL}
            aria-label={COMPOSER_LABEL}
            disabled={!available}
            className="max-h-38 min-h-8 flex-1 resize-none border-0 bg-transparent px-0 py-1 text-[16px] leading-[1.5] text-[var(--color-label)] shadow-none outline-none placeholder:text-[var(--color-muted)] focus-visible:border-0 focus-visible:ring-0"
          />
          <Button
            type="submit"
            variant="dark"
            aria-label="Send message"
            disabled={!canSend || !draft.trim()}
            className="size-8 shrink-0 rounded-full p-0"
          >
            <ArrowUpIcon className="size-4" aria-hidden="true" />
          </Button>
        </form>
      </div>
      {sendError ? (
        <p role="alert" className="px-4 pb-3 text-[14px] leading-[1.5] text-[var(--color-ruby)]">{sendError}</p>
      ) : null}
    </aside>
  )
}

// Owner pick 4B: the bottom row of a dimension card. It shows only while the
// chat takes messages, and its button is off whenever the chips are (a reply
// pending or a send in flight). Its accessible name adds the card's dimension,
// so the four buttons differ for assistive technology while the visible text
// stays the same. Outside a FeedbackChatProvider it renders nothing.
export function FeedbackChatTalkRow({ dimensionLabel }: { dimensionLabel: string }) {
  const state = use(FeedbackChatContext)
  if (!state?.available) return null
  return (
    <div className="flex items-center gap-2 border-t border-border-default pt-3">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        aria-label={`${TALK_LABEL}: ${dimensionLabel}`}
        disabled={!state.canSend}
        onClick={() => state.talkAbout(dimensionLabel)}
      >
        {TALK_LABEL}
      </Button>
    </div>
  )
}
