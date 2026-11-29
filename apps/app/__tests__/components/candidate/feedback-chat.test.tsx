/**
 * WS22 arm 3 chat drawer on the Task 1 report (spec §6, C2; L90, L94, L137,
 * L139; owner picks 3A and 4B): open with the history loaded when the report
 * loads, no offer card or close control, the three suggestion chips, the cards'
 * talk buttons, sends through the BFF route, the length limit, the pending
 * reply the POST answers with and the poll that ends it, the running and
 * failed-reply states, the drawer's place at each width, the reply's text scale
 * and quote block, the message limit, and closing when Task 2 begins without
 * Begin Task 2 waiting on it.
 */

import { act } from "react"
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest"
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { renderWithQuery } from "../../render-with-query"
import { stepsTask1Snapshot } from "../../fixtures/steps-debriefs"
import type { FeedbackChatMessage, FeedbackChatState } from "@/lib/aiw/types"

const { mockLaunchNextAttempt, mockSubmitReaction, mockSubmitReflection, mockPush, mockRefresh } = vi.hoisted(() => ({
  mockLaunchNextAttempt: vi.fn(),
  mockSubmitReaction: vi.fn(),
  mockSubmitReflection: vi.fn(),
  mockPush: vi.fn(),
  mockRefresh: vi.fn(),
}))

vi.mock("next/navigation", () => {
  const router = { push: mockPush, refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: mockLaunchNextAttempt,
  submitFeedbackReactionAction: mockSubmitReaction,
  submitSelfReflectionAction: mockSubmitReflection,
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"

const CHAT_URL = "/api/candidate/session-1/feedback-chat"
const MESSAGES_URL = `${CHAT_URL}/messages`
const NEXT_TIME = "What can I try to score better next time?"
const TALK = "Let’s talk about this"
// Every talk button's accessible name: the visible text, then its card.
const TALK_NAME = new RegExp(`^${TALK}: `)
// The four dimension cards, in page order: anchor key and label.
const CARDS = [
  ["delegation", "Delegation"],
  ["description", "Description"],
  ["discernment", "Discernment"],
  ["diligence", "Diligence"],
] as const
// The backend's cap on the person's messages.
const LIMIT = 40
// The fake clock starts here; stored rows default to this time.
const NOW = "2026-09-29T10:00:00Z"

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
}

function message(overrides: Partial<FeedbackChatMessage> & Pick<FeedbackChatMessage, "id" | "role">): FeedbackChatMessage {
  return { text: null, status: "delivered", created_at: NOW, ...overrides }
}

let turnCount = 0

function turn(text: string, reply: Partial<FeedbackChatMessage>) {
  turnCount += 1
  return {
    message: message({ id: `q-${turnCount}`, role: "candidate", text }),
    reply: message({ id: `a-${turnCount}`, role: "assistant", ...reply }),
  }
}

// The stored history that GET answers with.
let stored: FeedbackChatMessage[] = []
// The next this many history loads answer 502.
let failingLoads = 0
// Once true, history loads answer the closed 409 (Task 2 began in another tab).
let closedOnServer = false

// L139: the backend stores the question and a pending reply, then answers 202.
function pendingTurn(text: string): Response {
  const exchange = turn(text, { status: "pending", text: "", created_at: new Date().toISOString() })
  stored = [...stored, exchange.message, exchange.reply]
  return jsonResponse(exchange, 202)
}

// The reply job ends; the next load reads the result.
function finishReply(reply: Partial<FeedbackChatMessage>): void {
  stored = stored.map((row) => (row.status === "pending" ? { ...row, status: "delivered", ...reply } : row))
}

let fetchMock: Mock<(url: string, init?: RequestInit) => Promise<Response>>

function routeFetch(handlers: {
  history?: FeedbackChatState
  send?: (body: { text: string }) => Promise<Response> | Response
}): void {
  const history = handlers.history ?? {
    available: true,
    opened: false,
    messages: [],
    suggestion_chips: [],
    candidate_message_count: 0,
    candidate_message_limit: LIMIT,
  }
  stored = [...history.messages]
  failingLoads = 0
  closedOnServer = false
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === CHAT_URL && closedOnServer) {
      return jsonResponse({ detail: "closed", error_code: "feedback_chat_closed" }, 409)
    }
    if (url === CHAT_URL && failingLoads > 0) {
      failingLoads -= 1
      return jsonResponse({ detail: "unavailable" }, 502)
    }
    if (url === CHAT_URL) return jsonResponse({ ...history, messages: stored })
    if (url === MESSAGES_URL && init?.method === "POST" && handlers.send) {
      return handlers.send(JSON.parse(String(init.body)) as { text: string })
    }
    throw new Error(`unexpected fetch ${url}`)
  })
  vi.stubGlobal("fetch", fetchMock)
}

function drawer(): HTMLElement {
  return screen.getByRole("complementary", { name: "Chat about your feedback" })
}

function talkButton(label: string): HTMLElement {
  return screen.getByRole("button", { name: `${TALK}: ${label}` })
}

async function renderArm3(overrides = {}) {
  const view = renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback_chat", overrides)} />)
  await waitFor(() => expect(within(drawer()).queryByText("Loading the chat")).toBeNull())
  return view
}

function chatLoads(): number {
  return fetchMock.mock.calls.filter(([url]) => url === CHAT_URL).length
}

// Moves the fake clock one poll interval on and waits for that load.
async function nextPoll(): Promise<void> {
  const loads = chatLoads()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000)
  })
  await waitFor(() => expect(chatLoads()).toBeGreaterThan(loads))
}

function shownSeconds(running: HTMLElement): number {
  return Number(/(\d+)s$/.exec(running.textContent ?? "")?.[1])
}

// user-event waits on the same fake clock as the drawer.
function setupUser() {
  return userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) })
}

function sentBodies(): string[] {
  return fetchMock.mock.calls
    .filter(([url]) => url === MESSAGES_URL)
    .map(([, init]) => (JSON.parse(String((init as RequestInit).body)) as { text: string }).text)
}

describe("feedback chat drawer", () => {
  beforeEach(() => {
    mockLaunchNextAttempt.mockReset()
    mockSubmitReaction.mockReset()
    mockSubmitReflection.mockReset()
    mockPush.mockReset()
    mockRefresh.mockReset()
    window.sessionStorage.clear()
    // The clock moves with real time, so waits still work; tests jump it for polls.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.setSystemTime(new Date(NOW))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it("opens with the report: loads the history once on load, with the new heading and no offer card or close control", async () => {
    routeFetch({})
    renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback_chat")} />)

    // Owner pick 3A: the drawer is there from the report's load and loads the history at once.
    expect(drawer()).toHaveClass("flex")
    await waitFor(() => expect(within(drawer()).queryByText("Loading the chat")).toBeNull())
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(within(drawer()).getByRole("heading", { name: "Chat about your feedback" })).toBeInTheDocument()
    expect(screen.queryByText("Would you like to talk about your feedback?")).toBeNull()
    expect(screen.queryByRole("button", { name: "Talk about it" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Hide the chat" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Close the chat" })).toBeNull()
    // L137: "Feedback assistant" names replies only; no reply shows yet.
    expect(within(drawer()).queryByText("Feedback assistant")).toBeNull()
    expect(within(drawer()).queryByText("You")).toBeNull()
    // The icon-only send control carries no text.
    expect(
      within(drawer())
        .getAllByRole("button")
        .map((button) => button.textContent)
        .filter(Boolean),
    ).toEqual([NEXT_TIME, "Why did I lose points on Discernment?", "Help me understand this feedback"])
    expect(within(drawer()).getByRole("button", { name: NEXT_TIME })).toHaveClass("text-[13px]")
    expect(within(drawer()).getByRole("textbox", { name: "Type a question" })).toBeInTheDocument()
    expect(drawer()).not.toHaveTextContent("Closes when")
    expect(fetchMock).toHaveBeenCalledWith(CHAT_URL, expect.objectContaining({ method: "GET" }))
  })

  it.each([
    [false, "smooth"],
    [true, "auto"],
  ] as const)(
    "at 1040 px and below puts the drawer in the report before the reflection, and a talk press brings it into view (reduced motion %s)",
    async (reduceMotion, behavior) => {
      vi.stubGlobal("matchMedia", (query: string) => ({
        matches: query === "(width < 1041px)" || (reduceMotion && query === "(prefers-reduced-motion: reduce)"),
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      }))
      const scroll = vi.spyOn(Element.prototype, "scrollIntoView")
      routeFetch({ send: ({ text }) => pendingTurn(text) })
      const user = setupUser()
      await renderArm3()

      expect(screen.getAllByRole("complementary", { name: "Chat about your feedback" })).toHaveLength(1)
      const reflect = screen.getByRole("heading", { name: "Reflect on Task 1" })
      expect(drawer().compareDocumentPosition(reflect)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
      expect(document.getElementById("report-section-diligence")?.compareDocumentPosition(drawer())).toBe(
        Node.DOCUMENT_POSITION_FOLLOWING,
      )

      await user.click(talkButton("Discernment"))
      expect(scroll).toHaveBeenCalledTimes(1)
      expect(scroll.mock.contexts[0]).toBe(drawer())
      expect(scroll).toHaveBeenCalledWith({ behavior, block: "start" })
      scroll.mockRestore()
    },
  )

  it("sends each card's talk message by the chip path and leaves the draft in the composer", async () => {
    // Each reply is delivered at once, so the next press is open straight away.
    routeFetch({
      send: ({ text }) => {
        const exchange = turn(text, { text: `Reply to: ${text}` })
        stored = [...stored, exchange.message, exchange.reply]
        return jsonResponse(exchange, 202)
      },
    })
    const user = setupUser()
    await renderArm3()
    await user.type(within(drawer()).getByRole("textbox", { name: "Type a question" }), "Half a question")

    for (const [key, label] of CARDS) {
      const button = talkButton(label)
      // The row is the last part of its own card.
      expect(button.closest(`#report-section-${key}`)).not.toBeNull()
      await user.click(button)
      expect(sentBodies().at(-1)).toBe(`Let’s talk about my feedback for ${label}`)
      expect(await within(drawer()).findByText(`Reply to: Let’s talk about my feedback for ${label}`)).toBeInTheDocument()
    }
    expect(sentBodies()).toHaveLength(4)
    expect(within(drawer()).getByRole("textbox", { name: "Type a question" })).toHaveValue("Half a question")
  })

  it("turns every talk button off while a send is out and while its reply is pending", async () => {
    let answer: (response: Response) => void = () => {}
    routeFetch({ send: () => new Promise<Response>((resolve) => { answer = resolve }) })
    const user = setupUser()
    await renderArm3()
    const buttons = screen.getAllByRole("button", { name: TALK_NAME })
    expect(buttons).toHaveLength(4)
    expect(buttons.every((button) => !(button as HTMLButtonElement).disabled)).toBe(true)

    await user.click(talkButton("Delegation"))
    expect(buttons.every((button) => (button as HTMLButtonElement).disabled)).toBe(true)

    await act(async () => {
      answer(pendingTurn("Let’s talk about my feedback for Delegation"))
    })
    await nextPoll()
    expect(within(drawer()).getByRole("status")).toHaveTextContent("Thinking…")
    expect(buttons.every((button) => (button as HTMLButtonElement).disabled)).toBe(true)

    finishReply({ text: "Here is the answer." })
    await nextPoll()
    expect(await within(drawer()).findByText("Here is the answer.")).toBeInTheDocument()
    expect(buttons.every((button) => !(button as HTMLButtonElement).disabled)).toBe(true)
  })

  it.each([
    ["the chat is closed", "feedback_chat_closed", "The chat is closed."],
  ])("hides the talk buttons once a send is refused because %s", async (_reason, errorCode, endLine) => {
    routeFetch({ send: () => jsonResponse({ detail: "refused", error_code: errorCode }, 409) })
    const user = setupUser()
    await renderArm3()

    await user.click(talkButton("Diligence"))

    expect(await within(drawer()).findByText(endLine)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: TALK_NAME })).toBeNull()
  })

  it("sends a chip and keeps one running row from the send to the stored pending reply, then shows the polled reply and stops polling", async () => {
    let answer: (response: Response) => void = () => {}
    routeFetch({ send: () => new Promise<Response>((resolve) => { answer = resolve }) })
    const user = setupUser()
    await renderArm3()

    await user.click(within(drawer()).getByRole("button", { name: NEXT_TIME }))
    expect(sentBodies()).toEqual([NEXT_TIME])
    expect(within(drawer()).getAllByText("You")).toHaveLength(1)
    // Pilot feedback item 09: every chip goes after the first message.
    expect(within(drawer()).queryByRole("button", { name: "Help me understand this feedback" })).toBeNull()
    const sending = within(drawer()).getByRole("status")
    expect(sending).toHaveTextContent("Thinking…")
    expect(shownSeconds(sending)).toBe(0)
    expect(within(drawer()).getByRole("button", { name: "Send message" })).toBeDisabled()

    await act(async () => {
      answer(pendingTurn(NEXT_TIME))
    })
    // The poll runs only once the stored pending reply is in the list.
    await nextPoll()
    // The stored rows took the place of the local ones: one question, one running row.
    expect(within(drawer()).getAllByText("You")).toHaveLength(1)
    expect(within(drawer()).getByRole("status")).toHaveTextContent("Thinking…")
    expect(within(drawer()).getByRole("button", { name: "Send message" })).toBeDisabled()

    finishReply({ text: "Before you submit, read the final plan once." })
    await nextPoll()
    expect(await within(drawer()).findByText("Before you submit, read the final plan once.")).toBeInTheDocument()
    expect(within(drawer()).getAllByText("Feedback assistant")).toHaveLength(1)
    expect(within(drawer()).queryByRole("status")).toBeNull()
    expect(within(drawer()).queryByRole("button", { name: NEXT_TIME })).toBeNull()

    // No reply is pending, so the polling stopped.
    const loads = chatLoads()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000)
    })
    expect(chatLoads()).toBe(loads)
  })

  it("keeps the running row and composer when a poll fails, shows no load failure, and the next poll delivers the reply", async () => {
    routeFetch({ send: ({ text }) => pendingTurn(text) })
    const user = setupUser()
    await renderArm3()
    await user.click(within(drawer()).getByRole("button", { name: NEXT_TIME }))
    await nextPoll()

    // The next poll fails, and so does its one retry, so the load ends in error.
    failingLoads = 2
    const loads = chatLoads()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000 + 1500)
    })
    expect(chatLoads()).toBe(loads + 2)
    expect(failingLoads).toBe(0)
    expect(within(drawer()).getByRole("status")).toHaveTextContent("Thinking…")
    expect(within(drawer()).getByText(NEXT_TIME)).toBeInTheDocument()
    expect(within(drawer()).queryByRole("alert")).toBeNull()
    expect(within(drawer()).queryByText("The chat couldn’t load.")).toBeNull()
    expect(within(drawer()).getByRole("textbox", { name: "Type a question" })).toBeEnabled()

    // Polling goes on; the next poll succeeds and delivers the reply.
    finishReply({ text: "Before you submit, read the final plan once." })
    await nextPoll()
    expect(await within(drawer()).findByText("Before you submit, read the final plan once.")).toBeInTheDocument()
    expect(within(drawer()).queryByRole("alert")).toBeNull()
  })

  it("stops polling and drops the running row once a load answers that the chat is closed while a reply is pending", async () => {
    routeFetch({
      history: {
        available: true,
        opened: true,
        messages: [
          message({ id: "q1", role: "candidate", text: NEXT_TIME }),
          message({ id: "a1", role: "assistant", status: "pending", text: "" }),
        ],
        suggestion_chips: [],
        candidate_message_count: 1,
        candidate_message_limit: LIMIT,
      },
    })
    await renderArm3()
    expect(within(drawer()).getByRole("status")).toHaveTextContent("Thinking…")

    closedOnServer = true
    await nextPoll()
    expect(await within(drawer()).findByText("The chat is closed.")).toBeInTheDocument()
    // The closed line is the only status left: no running state and no clock.
    expect(within(drawer()).getByRole("status")).toHaveTextContent("The chat is closed.")
    expect(within(drawer()).queryByText("Thinking…")).toBeNull()
    expect(within(drawer()).queryByText("Still writing. This can take a minute.")).toBeNull()
    expect(within(drawer()).queryByText(/^\d+s$/)).toBeNull()
    expect(within(drawer()).queryByRole("button", { name: "Retry" })).toBeNull()

    const loads = chatLoads()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000)
    })
    expect(chatLoads()).toBe(loads)
  })

  it("says it is still writing once a pending reply passes 60 seconds", async () => {
    routeFetch({ send: ({ text }) => pendingTurn(text) })
    const user = setupUser()
    await renderArm3()
    await user.click(within(drawer()).getByRole("button", { name: NEXT_TIME }))
    await nextPoll()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50_000)
    })
    expect(within(drawer()).getByRole("status")).toHaveTextContent("Thinking…")

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    const running = within(drawer()).getByRole("status")
    expect(running).toHaveTextContent("Still writing. This can take a minute.")
    expect(running).not.toHaveTextContent("Thinking…")
    expect(shownSeconds(running)).toBeGreaterThanOrEqual(60)
  })

  it("shows a pending reply from the first load with its clock from created_at, keeps sending off, and polls until it ends", async () => {
    routeFetch({
      history: {
        available: true,
        opened: true,
        messages: [
          message({ id: "q1", role: "candidate", text: NEXT_TIME }),
          message({ id: "a1", role: "assistant", status: "pending", text: "", created_at: "2026-09-29T09:58:45Z" }),
        ],
        suggestion_chips: [],
        candidate_message_count: 1,
        candidate_message_limit: LIMIT,
      },
    })
    const user = setupUser()
    await renderArm3()

    const running = within(drawer()).getByRole("status")
    expect(running).toHaveTextContent("Still writing. This can take a minute.")
    expect(shownSeconds(running)).toBe(75)

    // The composer still takes typing, but nothing sends while the reply is pending.
    const composer = within(drawer()).getByRole("textbox", { name: "Type a question" })
    await user.type(composer, "A follow-up{Enter}")
    expect(composer).toBeEnabled()
    expect(composer).toHaveValue("A follow-up")
    expect(within(drawer()).getByRole("button", { name: "Send message" })).toBeDisabled()
    expect(within(drawer()).queryByRole("button", { name: "Help me understand this feedback" })).toBeNull()
    expect(sentBodies()).toEqual([])

    await nextPoll()
    finishReply({ text: "Here is the answer." })
    await nextPoll()
    expect(await within(drawer()).findByText("Here is the answer.")).toBeInTheDocument()
    expect(within(drawer()).getByRole("button", { name: "Send message" })).toBeEnabled()
    const loads = chatLoads()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000)
    })
    expect(chatLoads()).toBe(loads)
  })

  it("sends a typed question from the composer on Enter, keeping Shift+Enter as a new line", async () => {
    routeFetch({ send: ({ text }) => pendingTurn(text) })
    const user = setupUser()
    await renderArm3()

    await user.type(within(drawer()).getByRole("textbox", { name: "Type a question" }), "Why a 3?{Shift>}{Enter}{/Shift}Not a 4?{Enter}")

    expect(sentBodies()).toEqual(["Why a 3?\nNot a 4?"])
    expect(within(drawer()).getByRole("textbox", { name: "Type a question" })).toHaveValue("")
  })

  it("does not send on the Enter that confirms an IME composition", async () => {
    routeFetch({ send: ({ text }) => pendingTurn(text) })
    await renderArm3()
    const composer = within(drawer()).getByRole("textbox", { name: "Type a question" })

    fireEvent.change(composer, { target: { value: "なぜ3ですか" } })
    fireEvent.keyDown(composer, { key: "Enter", isComposing: true })
    expect(composer).toHaveValue("なぜ3ですか")

    fireEvent.keyDown(composer, { key: "Enter" })
    await waitFor(() => expect(sentBodies()).toEqual(["なぜ3ですか"]))
  })

  it("refuses a message over 8,000 characters before sending and keeps the draft", async () => {
    routeFetch({ send: ({ text }) => pendingTurn(text) })
    const user = setupUser()
    await renderArm3()
    const composer = within(drawer()).getByRole("textbox", { name: "Type a question" })

    fireEvent.change(composer, { target: { value: "a".repeat(8001) } })
    await user.click(within(drawer()).getByRole("button", { name: "Send message" }))
    expect(within(drawer()).getByRole("alert")).toHaveTextContent(
      "Your message is over 8,000 characters. Shorten it and send again.",
    )
    expect(sentBodies()).toEqual([])
    expect(composer).toHaveValue("a".repeat(8001))

    fireEvent.change(composer, { target: { value: "a".repeat(8000) } })
    await user.click(within(drawer()).getByRole("button", { name: "Send message" }))
    expect(sentBodies()).toEqual(["a".repeat(8000)])
    expect(within(drawer()).queryByRole("alert")).toBeNull()
  })

  it.each([
    ["a failed reply", { status: "failed", text: null }],
    ["a delivered reply with no text", { status: "delivered", text: null }],
  ] as const)("shows the failed-reply state for %s, with a retry that asks the same question again", async (_shape, reply) => {
    routeFetch({ send: ({ text }) => pendingTurn(text) })
    const user = setupUser()
    await renderArm3()

    await user.click(within(drawer()).getByRole("button", { name: NEXT_TIME }))
    finishReply(reply)
    await nextPoll()
    const failure = await within(drawer()).findByRole("alert")
    expect(failure).toHaveTextContent("The reply failed. Try again.")

    await user.click(within(failure).getByRole("button", { name: "Retry" }))
    await waitFor(() => expect(sentBodies()).toEqual([NEXT_TIME, NEXT_TIME]))
  })

  it("names a send that never reached the Feedback assistant and keeps its text: in the composer, or with a retry that later sends leave in place", async () => {
    const held: { fail?: () => void } = {}
    let sends = 0
    routeFetch({
      send: ({ text }) => {
        sends += 1
        if (sends === 1) return jsonResponse({ detail: "unavailable" }, 502)
        if (sends === 2) {
          return new Promise<Response>((resolve) => {
            held.fail = () => resolve(jsonResponse({ detail: "unavailable" }, 502))
          })
        }
        return pendingTurn(text)
      },
    })
    const user = setupUser()
    await renderArm3()
    const composer = within(drawer()).getByRole("textbox", { name: "Type a question" })

    await user.type(composer, "Why a 3?{Enter}")
    expect(await within(drawer()).findByRole("alert")).toHaveTextContent("Your message couldn’t be sent. Try again.")
    expect(composer).toHaveValue("Why a 3?")

    // Send A, type B while it is out, then A fails: A stays with a retry and B stays in the composer.
    await user.clear(composer)
    await user.type(composer, "What is Discernment?{Enter}")
    await user.type(composer, "Draft B")
    await act(async () => held.fail?.())
    expect(await within(drawer()).findByRole("alert")).toHaveTextContent("Your message couldn’t be sent. Try again.")
    expect(within(drawer()).getByText("What is Discernment?")).toBeInTheDocument()
    expect(composer).toHaveValue("Draft B")

    // Sending B instead of retrying A leaves A's failure and Retry in place.
    await user.type(composer, "{Enter}")
    finishReply({ text: "Reply to: Draft B" })
    await nextPoll()
    expect(await within(drawer()).findByText("Reply to: Draft B")).toBeInTheDocument()
    const failure = within(drawer()).getByRole("alert")
    expect(failure).toHaveTextContent("Your message couldn’t be sent. Try again.")
    expect(within(drawer()).getByText("What is Discernment?")).toBeInTheDocument()

    await user.click(within(failure).getByRole("button", { name: "Retry" }))
    finishReply({ text: "Reply to: What is Discernment?" })
    await nextPoll()
    expect(await within(drawer()).findByText("Reply to: What is Discernment?")).toBeInTheDocument()
    expect(sentBodies()).toEqual(["Why a 3?", "What is Discernment?", "Draft B", "What is Discernment?"])
    expect(within(drawer()).queryByRole("alert")).toBeNull()
  })

  it("says the chat is closed when a send is refused with a chat 409, with no retry", async () => {
    routeFetch({ send: () => jsonResponse({ detail: "closed", error_code: "feedback_chat_closed" }, 409) })
    const user = setupUser()
    await renderArm3()

    await user.type(within(drawer()).getByRole("textbox", { name: "Type a question" }), "Why a 3?{Enter}")

    expect(await within(drawer()).findByText("The chat is closed.")).toBeInTheDocument()
    expect(within(drawer()).queryByRole("alert")).toBeNull()
    expect(within(drawer()).getByRole("textbox", { name: "Type a question" })).toBeDisabled()
    expect(within(drawer()).queryByRole("button", { name: NEXT_TIME })).toBeNull()
  })

  it("ends the list with the limit line and disables the composer when the history load reports every message sent", async () => {
    routeFetch({
      history: {
        available: true,
        opened: true,
        messages: [
          message({ id: "q1", role: "candidate", text: NEXT_TIME }),
          message({ id: "a1", role: "assistant", status: "failed" }),
        ],
        suggestion_chips: [],
        candidate_message_count: LIMIT,
        candidate_message_limit: LIMIT,
      },
    })
    await renderArm3()

    const status = within(drawer()).getByRole("status")
    expect(status).toHaveTextContent("You’ve sent all 40 messages.")
    expect(status.parentElement?.lastElementChild).toBe(status)
    expect(within(drawer()).getByRole("textbox", { name: "Type a question" })).toBeDisabled()
    // A Retry of the last reply would only be refused.
    expect(within(drawer()).queryByRole("button", { name: "Retry" })).toBeNull()
    expect(within(drawer()).queryByText("The chat is closed.")).toBeNull()
    expect(screen.queryByRole("button", { name: TALK_NAME })).toBeNull()
  })

  it("moves to the limit line with no retry when a send is refused with the turn-limit 409", async () => {
    routeFetch({ send: () => jsonResponse({ detail: "limit", error_code: "feedback_chat_turn_limit" }, 409) })
    const user = setupUser()
    await renderArm3()

    await user.type(within(drawer()).getByRole("textbox", { name: "Type a question" }), "Why a 3?{Enter}")

    expect(await within(drawer()).findByText("You’ve sent all 40 messages.")).toBeInTheDocument()
    expect(within(drawer()).queryByRole("alert")).toBeNull()
    expect(within(drawer()).queryByRole("button", { name: "Retry" })).toBeNull()
    expect(within(drawer()).getByRole("textbox", { name: "Type a question" })).toBeDisabled()
    expect(within(drawer()).queryByRole("button", { name: NEXT_TIME })).toBeNull()
  })

  it("drops the Retry of an unsent question once a later send reaches the limit", async () => {
    const held: { fail?: () => void } = {}
    let sends = 0
    routeFetch({
      send: () => {
        sends += 1
        if (sends === 1) {
          return new Promise<Response>((resolve) => {
            held.fail = () => resolve(jsonResponse({ detail: "unavailable" }, 502))
          })
        }
        return jsonResponse({ detail: "limit", error_code: "feedback_chat_turn_limit" }, 409)
      },
    })
    const user = setupUser()
    await renderArm3()
    const composer = within(drawer()).getByRole("textbox", { name: "Type a question" })

    // A fails while B sits in the composer, so A stays in the list with its Retry.
    await user.type(composer, "What is Discernment?{Enter}")
    await user.type(composer, "Draft B")
    await act(async () => held.fail?.())
    expect(await within(drawer()).findByRole("button", { name: "Retry" })).toBeInTheDocument()

    await user.type(composer, "{Enter}")

    expect(await within(drawer()).findByText("You’ve sent all 40 messages.")).toBeInTheDocument()
    expect(within(drawer()).getByText("What is Discernment?")).toBeInTheDocument()
    expect(within(drawer()).queryByRole("button", { name: "Retry" })).toBeNull()
  })

  it("drops the Retry of an unsent question once a history load reports the limit", async () => {
    const held: { fail?: () => void } = {}
    let sends = 0
    routeFetch({
      send: ({ text }) => {
        sends += 1
        if (sends > 1) return pendingTurn(text)
        return new Promise<Response>((resolve) => {
          held.fail = () => resolve(jsonResponse({ detail: "unavailable" }, 502))
        })
      },
    })
    const user = setupUser()
    await renderArm3()
    const composer = within(drawer()).getByRole("textbox", { name: "Type a question" })

    // A fails while B sits in the composer, so A stays in the list with its Retry.
    await user.type(composer, "What is Discernment?{Enter}")
    await user.type(composer, "Draft B")
    await act(async () => held.fail?.())
    expect(await within(drawer()).findByRole("button", { name: "Retry" })).toBeInTheDocument()

    // B is sent; the other messages were sent from another tab, so the poll for
    // B's reply reports the limit.
    await user.type(composer, "{Enter}")
    finishReply({ text: "Reply to: Draft B" })
    fetchMock.mockImplementation(async () =>
      jsonResponse({
        available: true,
        opened: true,
        messages: stored,
        suggestion_chips: [],
        candidate_message_count: LIMIT,
        candidate_message_limit: LIMIT,
      } satisfies FeedbackChatState),
    )
    await nextPoll()

    expect(await within(drawer()).findByText("You’ve sent all 40 messages.")).toBeInTheDocument()
    expect(within(drawer()).getByText("What is Discernment?")).toBeInTheDocument()
    expect(within(drawer()).queryByRole("button", { name: "Retry" })).toBeNull()
  })

  it.each(["feedback_chat_not_task_1", "scoring_protocol_retired"])(
    "says the chat is closed when the history load is refused with the 409 %s",
    async (errorCode) => {
      vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ detail: "closed", error_code: errorCode }, 409)))
      renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback_chat")} />)

      expect(await within(drawer()).findByText("The chat is closed.")).toBeInTheDocument()
      expect(within(drawer()).queryByRole("button", { name: "Retry" })).toBeNull()
      expect(screen.queryByRole("button", { name: TALK_NAME })).toBeNull()
    },
  )

  it("shows the stored history and a load failure with its own retry", async () => {
    routeFetch({
      history: {
        available: true,
        opened: true,
        messages: [
          message({ id: "q1", role: "candidate", text: NEXT_TIME }),
          message({ id: "a1", role: "assistant", text: "Read the final version before you submit." }),
        ],
        // The backend's fixed list; the drawer builds its own chips.
        suggestion_chips: [NEXT_TIME, "Why did I lose points on [dimension]?", "Help me understand this feedback"],
        candidate_message_count: 1,
        candidate_message_limit: LIMIT,
      },
    })
    const { unmount } = await renderArm3()
    expect(within(drawer()).getByText("Read the final version before you submit.")).toBeInTheDocument()
    expect(within(drawer()).queryByRole("button", { name: NEXT_TIME })).toBeNull()
    unmount()

    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ detail: "unavailable" }, 502)))
    renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback_chat")} />)
    const failure = await within(drawer()).findByRole("alert", {}, { timeout: 4000 })
    expect(failure).toHaveTextContent("The chat couldn’t load.")
    expect(within(failure).getByRole("button", { name: "Retry" })).toBeInTheDocument()
  })

  it("lets Begin Task 2 run while a reply is pending, then closes the chat", async () => {
    routeFetch({ send: () => new Promise<Response>(() => {}) })
    mockSubmitReflection.mockResolvedValue({
      ok: true,
      status: { recorded: true, reflection: { did_well: "a", improve_next: "b" } },
      error: null,
    })
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/task-2/start",
      resumeUrl: "/session/task-2",
    })
    const user = setupUser()
    await renderArm3()

    await user.click(within(drawer()).getByRole("button", { name: NEXT_TIME }))
    expect(within(drawer()).getByRole("status")).toHaveTextContent("Thinking…")

    fireEvent.change(document.getElementById("reflection-did_well") as HTMLTextAreaElement, {
      target: { value: "I planned the work before asking.".padEnd(100, ".") },
    })
    fireEvent.change(document.getElementById("reflection-improve_next") as HTMLTextAreaElement, {
      target: { value: "I will verify each claim next time.".padEnd(100, ".") },
    })
    await user.click(screen.getByRole("button", { name: "Very" }))
    const begin = screen.getByRole("button", { name: "Begin Task 2" })
    expect(begin).toBeEnabled()
    await user.click(begin)

    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/session/task-2/start"))
    expect(screen.queryByRole("complementary", { name: "Chat about your feedback" })).toBeNull()
    expect(screen.queryByRole("button", { name: TALK_NAME })).toBeNull()
  })

  it("renders no drawer or talk button when the backend says the chat is not available, or for arm 2", () => {
    routeFetch({})
    const { unmount } = renderWithQuery(
      <SessionFeedbackView sessionId="session-1"
        snapshot={stepsTask1Snapshot("ai_feedback_chat", { feedback_chat: { available: false, opened: true } })}
      />,
    )
    expect(screen.queryByRole("complementary", { name: "Chat about your feedback" })).toBeNull()
    expect(screen.queryByRole("button", { name: TALK_NAME })).toBeNull()
    unmount()

    renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback")} />)
    expect(screen.queryByRole("complementary", { name: "Chat about your feedback" })).toBeNull()
    expect(screen.queryByRole("button", { name: TALK_NAME })).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
