/**
 * L787: the person can minimize the corner chat to a button and open it again.
 * The draft and the messages stay, a reply that ends while the chat is
 * minimized marks the button, and focus moves to the control that replaces the
 * pressed one.
 */

import { act } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { renderWithQuery } from "../../render-with-query"
import { stepsTask1Snapshot } from "../../fixtures/steps-debriefs"
import type { FeedbackChatMessage } from "@/lib/aiw/types"

const { mockLaunchNextAttempt } = vi.hoisted(() => ({ mockLaunchNextAttempt: vi.fn() }))

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: vi.fn() }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: mockLaunchNextAttempt,
  submitFeedbackReactionAction: vi.fn(async () => ({ ok: true, error: null })),
  submitSelfReflectionAction: vi.fn(async () => ({
    ok: true, status: { recorded: true, reflection: { did_well: "a", improve_next: "b" } }, error: null,
  })),
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"

const CHAT = "Chat about your feedback"
const NEXT_TIME = "What can I try to score better next time?"
const REPLY_FAILED = "The reply failed. Try again."
const SEND_FAILED = "Your message couldn’t be sent. Try again."

let stored: FeedbackChatMessage[] = []
let closed = false
let historyStatus = 200
/** Holds the first history load, or a send, until the test answers it. */
let historyGate: Promise<void> | null = null
let sendGate: Promise<void> | null = null
let sendStatus = 202

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
}

function row(id: string, role: FeedbackChatMessage["role"], text: string, status: FeedbackChatMessage["status"] = "delivered"): FeedbackChatMessage {
  return { id, role, text, status, created_at: new Date().toISOString() }
}

function finishReply(reply: Partial<FeedbackChatMessage>): void {
  stored = stored.map((message) => (message.status === "pending" ? { ...message, status: "delivered", ...reply } : message))
}

async function answer(url: string, init?: RequestInit): Promise<Response> {
  if (init?.method === "POST") {
    const { text } = JSON.parse(String(init.body)) as { text: string }
    await sendGate
    if (sendStatus !== 202) return json({ detail: "refused", error_code: sendStatus === 409 ? "feedback_chat_closed" : "unavailable" }, sendStatus)
    const message = row(`q-${stored.length}`, "candidate", text)
    const reply = row(`a-${stored.length}`, "assistant", "", "pending")
    stored = [...stored, message, reply]
    return json({ message, reply }, 202)
  }
  if (url !== "/api/candidate/session-1/feedback-chat") throw new Error(`unexpected fetch ${url}`)
  await historyGate
  if (historyStatus !== 200) return json({ detail: "unavailable" }, historyStatus)
  return json({
    available: !closed, opened: true, messages: stored, suggestion_chips: [], candidate_message_count: 0, candidate_message_limit: 40,
  })
}

const chatWindow = () => screen.queryByRole("complementary", { name: CHAT })
const minimizeButton = () => screen.getByRole("button", { name: "Minimize chat" })
const openButton = (name: string | RegExp = CHAT) => screen.getByRole("button", { name })
const composer = () => screen.getByRole("textbox", { name: "Type a question" })

function renderReport() {
  renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback_chat")} />)
}

async function openReport() {
  renderReport()
  await waitFor(() => expect(screen.queryByText("Loading the chat")).toBeNull())
}

async function nextPoll(): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1100)
  })
}

describe("minimizing the feedback chat", () => {
  const setupUser = () => userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) })

  beforeEach(() => {
    stored = []
    closed = false
    historyStatus = 200
    historyGate = null
    sendGate = null
    sendStatus = 202
    mockLaunchNextAttempt.mockReset()
    window.sessionStorage.clear()
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.stubGlobal("fetch", vi.fn(answer))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it("swaps the window for a button and back by keyboard, moves focus each time and keeps the draft", async () => {
    const user = setupUser()
    await openReport()
    await user.type(composer(), "Half a question")

    minimizeButton().focus()
    await user.keyboard("{Enter}")
    expect(chatWindow()).toBeNull()
    expect(openButton()).toHaveFocus()
    expect(openButton()).toHaveAttribute("aria-expanded", "false")

    await user.keyboard("{Enter}")
    expect(chatWindow()).not.toBeNull()
    expect(screen.queryByRole("button", { name: CHAT })).toBeNull()
    expect(composer()).toHaveFocus()
    expect(composer()).toHaveValue("Half a question")
  })

  it.each([
    ["a reply", { text: "Here is the answer." }, "Here is the answer."],
    ["a failed reply", { status: "failed", text: null }, "The reply failed. Try again."],
  ] as const)("marks the button once %s ends, not while it is pending, and clears the mark when the chat opens", async (_kind, result, shown) => {
    const user = setupUser()
    await openReport()
    await user.click(screen.getByRole("button", { name: NEXT_TIME }))
    await user.click(minimizeButton())
    await nextPoll()
    expect(openButton()).toBeInTheDocument()

    finishReply(result)
    await nextPoll()
    const marked = await screen.findByRole("button", { name: /^New reply\s*Chat about your feedback$/ })
    // The text appears inside a live region, so a screen reader hears it.
    expect(marked.closest("[aria-live='polite']")).not.toBeNull()

    await user.click(marked)
    expect(within(chatWindow()!).getByText(shown)).toBeInTheDocument()
    await user.click(minimizeButton())
    expect(openButton()).toBeInTheDocument()
  })

  it("does not mark replies that were in the history before the chat was minimized", async () => {
    stored = [row("q", "candidate", "Why a 3?"), row("a", "assistant", "An earlier answer.")]
    let answerHistory = () => {}
    historyGate = new Promise((resolve) => {
      answerHistory = resolve
    })
    const user = setupUser()
    renderReport()
    await user.click(minimizeButton())
    await act(async () => answerHistory())

    await user.click(openButton())
    expect(await within(chatWindow()!).findByText("An earlier answer.")).toBeInTheDocument()
  })

  it("opens again when a card's talk button sends a message", async () => {
    const user = setupUser()
    await openReport()
    await user.click(minimizeButton())
    await user.click(screen.getByRole("button", { name: "Let’s talk about this: Diligence" }))
    expect(within(chatWindow()!).getByText("Let’s talk about my feedback for Diligence")).toBeInTheDocument()
    expect(composer()).toHaveFocus()
  })

  it("opens again to show a send that fails, and leaves focus in the reflection", async () => {
    let answerSend = () => {}
    sendGate = new Promise((resolve) => {
      answerSend = resolve
    })
    sendStatus = 502
    const user = setupUser()
    await openReport()
    await user.click(screen.getByRole("button", { name: NEXT_TIME }))
    await user.click(minimizeButton())
    const reflection = document.getElementById("reflection-did_well") as HTMLTextAreaElement
    await user.click(reflection)

    await act(async () => answerSend())
    expect(await within(await screen.findByRole("complementary", { name: CHAT })).findByRole("alert")).toHaveTextContent(
      "Your message couldn’t be sent. Try again.",
    )
    expect(reflection).toHaveFocus()
  })

  const alerts = () => within(chatWindow()!).queryAllByRole("alert")

  it("shows failed replies from the history without an alert, on load and each time the chat opens again", async () => {
    stored = [
      row("q1", "candidate", "Why a 3?"), row("a1", "assistant", "", "failed"),
      row("q2", "candidate", "Why a 4?"), row("a2", "assistant", "", "failed"),
    ]
    const user = setupUser()
    await openReport()
    expect(within(chatWindow()!).getAllByText(REPLY_FAILED)).toHaveLength(2)
    expect(alerts()).toHaveLength(0)

    await user.click(minimizeButton())
    await user.click(openButton())
    expect(within(chatWindow()!).getAllByText(REPLY_FAILED)).toHaveLength(2)
    expect(within(chatWindow()!).getByRole("button", { name: "Retry" })).toBeInTheDocument()
    expect(alerts()).toHaveLength(0)
  })

  it("alerts when a reply fails in the open chat, next to an old failure, and not again after minimizing", async () => {
    stored = [row("q1", "candidate", "Why a 3?"), row("a1", "assistant", "", "failed")]
    const user = setupUser()
    await openReport()
    await user.type(composer(), "Why a 4?{Enter}")
    finishReply({ status: "failed", text: null })
    await nextPoll()
    await waitFor(() => expect(within(chatWindow()!).getAllByText(REPLY_FAILED)).toHaveLength(2))
    expect(alerts()).toHaveLength(1)

    await user.click(minimizeButton())
    await user.click(openButton())
    expect(within(chatWindow()!).getAllByText(REPLY_FAILED)).toHaveLength(2)
    expect(alerts()).toHaveLength(0)
  })

  it.each([
    ["with an empty composer", ""],
    ["with a draft in the composer", "Half a question"],
  ])("alerts once for each send that fails while the chat is minimized, %s", async (_kind, draft) => {
    sendStatus = 502
    const user = setupUser()
    await openReport()
    for (let failure = 1; failure <= 2; failure += 1) {
      let answerSend = () => {}
      sendGate = new Promise((resolve) => {
        answerSend = resolve
      })
      await user.clear(composer())
      if (draft) await user.type(composer(), draft)
      await user.click(screen.getByRole("button", { name: "Let’s talk about this: Diligence" }))
      await user.click(minimizeButton())
      await act(async () => answerSend())
      await waitFor(() => expect(chatWindow()).not.toBeNull())
      expect(alerts()).toHaveLength(1)
      expect(alerts()[0]).toHaveTextContent(SEND_FAILED)

      await user.click(minimizeButton())
      await user.click(openButton())
      expect(within(chatWindow()!).getAllByText(SEND_FAILED)).toHaveLength(draft ? failure : 1)
      expect(alerts()).toHaveLength(0)
    }
  })

  it("alerts when the history load fails, and not again after minimizing", async () => {
    historyStatus = 502
    const user = setupUser()
    renderReport()
    expect(await within(chatWindow()!).findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent("The chat couldn’t load.")
    await user.click(minimizeButton())
    await user.click(openButton())
    expect(within(chatWindow()!).getByText("The chat couldn’t load.")).toBeInTheDocument()
    expect(alerts()).toHaveLength(0)

    await user.click(within(chatWindow()!).getByRole("button", { name: "Retry" }))
    await waitFor(() => expect(alerts()).toHaveLength(1), { timeout: 4000 })
  })

  it("alerts on the first reopen, and not on later ones, when a reply fails while the chat is minimized", async () => {
    stored = [row("q1", "candidate", "Why a 3?"), row("a1", "assistant", "", "failed")]
    const user = setupUser()
    await openReport()
    await user.type(composer(), "Why a 4?{Enter}")
    await user.click(minimizeButton())
    finishReply({ status: "failed", text: null })
    await nextPoll()

    await user.click(await screen.findByRole("button", { name: /^New reply/ }))
    expect(within(chatWindow()!).getAllByText(REPLY_FAILED)).toHaveLength(2)
    expect(alerts()).toHaveLength(1)
    expect(alerts()[0]).toHaveTextContent(REPLY_FAILED)

    await user.click(minimizeButton())
    await user.click(openButton())
    expect(within(chatWindow()!).getAllByText(REPLY_FAILED)).toHaveLength(2)
    expect(alerts()).toHaveLength(0)
  })

  it("alerts on the first reopen, and not on later ones, when the history load fails while the chat is minimized", async () => {
    historyStatus = 502
    const user = setupUser()
    renderReport()
    expect(within(chatWindow()!).getByText("Loading the chat")).toBeInTheDocument()
    await user.click(minimizeButton())
    // The load is tried twice, one second apart.
    await nextPoll()
    await nextPoll()

    await user.click(openButton())
    expect(alerts()).toHaveLength(1)
    expect(alerts()[0]).toHaveTextContent("The chat couldn’t load.")

    await user.click(minimizeButton())
    await user.click(openButton())
    expect(within(chatWindow()!).getByText("The chat couldn’t load.")).toBeInTheDocument()
    expect(alerts()).toHaveLength(0)
  })

  it("alerts only for the reply that failed after the history loaded into a minimized chat", async () => {
    stored = [
      row("q1", "candidate", "Why a 3?"), row("a1", "assistant", "", "failed"),
      row("q2", "candidate", "Why a 4?"), row("a2", "assistant", "", "pending"),
    ]
    let answerHistory = () => {}
    historyGate = new Promise((resolve) => {
      answerHistory = resolve
    })
    const user = setupUser()
    renderReport()
    await user.click(minimizeButton())
    await act(async () => answerHistory())
    finishReply({ status: "failed", text: null })
    await nextPoll()

    await user.click(openButton(/Chat about your feedback$/))
    expect(within(chatWindow()!).getAllByText(REPLY_FAILED)).toHaveLength(2)
    expect(alerts()).toHaveLength(1)
  })

  it("does not alert again when the page narrows and the open chat moves into the report", async () => {
    let narrow = false
    const listeners = new Set<() => void>()
    vi.stubGlobal("matchMedia", (query: string) => ({
      get matches() {
        return narrow && query === "(width < 1161px)"
      },
      media: query,
      addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
    }))
    const user = setupUser()
    await openReport()
    await user.type(composer(), "Why a 4?{Enter}")
    finishReply({ status: "failed", text: null })
    await nextPoll()
    await waitFor(() => expect(alerts()).toHaveLength(1))

    narrow = true
    act(() => listeners.forEach((listener) => listener()))
    expect(screen.queryByRole("button", { name: "Minimize chat" })).toBeNull()
    expect(within(chatWindow()!).getByText(REPLY_FAILED)).toBeInTheDocument()
    expect(alerts()).toHaveLength(0)
  })

  it("gives focus to the window when a send from the minimized chat finds the chat closed", async () => {
    let answerSend = () => {}
    sendGate = new Promise((resolve) => {
      answerSend = resolve
    })
    sendStatus = 409
    const user = setupUser()
    await openReport()
    await user.click(screen.getByRole("button", { name: NEXT_TIME }))
    await user.click(minimizeButton())
    await act(async () => answerSend())
    await waitFor(() => expect(chatWindow()).toHaveFocus())
    expect(composer()).toBeDisabled()
  })

  it("gives focus to the window when the chat takes no more messages", async () => {
    closed = true
    const user = setupUser()
    await openReport()
    await user.click(minimizeButton())
    await user.click(openButton())
    expect(composer()).toBeDisabled()
    expect(chatWindow()).toHaveFocus()
  })

  // The scrolled box around the messages; jsdom does no layout, so the tests set its size.
  const messageList = (text: string) => {
    let box = within(chatWindow()!).getByText(text).parentElement
    while (box && !box.classList.contains("overflow-y-auto")) box = box.parentElement
    return box!
  }

  it("opens again at the message the person had scrolled to, and at the end when a reply came in", async () => {
    vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(900)
    stored = [row("q", "candidate", "Why a 3?"), row("a", "assistant", "An earlier answer.")]
    const user = setupUser()
    await openReport()
    expect(messageList("Why a 3?").scrollTop).toBe(900)

    messageList("Why a 3?").scrollTop = 120
    await user.click(minimizeButton())
    await user.click(openButton())
    expect(messageList("Why a 3?").scrollTop).toBe(120)

    await user.type(composer(), "Why a 4?{Enter}")
    messageList("Why a 3?").scrollTop = 120
    await user.click(minimizeButton())
    finishReply({ text: "Here is the answer." })
    await nextPoll()
    await user.click(await screen.findByRole("button", { name: /^New reply/ }))
    expect(messageList("Why a 3?").scrollTop).toBe(900)
  })

  it("keeps the loaded history out of the live region and puts a later reply in it", async () => {
    stored = [row("q1", "candidate", "Why a 3?"), row("a1", "assistant", "", "failed")]
    const user = setupUser()
    await openReport()
    const region = (text: string) => within(chatWindow()!).getByText(text).closest("[aria-live]")
    expect(region("Why a 3?")).toBeNull()
    expect(region(REPLY_FAILED)).toBeNull()

    await user.type(composer(), "Why a 4?{Enter}")
    finishReply({ text: "Here is the answer." })
    await nextPoll()
    await waitFor(() => expect(region("Here is the answer.")).toHaveAttribute("aria-live", "polite"))
  })

  it("keeps counting the seconds of a slow send while the chat is minimized", async () => {
    let answerSend = () => {}
    sendGate = new Promise((resolve) => {
      answerSend = resolve
    })
    const user = setupUser()
    await openReport()
    await user.type(composer(), "Why a 4?{Enter}")
    await user.click(minimizeButton())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })
    await user.click(openButton())
    expect(within(chatWindow()!).getByRole("status")).toHaveTextContent(/Thinking…\s*[56]s/)
    await act(async () => answerSend())
  })

  it("removes the button when Task 2 begins", async () => {
    mockLaunchNextAttempt.mockResolvedValue({ ok: true, error: null, sessionStartUrl: "/session/task-2/start", resumeUrl: "/session/task-2" })
    const user = setupUser()
    await openReport()
    await user.click(minimizeButton())
    for (const name of ["did_well", "improve_next"]) {
      fireEvent.change(document.getElementById(`reflection-${name}`) as HTMLTextAreaElement, { target: { value: "x".repeat(100) } })
    }
    await user.click(screen.getByRole("button", { name: "Very" }))
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))
    await waitFor(() => expect(screen.queryByRole("button", { name: CHAT })).toBeNull())
    expect(chatWindow()).toBeNull()
  })

  it("has no minimize control at 1160 px and below, where the chat sits in the report", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query === "(width < 1161px)", media: query, addEventListener: () => {}, removeEventListener: () => {},
    }))
    await openReport()
    expect(chatWindow()).not.toBeNull()
    expect(screen.queryByRole("button", { name: "Minimize chat" })).toBeNull()
  })
})
