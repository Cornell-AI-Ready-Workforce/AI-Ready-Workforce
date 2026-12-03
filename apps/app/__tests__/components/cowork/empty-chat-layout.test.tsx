/**
 * L734: an empty chat shows the assistant row over the composer in the middle
 * of the chat card, with the placeholder "How can I help?". The first send puts
 * the chat in its bottom layout at once; Web Animations then fade the row out,
 * move the composer down (FLIP) and fade the thread in. A conversation that
 * loads with items, and reduced motion, go to the bottom layout with no
 * animation. A failed first send returns the centred state.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"
import { onlineManager } from "@tanstack/react-query"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import type { CandidateWorkspaceConversationResponse } from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

// jsdom has no Web Animations; stubAnimate adds the method for one test. The
// worker runs other files after this one (isolate: false), so each test puts
// the prototype back exactly as it was.
const jsdomAnimate = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "animate")

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  if (jsdomAnimate) Object.defineProperty(HTMLElement.prototype, "animate", jsdomAnimate)
  else delete (HTMLElement.prototype as { animate?: unknown }).animate
})

const savedMessage = {
  message_id: "msg-1",
  tenant_id: "tenant-a",
  session_id: "session-1",
  role: "candidate",
  body: "Summarize the sources",
  metadata: { interaction_type: "ask" },
  seq: 1,
  created_by_actor: "candidate",
  created_at: "2026-07-05T10:00:00Z",
}

function renderWorkspace(overrides: Partial<CoworkWorkspaceApi> = {}) {
  const api = buildCoworkApi(overrides)
  const snapshot = buildCoworkSnapshot("empty")
  // A live session's seed snapshot carries no messages (cowork-session.ts).
  const workspace = (status: typeof snapshot.task.status) => (
    <CoworkWorkspace
      feedbackCondition="ai_feedback"
      snapshot={{ ...snapshot, messages: [], task: { ...snapshot.task, status } }}
      sessionId="session-1"
      api={api}
    />
  )
  const { rerender } = render(workspace("in_progress"))
  // The attempt ends (time up): the workspace is no longer mutable.
  return { endAttempt: () => rerender(workspace("complete")) }
}

// vitest.setup.ts reports reduced motion for every query; a test of the motion
// path says the candidate has no preference.
function allowMotion() {
  const matchMedia = window.matchMedia
  vi.spyOn(window, "matchMedia").mockImplementation((query: string) => ({ ...matchMedia(query), matches: false }))
}

type AnimateCall = {
  element: HTMLElement
  keyframes: Keyframe[]
  options: KeyframeAnimationOptions
  finish: () => void
  cancel: ReturnType<typeof vi.fn>
}

// Records each animation. None finishes until the test calls its finish.
function stubAnimate() {
  const calls: AnimateCall[] = []
  Object.defineProperty(HTMLElement.prototype, "animate", {
    configurable: true,
    writable: true,
    value(this: HTMLElement, keyframes: Keyframe[], options: KeyframeAnimationOptions) {
      let finish!: () => void
      const finished = new Promise<Animation>((resolve) => (finish = () => resolve(animation)))
      const cancel = vi.fn()
      const animation = { finished, cancel } as unknown as Animation
      calls.push({ element: this, keyframes, options, finish, cancel })
      return animation
    },
  })
  return calls
}

const pane = () => document.querySelector<HTMLElement>("[data-chat-layout]")!
const composer = () => screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
const tourAnchor = () => document.getElementById("cowork-tour-composer")!
// The pane's block around the composer, the element that moves (FLIP).
const composerBlock = () => tourAnchor().parentElement!.parentElement!
const thread = () => document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
const assistantRow = () => within(pane()).queryByText("AI Assistant")?.parentElement?.parentElement ?? null
const hintStrip = () => screen.getByText("Need something to start with?").closest("[aria-live]")!

function send(body: string) {
  fireEvent.change(composer(), { target: { value: body } })
  fireEvent.submit(composer().form!)
}

describe("empty chat layout (L734)", () => {
  it("centres the assistant row and the composer while the chat is empty", async () => {
    renderWorkspace()

    await waitFor(() => expect(pane()).toHaveAttribute("data-chat-layout", "centred"))
    expect(composer()).toHaveAttribute("placeholder", "How can I help?")
    expect(assistantRow()).not.toBeNull()
    expect(thread()).toHaveAttribute("hidden")
  })

  it("keeps the hint's space under the centred composer before and after it opens", async () => {
    vi.useFakeTimers()
    try {
      renderWorkspace()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1)
      })
      expect(pane()).toHaveAttribute("data-chat-layout", "centred")
      const strip = hintStrip()
      expect(strip).toHaveAttribute("inert")
      expect(strip).toHaveClass("invisible")
      expect(composer().form!.compareDocumentPosition(strip) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      // The tour lights the draft box only, not the kept space.
      expect(tourAnchor().contains(strip)).toBe(false)

      await act(async () => {
        await vi.advanceTimersByTimeAsync(120_000)
      })
      // The same element shows: opening it adds no height.
      expect(hintStrip()).toBe(strip)
      expect(strip).not.toHaveAttribute("inert")
      expect(strip).not.toHaveClass("invisible")
    } finally {
      vi.useRealTimers()
    }
  })

  it("moves to the bottom at once under reduced motion", async () => {
    const animations = stubAnimate()
    renderWorkspace()
    await waitFor(() => expect(pane()).toHaveAttribute("data-chat-layout", "centred"))

    send("Summarize the sources")

    expect(pane()).toHaveAttribute("data-chat-layout", "bottom")
    expect(composer()).toHaveAttribute("placeholder", "Ask AI Assistant")
    expect(assistantRow()).toBeNull()
    expect(within(thread()).getByText("Summarize the sources")).toBeInTheDocument()
    expect(thread()).not.toHaveAttribute("hidden")
    expect(animations).toEqual([])
  })

  it("shows the thread and the bottom composer at once, then animates over them", async () => {
    allowMotion()
    const animations = stubAnimate()
    renderWorkspace()
    await waitFor(() => expect(pane()).toHaveAttribute("data-chat-layout", "centred"))
    // The form's bottom edge is 340 px higher in the middle than at the bottom.
    const bottoms = [520, 860]
    vi.spyOn(composer().form!, "getBoundingClientRect").mockImplementation(
      () => ({ bottom: bottoms.shift() ?? 860 }) as DOMRect,
    )
    // A hidden thread has no scroll height; a shown one is taller than its view.
    Object.defineProperty(thread(), "scrollHeight", {
      configurable: true,
      get: () => (thread().hidden ? 0 : 900),
    })

    send("Summarize the sources")

    // No animation has finished, and the chat is already readable.
    expect(pane()).toHaveAttribute("data-chat-layout", "bottom")
    expect(thread()).not.toHaveAttribute("hidden")
    expect(within(thread()).getByText("Summarize the sources")).toBeInTheDocument()
    expect(composerBlock()).toHaveClass("mb-[22px]")
    expect(composer()).toHaveAttribute("placeholder", "Ask AI Assistant")
    await waitFor(() => expect(thread().scrollTop).toBe(900))
    // The row leaves the layout and fades at its old place.
    expect(assistantRow()).toHaveAttribute("data-leaving")
    expect(assistantRow()).toHaveAttribute("aria-hidden", "true")
    expect(assistantRow()).toHaveClass("absolute")

    // One moving element per step: row, then composer, then thread.
    expect(animations.map(({ element, keyframes, options }) => ({ element, keyframes, options }))).toEqual([
      {
        element: assistantRow(),
        keyframes: [{ opacity: 1 }, { opacity: 0 }],
        options: { duration: 180, easing: "cubic-bezier(0.4, 0, 1, 1)", fill: "forwards" },
      },
      {
        element: composerBlock(),
        keyframes: [{ transform: "translateY(-340px)" }, { transform: "none" }],
        options: { duration: 240, delay: 180, easing: "cubic-bezier(0.4, 0, 0.2, 1)", fill: "backwards" },
      },
      {
        element: thread(),
        keyframes: [{ opacity: 0 }, { opacity: 1 }],
        options: { duration: 180, delay: 420, easing: "cubic-bezier(0, 0, 0.2, 1)", fill: "backwards" },
      },
    ])

    // The row's fade ends and the row goes.
    await act(async () => animations[0].finish())
    expect(assistantRow()).toBeNull()
  })

  it("drops the leaving row when the time-up ends the attempt", async () => {
    allowMotion()
    stubAnimate()
    const { endAttempt } = renderWorkspace()
    await waitFor(() => expect(pane()).toHaveAttribute("data-chat-layout", "centred"))
    send("Summarize the sources")
    expect(assistantRow()).not.toBeNull()

    endAttempt()

    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
    expect(assistantRow()).toBeNull()
    expect(thread()).not.toHaveAttribute("hidden")
  })

  it("returns the centred state when the first send fails before it is saved", async () => {
    allowMotion()
    const animations = stubAnimate()
    let conversationReads = 0
    renderWorkspace({
      postWorkspaceMessage: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
      // The recovery refetch after the failure hangs, as it can offline.
      getWorkspaceConversation: vi.fn(() =>
        conversationReads++ === 0
          ? Promise.resolve({ active_turn: null, items: [] })
          : new Promise<CandidateWorkspaceConversationResponse>(() => {}),
      ),
    })
    await waitFor(() => expect(pane()).toHaveAttribute("data-chat-layout", "centred"))

    send("Summarize the sources")
    expect(pane()).toHaveAttribute("data-chat-layout", "bottom")

    await waitFor(() => expect(composer().value).toBe("Summarize the sources"))
    expect(pane()).toHaveAttribute("data-chat-layout", "centred")
    expect(composer()).toHaveAttribute("placeholder", "How can I help?")
    expect(within(thread()).queryByText("Summarize the sources")).toBeNull()
    expect(conversationReads).toBeGreaterThan(1)
    // The centred composer does not keep the move's offset.
    expect(animations).toHaveLength(3)
    for (const { cancel } of animations) expect(cancel).toHaveBeenCalled()
    expect(assistantRow()).not.toHaveAttribute("data-leaving")
  })

  it("keeps the centred layout steady while the workspace loads", async () => {
    vi.useFakeTimers()
    try {
      let resolveConversation!: (response: CandidateWorkspaceConversationResponse) => void
      renderWorkspace({
        getWorkspaceConversation: vi.fn(
          () => new Promise<CandidateWorkspaceConversationResponse>((resolve) => (resolveConversation = resolve)),
        ),
        listWorkspaceContext: vi.fn().mockRejectedValue(new Error("Context read failed")),
        addWorkspaceContext: vi.fn(),
        removeWorkspaceContext: vi.fn(),
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000)
      })

      // The strips take no space and stack in one group, so the context alert
      // is under the loading strip, not behind it. The hint's space is there.
      expect(pane()).toHaveAttribute("data-chat-layout", "centred")
      const loading = screen.getByText("Loading your workspace…")
      const contextAlert = screen.getByText("Chat context is unavailable. Reload the workspace and try again.")
      expect(loading.parentElement).toHaveClass("absolute")
      expect(contextAlert.parentElement).toBe(loading.parentElement)
      expect(loading.compareDocumentPosition(contextAlert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(hintStrip()).toHaveClass("invisible")

      await act(async () => {
        resolveConversation({ active_turn: null, items: [] })
        await vi.advanceTimersByTimeAsync(1)
      })
      expect(screen.queryByText("Loading your workspace…")).toBeNull()

      // The hint's two minutes count from the end of the load.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(119_000)
      })
      expect(hintStrip()).toHaveClass("invisible")
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_000)
      })
      expect(hintStrip()).not.toHaveClass("invisible")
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
      expect(screen.queryByText("Loading your workspace…")).toBeNull()
      expect(pane()).toHaveAttribute("data-chat-layout", "centred")
      expect(hintStrip()).toHaveAttribute("inert")
      expect(hintStrip()).toHaveClass("invisible")
    } finally {
      onlineManager.setOnline(true)
      vi.useRealTimers()
    }
  })

  it("drops a loaded conversation with items to the bottom layout with no motion", async () => {
    allowMotion()
    const animations = stubAnimate()
    let resolveConversation!: (response: CandidateWorkspaceConversationResponse) => void
    renderWorkspace({
      getWorkspaceConversation: vi.fn(
        () => new Promise<CandidateWorkspaceConversationResponse>((resolve) => (resolveConversation = resolve)),
      ),
    })

    // Nothing known before the load says a conversation exists, so the
    // workspace starts centred and drops once when the items arrive.
    expect(pane()).toHaveAttribute("data-chat-layout", "centred")
    await waitFor(() => expect(resolveConversation).toBeTypeOf("function"))
    resolveConversation({
      active_turn: null,
      items: [{ kind: "message", stream_position: 1, occurred_at: savedMessage.created_at, message: savedMessage }],
    } as CandidateWorkspaceConversationResponse)

    await waitFor(() => expect(within(thread()).getByText("Summarize the sources")).toBeInTheDocument())
    expect(pane()).toHaveAttribute("data-chat-layout", "bottom")
    expect(assistantRow()).toBeNull()
    expect(composer()).toHaveAttribute("placeholder", "Ask AI Assistant")
    expect(animations).toEqual([])
  })

  it("shows no centred state in a terminal workspace", () => {
    const snapshot = buildCoworkSnapshot("empty")
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={{ ...snapshot, task: { ...snapshot.task, status: "complete" } }}
      />,
    )

    expect(pane()).toHaveAttribute("data-chat-layout", "bottom")
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
    expect(assistantRow()).toBeNull()
  })
})
