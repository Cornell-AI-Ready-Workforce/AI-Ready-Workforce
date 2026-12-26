"use client"

import { createContext, use, useRef, useState, type ReactNode } from "react"
import { flushSync } from "react-dom"
import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowUpIcon, MinusIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { ChatChips } from "@/components/candidate/feedback-chat-chips"
import type { ChipDimension } from "@/components/candidate/feedback-chat-chip-list"
import { MinimizedChat } from "@/components/candidate/feedback-chat-minimized"
import { useOldFailures } from "@/components/candidate/feedback-chat-old-failures"
import { ChatTranscript, SEND_FAILED, type UnsentMessage } from "@/components/candidate/feedback-chat-transcript"
import { Textarea } from "@/components/ui/textarea"
import { useNarrowPage } from "@/hooks/use-narrow-page"
import { CandidateApiClient, CandidateApiError } from "@/lib/aiw/candidate-client"
import type {
  FeedbackChatClosedErrorCode,
  FeedbackChatMessage,
  FeedbackChatState,
} from "@/lib/aiw/types"

// WS22 arm 3: the chat with the Task 1 report. The chat is open when the report
// loads, and the report's load loads the history from GET …/feedback-chat
// (owner pick 3A, 15 Oct 2026). Above 1160 px it is a window in the page's
// bottom right corner, and the person can minimize it to a button (L787).
// It starts with no messages and never blocks Begin Task 2. Each send is one
// POST that answers 202 with the stored question and a pending reply (L139);
// the chat polls the history until no reply is pending. Owner pick 4B: each
// dimension card has a button that sends a message about that card.

// L139: the chat polls the history this often while a reply is pending.
// L165: every second.
const POLL_INTERVAL_MS = 1000

const HEADING = "Chat about your feedback"
const COMPOSER_LABEL = "Type a question"
const LOADING = "Loading the chat"
const LOAD_FAILED = "The chat couldn’t load."
const TOO_LONG = "Your message is over 8,000 characters. Shorten it and send again."
const CLOSED = "The chat is closed."
const MINIMIZE_LABEL = "Minimize chat"
const TALK_LABEL = "Let’s talk about this"

function talkMessage(dimensionLabel: string): string {
  return `Let’s talk about my feedback for ${dimensionLabel}`
}

// L90: the backend refuses a longer message with a 422, which the proxy turns
// into a generic error, so the chat refuses it first. Counted in code points,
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
// Retrying cannot help, so the window says the chat is closed instead.
function isChatClosedError(error: unknown): boolean {
  return error instanceof CandidateApiError && error.status === 409 && CLOSED_ERROR_CODES.has(error.errorCode)
}

// The backend refuses a message past the limit with this 409. The window then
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
// as delivered or failed, so the chat never times one out itself.
function hasPendingReply(messages: FeedbackChatMessage[] | undefined): boolean {
  return messages?.some((message) => message.status === "pending") ?? false
}

// Nothing sends while a send waits for its answer or a stored reply is pending.
function awaitingReply(messages: FeedbackChatMessage[], pendingText: string | null): boolean {
  return pendingText !== null || hasPendingReply(messages)
}

export interface FeedbackChatSource {
  sessionId: string
  /** The 4D sections; the middle chip names the lowest-scoring one. */
  dimensions: ChipDimension[]
  oneTask: boolean
}

// The chat's one state owner, shared by the window and the cards' talk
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
  const failureIdRef = useRef(0)
  const [sendError, setSendError] = useState<{ id: number; text: string } | null>(null)
  const [refusedSend, setRefusedSend] = useState<ChatEnd>(null)
  // `pendingText` is a render behind a synchronous second press, so the
  // re-entry guard is a ref.
  const inFlightRef = useRef(false)
  const narrow = useNarrowPage()
  const windowRef = useRef<HTMLElement>(null)
  // The replies that had finished when the person minimized the chat; null while
  // it is open. A later one marks the button.
  const [repliesAtMinimize, setRepliesAtMinimize] = useState<number | null>(null)
  const openButtonRef = useRef<HTMLButtonElement>(null)
  const composerRef = useRef<HTMLTextAreaElement>(null)

  const messages = chat.data?.messages ?? []
  // A failed poll keeps the loaded history, so these read the data, not the
  // last fetch: the transcript, chips and composer stay as they were.
  const end = chatEnd(chat.data, chat.error, refusedSend)
  const available = chat.data !== undefined && end === null
  const canSend = available && !awaitingReply(messages, pendingText)
  const finishedReplies = messages.filter((message) => message.role === "assistant" && message.status !== "pending").length
  // The window in the report has no minimize control, so it is never minimized.
  const minimized = !narrow && repliesAtMinimize !== null
  const oldFailures = useOldFailures(
    narrow ? "report" : minimized ? "minimized" : "corner",
    chat.data?.messages,
    chat.errorUpdateCount,
    Math.max(sendError?.id ?? 0, unsent.at(-1)?.id ?? 0),
  )

  function changeDraft(value: string): void {
    draftRef.current = value
    setDraft(value)
  }

  function nextFailureId(): number {
    failureIdRef.current += 1
    return failureIdRef.current
  }

  // The pressed control goes away, so focus moves to the control that replaces it.
  function minimize(): void {
    // Until the history loads, its replies are not counted, so none of them is new.
    flushSync(() => setRepliesAtMinimize(chat.data === undefined ? Infinity : finishedReplies))
    openButtonRef.current?.focus()
  }

  function reopen(): void {
    flushSync(() => setRepliesAtMinimize(null))
    // A chat that takes no messages has its composer off, so the window takes focus.
    if (composerRef.current?.disabled) windowRef.current?.focus()
    else composerRef.current?.focus()
  }

  // Only a composer send clears the composer; a chip, a talk button or a Retry
  // leaves any draft in place. Only the Retry of an unsent question removes it;
  // other sends leave earlier unsent questions in the list.
  async function send(text: string, from: "composer" | "button" | UnsentMessage): Promise<void> {
    const body = text.trim()
    if (!body || !canSend || client === null || inFlightRef.current) return
    if (Array.from(body).length > MAX_MESSAGE_CHARACTERS) {
      setSendError({ id: nextFailureId(), text: TOO_LONG })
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
      if (refusal) flushSync(() => setRefusedSend(refusal))
      // A failed send leaves no reply to mark, so a minimized chat opens to show
      // it. Focus moves only from the button that goes away.
      if (openButtonRef.current && document.activeElement === openButtonRef.current) reopen()
      else flushSync(() => setRepliesAtMinimize(null))
      if (!refusal) {
        const id = nextFailureId()
        if (draftRef.current.trim()) {
          setUnsent((current) => [...current, { id, text: body }])
        } else {
          setSendError({ id, text: SEND_FAILED })
          changeDraft(body)
        }
      }
    }
    inFlightRef.current = false
    setPendingText(null)
  }

  // Owner pick 4B: a card's button sends a plain message by the chips' path.
  // A minimized chat opens. At 1160 px and below the window sits in the report;
  // bring it into view.
  function talkAbout(dimensionLabel: string): void {
    if (minimized) reopen()
    void send(talkMessage(dimensionLabel), "button")
    if (!narrow) return
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    windowRef.current?.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" })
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
    oldFailures,
    send,
    talkAbout,
    narrow,
    windowRef,
    minimized,
    newReply: repliesAtMinimize !== null && finishedReplies > repliesAtMinimize,
    minimize,
    reopen,
    openButtonRef,
    composerRef,
  }
}

const FeedbackChatContext = createContext<ReturnType<typeof useFeedbackChat>>(null)

// With a null source the window and the talk rows render nothing.
export function FeedbackChatProvider({ source, children }: { source: FeedbackChatSource | null; children: ReactNode }) {
  const chat = useFeedbackChat(source)
  return <FeedbackChatContext value={chat}>{children}</FeedbackChatContext>
}

// One height from the first paint, so the header stays in place when a message arrives.
const CORNER =
  "fixed right-5 bottom-5 z-40 h-[min(640px,calc(100dvh_-_40px))] w-(--chat-w) shadow-[var(--shadow-ambient)] ring-1 ring-[var(--color-border-strong)]"
// At most the viewport height less 32 px, so a short screen keeps the composer in view (L188).
const IN_REPORT =
  "max-h-[min(640px,calc(100dvh_-_32px))] min-h-[460px] min-w-0 border border-border-default shadow-[var(--shadow-soft)]"

// The window shows in one place at a time: in the page's bottom right corner
// above 1160 px, and in the report, before the reflection, at and below it. The
// server and hydration renders take the corner, and React then re-renders at
// the real width. Outside a FeedbackChatProvider it renders nothing.
export function FeedbackChatWindow({ placement }: { placement: "corner" | "report" }) {
  const state = use(FeedbackChatContext)
  if (state === null || state.narrow !== (placement === "report")) return null
  const { minimized, newReply, reopen, openButtonRef } = state
  if (minimized) return <MinimizedChat label={HEADING} newReply={newReply} onOpen={reopen} ref={openButtonRef} />
  return <OpenChat state={state} corner={placement === "corner"} />
}

function OpenChat({ state, corner }: { state: NonNullable<ReturnType<typeof useFeedbackChat>>; corner: boolean }) {
  const { chat, source, messages, end, available, canSend, draft, changeDraft, pendingText, unsent, sendError, send } = state
  const { windowRef, minimize, composerRef, oldFailures } = state
  const closed = end === "closed"

  return (
    <aside
      ref={windowRef}
      aria-label={HEADING}
      tabIndex={corner ? -1 : undefined}
      className={`flex flex-col overflow-hidden rounded-[var(--radius-card)] bg-surface-card outline-none ${corner ? CORNER : IN_REPORT}`}
    >
      <div className="flex items-center gap-2 border-b border-border-default px-4 py-3">
        <h2 className="flex-1 text-[15px] font-medium text-[var(--color-heading)]">{HEADING}</h2>
        {corner ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label={MINIMIZE_LABEL}
            onClick={minimize}
            className="-my-1 -mr-1.5 size-8 border-transparent p-0"
          >
            <MinusIcon className="size-4" aria-hidden="true" />
          </Button>
        ) : null}
      </div>
      <div aria-live="polite" className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
        {chat.isPending ? (
          <p role="status" className="text-[14px] text-[var(--color-body)]">{LOADING}</p>
        ) : null}
        {chat.isError && chat.data === undefined && !closed ? (
          <div role={chat.errorUpdateCount > oldFailures.loadErrors ? "alert" : undefined} className="flex flex-col items-start gap-2">
            <p className="text-[14px] text-[var(--color-ruby)]">{LOAD_FAILED}</p>
            <Button type="button" variant="neutral" size="sm" disabled={chat.isFetching} onClick={() => void chat.refetch()}>
              Retry
            </Button>
          </div>
        ) : null}
        {chat.data ? (
          <ChatTranscript
            messages={messages}
            pendingText={pendingText}
            unsent={unsent}
            oldFailures={oldFailures}
            canSend={canSend}
            closed={closed}
            limitReached={end === "limit"}
            onSend={(text) => void send(text, "button")}
            onRetryUnsent={(message) => void send(message.text, message)}
          />
        ) : null}
        <ChatEndStatus end={end} limit={chat.data?.candidate_message_limit} />
      </div>
      {available ? (
        <ChatChips
          dimensions={source.dimensions}
          oneTask={source.oneTask}
          messages={messages}
          sending={pendingText !== null || unsent.length > 0}
          disabled={!canSend}
          onSend={(text) => void send(text, "button")}
        />
      ) : null}
      {/* The workspace composer's box and keys (chat-composer.tsx), kept
          separate because that one carries context chips, queueing and dictation.
          The draft grows to six lines, then scrolls (pilot feedback item 10). Its
          32 px line box centres one line on the send button. The text is 16 px: a
          smaller input makes iPhone Safari zoom in. */}
      <div className="px-4 pt-2 pb-4">
        <form
          className="flex items-end gap-2.5 rounded-[var(--radius-card)] border border-[var(--color-border-control)] bg-[var(--color-surface-card)] px-3 py-2.5 shadow-[var(--shadow-soft)] has-[textarea:focus]:ring-2 has-[textarea:focus]:ring-[var(--color-accent)]"
          onSubmit={(event) => {
            event.preventDefault()
            void send(draft, "composer")
          }}
        >
          <Textarea
            ref={composerRef}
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
            className="max-h-38 min-h-8 flex-1 resize-none border-0 bg-transparent px-0 py-1 text-[16px] leading-[1.5] text-[var(--color-label)] shadow-none outline-none placeholder:text-[var(--color-body)] focus-visible:border-0 focus-visible:ring-0"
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
        <p
          key={sendError.id}
          role={sendError.id > oldFailures.sendFailureId ? "alert" : undefined}
          className="px-4 pb-3 text-[14px] leading-[1.5] text-[var(--color-ruby)]"
        >
          {sendError.text}
        </p>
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
