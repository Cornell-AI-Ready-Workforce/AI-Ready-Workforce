/**
 * A candidate send that fails before the message is persisted must not lose the
 * typed text or leak a raw browser error. The optimistic bubble is still removed
 * (as it was before), but the body returns to the composer — unless the candidate
 * has already started a new draft — and the strip reads a candidate-safe
 * sentence, never a `TypeError: Failed to fetch` or any other raw `Error.message`.
 * A CandidateApiError (server-provided, sanitized) still passes through.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, screen, waitFor, act, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import type { CandidateWorkspaceMessage } from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(cleanup)

const SEND_FAILED = "Your message wasn't sent. Check your connection and try again."

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function renderWorkspace(overrides: Partial<CoworkWorkspaceApi>) {
  const api = buildCoworkApi(overrides)
  render(
    <CoworkWorkspace
      feedbackCondition="ai_feedback"
      snapshot={buildCoworkSnapshot("active")}
      sessionId="session-1"
      api={api}
    />,
  )
  return api
}

function composer(): HTMLTextAreaElement {
  return screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
}

// The conversation thread, excluding the composer — a controlled textarea renders
// its value as text content, so a message-bubble check must be scoped to here.
function thread(): HTMLElement {
  return document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
}

function send(body: string) {
  const input = composer()
  fireEvent.change(input, { target: { value: body } })
  fireEvent.keyDown(input, { key: "Enter" })
}

describe("Cowork Workspace — a send that fails before persistence", () => {
  it("restores the typed text, removes the optimistic bubble, and shows the send-failure strip", async () => {
    renderWorkspace({
      postWorkspaceMessage: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
    })

    send("Draft the risk note")
    // Optimistic clear-on-send is kept: the bubble shows, the composer empties.
    expect(within(thread()).getByText("Draft the risk note")).toBeInTheDocument()
    expect(composer().value).toBe("")

    expect(await screen.findByText(SEND_FAILED)).toBeInTheDocument()
    // The raw browser error is never shown to the candidate.
    expect(screen.queryByText("Failed to fetch")).toBeNull()
    // The unsent text returns to the composer, and the optimistic bubble is gone.
    await waitFor(() => expect(composer().value).toBe("Draft the risk note"))
    expect(within(thread()).queryByText("Draft the risk note")).toBeNull()
  })

  it("leaves a newly typed draft alone instead of overwriting it with the failed text", async () => {
    const post = deferred<CandidateWorkspaceMessage>()
    renderWorkspace({ postWorkspaceMessage: vi.fn().mockReturnValue(post.promise) })

    send("first attempt")
    expect(composer().value).toBe("")

    // The candidate starts a new question while the first send is still in flight.
    fireEvent.change(composer(), { target: { value: "a different question" } })
    expect(composer().value).toBe("a different question")

    await act(async () => {
      post.reject(new TypeError("Failed to fetch"))
    })

    expect(await screen.findByText(SEND_FAILED)).toBeInTheDocument()
    // The in-progress draft wins; the failed text is not restored over it.
    expect(composer().value).toBe("a different question")
    expect(screen.queryByText("first attempt")).toBeNull()
  })

  it("clears the composer and keeps it empty on a successful send", async () => {
    const api = renderWorkspace({})

    send("hello world")
    expect(composer().value).toBe("")
    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalledWith("hello world"))

    // No restore fires on success: the composer stays empty and the turn persists.
    await waitFor(() => expect(composer().value).toBe(""))
    expect(screen.getByText("hello world")).toBeInTheDocument()
  })

  it("passes a CandidateApiError's sanitized message through and still restores the text", async () => {
    renderWorkspace({
      postWorkspaceMessage: vi
        .fn()
        .mockRejectedValue(new CandidateApiError("That message was too long.", 400, "message_too_long")),
    })

    send("An overly long message")

    // Server-provided detail is sanitized already, so it reaches the candidate.
    expect(await screen.findByText("That message was too long.")).toBeInTheDocument()
    expect(screen.queryByText(SEND_FAILED)).toBeNull()
    await waitFor(() => expect(composer().value).toBe("An overly long message"))
  })

  it("returns the draft to the composer without waiting on a stuck recovery refetch", async () => {
    // Offline, the post-failure recovery refetch can hang. The draft must come
    // back the instant the send is known unsent, not when the network returns.
    // The initial backend load resolves; once armed, every reload (the refetch)
    // hangs, so a restore that waited on the refetch would never fire.
    let hangReloads = false
    const getWorkspaceConversation = vi.fn().mockImplementation(() =>
      hangReloads
        ? new Promise<never>(() => {})
        : Promise.resolve({ active_turn: null, items: [] }),
    )
    renderWorkspace({
      getWorkspaceConversation,
      postWorkspaceMessage: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
    })

    // Let the initial backend load settle so the post-failure refetch is a fresh
    // fetch (not deduped into the initial one), then arm the hang.
    await waitFor(() => expect(getWorkspaceConversation).toHaveBeenCalledTimes(1))
    hangReloads = true

    send("Draft the risk note")
    expect(composer().value).toBe("")

    // The strip shows and the unsent text returns while the refetch is still hung.
    expect(await screen.findByText(SEND_FAILED)).toBeInTheDocument()
    await waitFor(() => expect(composer().value).toBe("Draft the risk note"))
    // The recovery refetch was dispatched and is still pending — proving the
    // restore did not block on it.
    expect(getWorkspaceConversation.mock.calls.length).toBeGreaterThanOrEqual(2)
  })
})
