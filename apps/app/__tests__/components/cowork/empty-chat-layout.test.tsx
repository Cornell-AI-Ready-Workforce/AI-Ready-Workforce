/**
 * L764: the composer sits at the bottom of the chat card from the first paint,
 * with the placeholder "Ask AI Assistant" before and after the first message.
 * The empty chat has no assistant row, and the first send moves nothing. The
 * two-minute starting hint opens above the composer, inside the tour's
 * composer target.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"
import { onlineManager } from "@tanstack/react-query"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import type { CandidateWorkspaceConversationResponse } from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

// jsdom has no Web Animations; a test that checks that nothing animates adds a
// recording stub. The worker runs other files after this one (isolate: false),
// so each test puts the prototype back exactly as it was.
const jsdomAnimate = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "animate")

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  if (jsdomAnimate) Object.defineProperty(HTMLElement.prototype, "animate", jsdomAnimate)
  else delete (HTMLElement.prototype as { animate?: unknown }).animate
})

function renderWorkspace(overrides: Partial<CoworkWorkspaceApi> = {}) {
  const api = buildCoworkApi(overrides)
  const snapshot = buildCoworkSnapshot("empty")
  // A live session's seed snapshot carries no messages (cowork-session.ts).
  render(
    <CoworkWorkspace
      feedbackCondition="ai_feedback"
      snapshot={{ ...snapshot, messages: [], task: { ...snapshot.task, status: "in_progress" } }}
      sessionId="session-1"
      api={api}
    />,
  )
}

// vitest.setup.ts reports reduced motion for every query; a test that checks
// that nothing animates says the candidate has no preference.
function allowMotion() {
  const matchMedia = window.matchMedia
  vi.spyOn(window, "matchMedia").mockImplementation((query: string) => ({ ...matchMedia(query), matches: false }))
}

function recordAnimations() {
  const calls: HTMLElement[] = []
  Object.defineProperty(HTMLElement.prototype, "animate", {
    configurable: true,
    writable: true,
    value(this: HTMLElement) {
      calls.push(this)
      return { finished: new Promise(() => {}), cancel: () => {} } as unknown as Animation
    },
  })
  return calls
}

const chat = () => screen.getByRole("main")
const composer = () => screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
const tourAnchor = () => document.getElementById("cowork-tour-composer")!
// The chat's block around the composer: the last part of the chat card.
const composerBlock = () => tourAnchor().parentElement!
const thread = () => document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
const hintStrip = () => screen.queryByText("Need something to start with?")?.closest("[aria-live]") ?? null

function send(body: string) {
  fireEvent.change(composer(), { target: { value: body } })
  fireEvent.submit(composer().form!)
}

// The empty thread fills the card above the composer, which ends the card.
function expectComposerAtBottom() {
  expect(thread()).not.toHaveAttribute("hidden")
  expect(thread()).toHaveClass("flex-1")
  expect(chat().lastElementChild).toBe(composerBlock())
}

describe("chat composer layout (L764)", () => {
  it("puts the composer at the bottom of an empty chat, with no assistant row", async () => {
    renderWorkspace()

    await waitFor(() => expect(screen.queryByText("Loading your workspace…")).toBeNull())
    expectComposerAtBottom()
    expect(composer()).toHaveAttribute("placeholder", "Ask AI Assistant")
    expect(within(chat()).queryByText("AI Assistant")).toBeNull()
    expect(chat()).not.toHaveAttribute("data-chat-layout")
  })

  it("keeps the composer and its placeholder on the first send, with no motion", async () => {
    allowMotion()
    const animations = recordAnimations()
    renderWorkspace()
    await waitFor(() => expect(screen.queryByText("Loading your workspace…")).toBeNull())
    const block = composerBlock()

    send("Summarize the sources")

    expect(within(thread()).getByText("Summarize the sources")).toBeInTheDocument()
    expect(composerBlock()).toBe(block)
    expectComposerAtBottom()
    expect(composer()).toHaveAttribute("placeholder", "Ask AI Assistant")
    expect(animations).toEqual([])
  })

  it("opens the hint above the composer, inside the tour's composer target", async () => {
    vi.useFakeTimers()
    try {
      renderWorkspace()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1)
      })
      expect(hintStrip()).toBeNull()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(120_000)
      })
      const strip = hintStrip()!
      expect(strip.compareDocumentPosition(composer().form!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(tourAnchor().contains(strip)).toBe(true)
      expectComposerAtBottom()
    } finally {
      vi.useRealTimers()
    }
  })

  it("puts the loading strip above the thread while the workspace loads, and counts the hint from the load", async () => {
    vi.useFakeTimers()
    try {
      let resolveConversation!: (response: CandidateWorkspaceConversationResponse) => void
      renderWorkspace({
        getWorkspaceConversation: vi.fn(
          () => new Promise<CandidateWorkspaceConversationResponse>((resolve) => (resolveConversation = resolve)),
        ),
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000)
      })

      // The strip sits at the top of the card, in the layout, before the thread.
      const loading = screen.getByText("Loading your workspace…")
      expect(loading.parentElement).not.toHaveClass("absolute")
      expect(loading.compareDocumentPosition(thread()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expectComposerAtBottom()
      expect(hintStrip()).toBeNull()

      await act(async () => {
        resolveConversation({ active_turn: null, items: [] })
        await vi.advanceTimersByTimeAsync(1)
      })
      expect(screen.queryByText("Loading your workspace…")).toBeNull()

      // The hint's two minutes count from the end of the load.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(119_000)
      })
      expect(hintStrip()).toBeNull()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_000)
      })
      expect(hintStrip()).not.toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it("never opens the hint while the first load waits offline", async () => {
    vi.useFakeTimers()
    // The first read pauses: no state, and no fetch running.
    onlineManager.setOnline(false)
    try {
      const getWorkspaceConversation = vi.fn()
      renderWorkspace({ getWorkspaceConversation })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(180_000)
      })

      expect(getWorkspaceConversation).not.toHaveBeenCalled()
      expect(hintStrip()).toBeNull()
      expectComposerAtBottom()
    } finally {
      onlineManager.setOnline(true)
      vi.useRealTimers()
    }
  })

  it("shows no composer and no assistant row in a terminal workspace", () => {
    const snapshot = buildCoworkSnapshot("empty")
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={{ ...snapshot, task: { ...snapshot.task, status: "complete" } }}
      />,
    )

    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
    expect(within(chat()).queryByText("AI Assistant")).toBeNull()
  })
})
