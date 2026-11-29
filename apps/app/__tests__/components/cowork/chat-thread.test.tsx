import { useState } from "react"
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { Composer } from "@/components/candidate/cowork/chat-composer"
import {
  ChatThread,
  type CoworkConversationRenderItem,
} from "@/components/candidate/cowork/chat-thread"
import type { CandidateWorkspaceContextItem } from "@/lib/aiw/types"

const failureItem: CoworkConversationRenderItem = {
  kind: "assistant_failure",
  stream_position: 1,
  occurred_at: "",
  request_message_id: "req-1",
  assistant_turn_id: "turn-1",
  error_code: "assistant_turn_transport_unavailable",
  can_retry: true,
}

function renderThread(props: { responding: boolean; items?: CoworkConversationRenderItem[] }) {
  return render(
    <ChatThread
      items={props.items ?? []}
      assistantName="AI Assistant"
      responding={props.responding}
    />,
  )
}

describe("ChatThread retry clears the failed-turn card", () => {
  it("removes the durable failure card once its retry has started", () => {
    const { rerender } = render(
      <ChatThread
        items={[failureItem]}
        assistantName="AI Assistant"
        responding={false}
        onAssistantFailureRetry={() => {}}
      />,
    )
    expect(screen.getByText("Response unavailable")).toBeInTheDocument()

    // Retry accepted: the turn starts (responding) and this turn is the one
    // being retried — the error card gives way to the running status.
    rerender(
      <ChatThread
        items={[failureItem]}
        assistantName="AI Assistant"
        responding
        retryingAssistantTurnId="turn-1"
        onAssistantFailureRetry={() => {}}
      />,
    )
    expect(screen.queryByText("Response unavailable")).toBeNull()
  })

  it("re-renders the failure card when the retry itself fails", () => {
    const { rerender } = render(
      <ChatThread
        items={[failureItem]}
        assistantName="AI Assistant"
        responding
        retryingAssistantTurnId="turn-1"
        onAssistantFailureRetry={() => {}}
      />,
    )
    expect(screen.queryByText("Response unavailable")).toBeNull()

    // Retry failed: responding clears, the retry lock releases, the card returns.
    rerender(
      <ChatThread
        items={[failureItem]}
        assistantName="AI Assistant"
        responding={false}
        retryingAssistantTurnId={null}
        onAssistantFailureRetry={() => {}}
      />,
    )
    expect(screen.getByText("Response unavailable")).toBeInTheDocument()
  })

  it("removes the transport failure card once its retry has started", () => {
    const transportFailure = { requestMessageId: "req-1", retryOfAssistantTurnId: null }
    const { rerender } = render(
      <ChatThread
        items={[]}
        assistantName="AI Assistant"
        responding={false}
        assistantTransportFailure={transportFailure}
        onAssistantTransportRetry={() => {}}
      />,
    )
    expect(screen.getByText("Response unavailable")).toBeInTheDocument()

    rerender(
      <ChatThread
        items={[]}
        assistantName="AI Assistant"
        responding
        retryingAssistantTurnId="transport:req-1:initial"
        assistantTransportFailure={transportFailure}
        onAssistantTransportRetry={() => {}}
      />,
    )
    expect(screen.queryByText("Response unavailable")).toBeNull()
  })
})

describe("ChatThread turn progress (L530)", () => {
  const T0 = Date.parse("2026-11-07T10:00:00.000Z")
  const at = (seconds: number) => new Date(T0 + seconds * 1000).toISOString()
  const planning = { kind: "model" as const, heading: "Planning the day", started_at: at(0), ended_at: at(40) }
  const ask: CoworkConversationRenderItem = {
    kind: "message",
    message: { id: "msg-ask", role: "user", body: "Draft the email", createdAt: "10:00 AM" },
  }
  const ended = (outcome: "completed" | "failed", seconds: number): CoworkConversationRenderItem => ({
    kind: "assistant_turn",
    stream_position: 2,
    assistant_turn_id: "turn-1",
    request_message_id: "req-1",
    started_at: at(0),
    ended_at: at(seconds),
    outcome,
    steps: [planning],
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it("hands the running block over to the ended turn's block in place, still open and focused", () => {
    vi.useFakeTimers()
    vi.setSystemTime(T0 + 45_000)
    const live: CoworkConversationRenderItem = {
      kind: "live_turn",
      assistantTurnId: "turn-1",
      startedAt: T0,
      steps: [planning, { kind: "tool", label: "Reading plan.md", started_at: at(40), ended_at: null }],
    }
    const { rerender } = render(<ChatThread items={[ask, live]} assistantName="AI Assistant" responding />)
    const header = screen.getByRole("button", { name: "Reading plan.md" })
    fireEvent.click(header)
    header.focus()

    const reply: CoworkConversationRenderItem = {
      kind: "message",
      message: { id: "msg-reply", role: "assistant", body: "Here is the draft.", createdAt: "10:01 AM" },
    }
    rerender(<ChatThread items={[ask, ended("completed", 70), reply]} assistantName="AI Assistant" responding={false} />)

    const done = screen.getByRole("button", { name: "Worked for 1m 10s" })
    expect(done).toBe(header)
    expect(done).toHaveAttribute("aria-expanded", "true")
    expect(done).toHaveFocus()
    expect(screen.getAllByRole("list")).toHaveLength(1)
    expect(done.compareDocumentPosition(screen.getByText("Here is the draft."))).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  })

  it("shows a failed turn's block above its failure card", () => {
    const error = vi.spyOn(console, "error")
    render(<ChatThread items={[ask, ended("failed", 32), failureItem]} assistantName="AI Assistant" />)

    const failed = screen.getByRole("button", { name: "Failed" })
    expect(failed).toHaveTextContent("Failed · 32s")
    expect(failed.compareDocumentPosition(screen.getByText("Response unavailable"))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    )
    // The block and the card name the same turn; their keys must not collide.
    expect(error).not.toHaveBeenCalled()
  })
})

describe("ChatThread change card", () => {
  it("heads the card with the assistant's name and the time of the change, as a reply is headed", () => {
    const items = [
      {
        kind: "change_set",
        stream_position: 3,
        // 6:31 PM in the test's own time zone.
        occurred_at: new Date(2026, 9, 14, 18, 31).toISOString(),
        request_message_id: "request-1",
        note: "Drafted the complete Working Session Plan.",
        display_state: "applied",
        chat_opened_at: null,
        changeset: { changeset_id: "changeset-1" },
        changed_artifacts: [],
      },
    ] as unknown as CoworkConversationRenderItem[]

    renderThread({ responding: false, items })

    const card = screen.getByRole("article", { name: "Changes" })
    const name = within(card).getByText("AI Assistant")
    expect(within(card).getByText(/^6:31\sPM$/)).toBeInTheDocument()
    expect(name.compareDocumentPosition(within(card).getByText("Drafted the complete Working Session Plan.")))
      .toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  })
})

describe("ChatThread assistant message controls", () => {
  it("offers Copy message and no regenerate control", () => {
    const items = [
      {
        kind: "message",
        message: {
          id: "assistant-1",
          role: "assistant",
          body: "The review is complete.",
          createdAt: "12:01 PM",
        },
      },
    ] as unknown as CoworkConversationRenderItem[]

    renderThread({ responding: false, items })

    expect(screen.getByRole("button", { name: "Copy message" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Regenerate response" })).toBeNull()
  })
})

describe("ChatThread Add to chat", () => {
  it("offers exact assistant output selections but never user message selections", async () => {
    const add = vi.fn(async () => undefined)
    const items = [
      {
        kind: "message",
        message: {
          id: "user-1",
          role: "user",
          body: "Candidate-only sentence",
          createdAt: "12:00 PM",
        },
      },
      {
        kind: "message",
        message: {
          id: "assistant-1",
          role: "assistant",
          body: "Use this exact recommendation.",
          createdAt: "12:01 PM",
        },
      },
    ] as CoworkConversationRenderItem[]
    render(
      <ChatThread
        items={items}
        assistantName="AI Assistant"
        responding={false}
        onAddContext={add}
      />,
    )

    const userText = screen.getByText("Candidate-only sentence")
    const userRange = document.createRange()
    userRange.selectNodeContents(userText)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(userRange)
    fireEvent.pointerUp(userText)
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull()

    const assistantText = screen.getByText("Use this exact recommendation.")
    const assistantRange = document.createRange()
    assistantRange.setStart(assistantText.firstChild!, 4)
    assistantRange.setEnd(assistantText.firstChild!, 14)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(assistantRange)
    fireEvent.pointerUp(assistantText)
    fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))

    await waitFor(() => expect(add).toHaveBeenCalledTimes(1))
    expect(add).toHaveBeenCalledWith(expect.objectContaining({
      source_kind: "assistant_message",
      source_id: "assistant-1",
      source_revision_id: null,
      segments: [expect.objectContaining({ text_node_id: "message-body", start_utf16: 4, end_utf16: 14 })],
    }))
  })
})

class TestMediaRecorder {
  static isTypeSupported = vi.fn(() => true)
  static latest: TestMediaRecorder | null = null

  state: RecordingState = "inactive"
  mimeType: string
  ondataavailable: ((event: BlobEvent) => void) | null = null
  onstop: (() => void) | null = null

  constructor(_stream: MediaStream, options?: MediaRecorderOptions) {
    this.mimeType = options?.mimeType ?? "audio/webm"
    TestMediaRecorder.latest = this
  }

  start() {
    this.state = "recording"
  }

  stop() {
    this.state = "inactive"
    this.ondataavailable?.({ data: new Blob(["voice"], { type: this.mimeType }) } as BlobEvent)
    this.onstop?.()
  }
}

const originalMediaDevices = Object.getOwnPropertyDescriptor(navigator, "mediaDevices")

const STARTING_PROMPT =
  "Briefly describe each attached source in 1-2 sentences"

describe("Composer starting hint", () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it("appears after two idle minutes and sends the suggested prompt through its own path", () => {
    vi.useFakeTimers()
    const send = vi.fn()
    const tryPrompt = vi.fn()
    render(<Composer onSend={send} startingPrompt={{ text: STARTING_PROMPT, send: tryPrompt }} />)

    expect(screen.queryByText("Need something to start with?")).toBeNull()
    act(() => vi.advanceTimersByTime(119_999))
    expect(screen.queryByText("Need something to start with?")).toBeNull()

    act(() => vi.advanceTimersByTime(1))
    expect(screen.getByText("Need something to start with?")).toBeInTheDocument()
    expect(screen.getByText(STARTING_PROMPT)).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Try it" }))
    // The ordinary Send path never carries the starting prompt, so the
    // workspace can mark that message as its own suggestion.
    expect(tryPrompt).toHaveBeenCalledTimes(1)
    expect(send).not.toHaveBeenCalled()
    expect(screen.queryByText("Need something to start with?")).toBeNull()
  })

  it("does not interrupt a candidate who starts typing", () => {
    vi.useFakeTimers()
    render(<Composer onSend={() => {}} startingPrompt={{ text: STARTING_PROMPT, send: () => {} }} />)

    fireEvent.change(screen.getByLabelText("Ask the AI Assistant"), {
      target: { value: "I am drafting my own prompt" },
    })
    act(() => vi.advanceTimersByTime(120_000))

    expect(screen.queryByText("Need something to start with?")).toBeNull()
  })

  it("dismisses the hint without sending or rearming it", () => {
    vi.useFakeTimers()
    const send = vi.fn()
    const tryPrompt = vi.fn()
    render(<Composer onSend={send} startingPrompt={{ text: STARTING_PROMPT, send: tryPrompt }} />)
    act(() => vi.advanceTimersByTime(120_000))

    fireEvent.click(screen.getByRole("button", { name: "Dismiss starting suggestion" }))
    act(() => vi.advanceTimersByTime(120_000))

    expect(send).not.toHaveBeenCalled()
    expect(tryPrompt).not.toHaveBeenCalled()
    expect(screen.queryByText("Need something to start with?")).toBeNull()
  })
})

function contextItem(overrides: Partial<CandidateWorkspaceContextItem>): CandidateWorkspaceContextItem {
  return {
    context_item_id: "11111111-1111-4111-8111-111111111111",
    tenant_id: "tenant-a",
    session_id: "session-1",
    created_by_subject: "candidate-1",
    source_kind: "artifact_revision",
    source_id: "artifact-1",
    source_revision_id: "revision-1",
    source_content_hash: "1".repeat(64),
    segments: [{ text_node_id: "content", start_utf16: 0, end_utf16: 8, quote_sha256: "2".repeat(64) }],
    source_label: "sources/Dana's email · revision 1",
    resolved_quote: "Thursday",
    created_at: "2026-07-05T10:00:06Z",
    removed_at: null,
    consumed_by_request_message_id: null,
    ...overrides,
  }
}

describe("Composer context chips", () => {
  it("labels a file chip by the file name without its folder", () => {
    // L193. The API sends the label with the folder; the chip drops it.
    render(
      <Composer
        onSend={() => {}}
        onRemoveContext={() => {}}
        contextItems={[
          contextItem({}),
          contextItem({
            context_item_id: "22222222-2222-4222-8222-222222222222",
            source_kind: "assistant_message",
            source_id: "message-1",
            source_revision_id: null,
            source_label: "AI Assistant response",
            resolved_quote: "Persisted",
          }),
          contextItem({
            context_item_id: "33333333-3333-4333-8333-333333333333",
            source_label: "sources/Q3/Q4 plan · revision 1",
            resolved_quote: "Budget",
          }),
        ]}
      />,
    )

    expect(screen.getByText("Dana's email · revision 1")).toBeInTheDocument()
    expect(screen.queryByText(/sources\//)).toBeNull()
    expect(screen.getByRole("button", { name: "Remove context from Dana's email · revision 1: Thursday" })).toBeInTheDocument()
    expect(screen.getByText("AI Assistant response")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Remove context from AI Assistant response: Persisted" })).toBeInTheDocument()
    // A slash inside the title stays.
    expect(screen.getByText("Q3/Q4 plan · revision 1")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Remove context from Q3/Q4 plan · revision 1: Budget" })).toBeInTheDocument()
  })
})

describe("Composer internal-test dictation", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    TestMediaRecorder.latest = null
    if (originalMediaDevices) {
      Object.defineProperty(navigator, "mediaDevices", originalMediaDevices)
    } else {
      Reflect.deleteProperty(navigator, "mediaDevices")
    }
  })

  function installMedia() {
    const stopTrack = vi.fn()
    const getUserMedia = vi.fn(async () => ({
      getTracks: () => [{ stop: stopTrack }],
    } as unknown as MediaStream))
    vi.stubGlobal("MediaRecorder", TestMediaRecorder)
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia },
    })
    return { getUserMedia, stopTrack }
  }

  it("records, transcribes into an editable draft, and sends only after review", async () => {
    const { stopTrack } = installMedia()
    const send = vi.fn()
    const transcribe = vi.fn(async (audio: Blob, durationMs: number) => {
      expect(audio).toBeInstanceOf(Blob)
      expect(durationMs).toBeGreaterThan(0)
      return {
        transcript: "Compare the current plan with the source.",
        receipt_id: "receipt-1",
        provider: "openai",
        model: "test-transcriber",
        retention_state: "raw_audio_retained" as const,
      }
    })
    render(
      <Composer
        onSend={send}
        dictationMode="internal_test"
        onTranscribeDictation={transcribe}
      />,
    )
    const composer = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(composer, { target: { value: "Keep this draft." } })
    fireEvent.click(screen.getByRole("button", { name: "Start dictation" }))

    expect(await screen.findByText("Recording…")).toBeInTheDocument()
    expect(composer).toBeDisabled()
    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }))

    await waitFor(() => expect(transcribe).toHaveBeenCalledTimes(1))
    expect(transcribe.mock.calls[0][0]).toBeInstanceOf(Blob)
    expect(transcribe.mock.calls[0][1]).toBeGreaterThan(0)
    expect(await screen.findByText("Transcript ready")).toBeInTheDocument()
    expect(composer).toHaveValue(
      "Keep this draft.\nCompare the current plan with the source.",
    )
    expect(send).not.toHaveBeenCalled()
    expect(stopTrack).toHaveBeenCalled()
    expect(TestMediaRecorder.latest?.ondataavailable).toBeNull()
    expect(TestMediaRecorder.latest?.onstop).toBeNull()

    fireEvent.change(composer, { target: { value: "Edited dictated draft" } })
    fireEvent.click(screen.getByRole("button", { name: "Send message" }))
    expect(send).toHaveBeenCalledWith("Edited dictated draft")
  })

  it("cancels a reviewed transcript back to the untouched typed draft", async () => {
    installMedia()
    render(
      <Composer
        onSend={() => {}}
        dictationMode="internal_test"
        onTranscribeDictation={vi.fn(async () => ({
          transcript: "Dictated addition.",
          receipt_id: "receipt-1",
          provider: "openai",
          model: "test-transcriber",
          retention_state: "raw_audio_retained" as const,
        }))}
      />,
    )
    const composer = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(composer, { target: { value: "Original draft" } })
    fireEvent.click(screen.getByRole("button", { name: "Start dictation" }))
    await screen.findByText("Recording…")
    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }))
    await screen.findByText("Transcript ready")

    fireEvent.click(screen.getByRole("button", { name: "Cancel dictation" }))
    expect(composer).toHaveValue("Original draft")
  })

  it("preserves typed work and quietly disables a permission-blocked microphone", async () => {
    vi.stubGlobal("MediaRecorder", TestMediaRecorder)
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockRejectedValue(
          new DOMException("blocked", "NotAllowedError"),
        ),
      },
    })
    render(
      <Composer
        onSend={() => {}}
        dictationMode="internal_test"
        onTranscribeDictation={vi.fn()}
      />,
    )
    const composer = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(composer, { target: { value: "Typed work stays" } })
    fireEvent.click(screen.getByRole("button", { name: "Start dictation" }))

    const mic = await screen.findByRole("button", { name: "Start dictation" })
    expect(mic).toHaveAttribute("aria-disabled", "true")
    expect(screen.queryByText("Microphone access was blocked. Allow it in your browser settings or keep typing.")).toBeNull()

    expect(mic).toHaveAccessibleDescription("Microphone blocked in browser settings")
    expect(composer).toHaveValue("Typed work stays")
  })

  it("releases captured chunks and callbacks after provider failure", async () => {
    installMedia()
    render(
      <Composer
        onSend={() => {}}
        dictationMode="internal_test"
        onTranscribeDictation={vi.fn().mockRejectedValue(new Error("provider down"))}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Start dictation" }))
    await screen.findByText("Recording…")
    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }))

    expect(
      await screen.findByText("Couldn’t transcribe that recording. Try again or keep typing."),
    ).toBeInTheDocument()
    expect(TestMediaRecorder.latest?.ondataavailable).toBeNull()
    expect(TestMediaRecorder.latest?.onstop).toBeNull()
  })

  it("cancels recording without transcribing or reusing its audio", async () => {
    installMedia()
    const transcribe = vi.fn(async (audio: Blob) => ({
      transcript: "Fresh recording.",
      receipt_id: "receipt-2",
      provider: "openai",
      model: "test-transcriber",
      retention_state: "raw_audio_retained" as const,
      size: audio.size,
    }))
    render(
      <Composer
        onSend={() => {}}
        dictationMode="internal_test"
        onTranscribeDictation={transcribe}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Start dictation" }))
    await screen.findByText("Recording…")
    fireEvent.click(screen.getByRole("button", { name: "Cancel dictation" }))

    expect(transcribe).not.toHaveBeenCalled()
    expect(screen.getByRole("button", { name: "Start dictation" })).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Start dictation" }))
    await screen.findByText("Recording…")
    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }))
    await screen.findByText("Transcript ready")
    expect(transcribe).toHaveBeenCalledTimes(1)
    expect((transcribe.mock.calls[0][0] as Blob).size).toBe(5)
  })

  it("detaches recorder callbacks and stops media tracks on unmount", async () => {
    const { stopTrack } = installMedia()
    const { unmount } = render(
      <Composer
        onSend={() => {}}
        dictationMode="internal_test"
        onTranscribeDictation={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Start dictation" }))
    await screen.findByText("Recording…")
    const recorder = TestMediaRecorder.latest

    unmount()

    expect(recorder?.ondataavailable).toBeNull()
    expect(recorder?.onstop).toBeNull()
    expect(stopTrack).toHaveBeenCalled()
  })
})

describe("Composer stop control and queued draft", () => {
  function QueuedComposer({
    busy,
    onSend,
    onStop,
  }: {
    busy: boolean
    onSend: (body: string) => void
    onStop?: () => void
  }) {
    const [queuedDraft, setQueuedDraft] = useState<string | null>(null)
    return (
      <Composer
        onSend={onSend}
        busy={busy}
        onStop={onStop}
        queuedDraft={queuedDraft}
        onQueueChange={setQueuedDraft}
      />
    )
  }

  it("keeps the draft editable and swaps Send for Stop while a turn runs", () => {
    const stop = vi.fn()
    render(<QueuedComposer busy onSend={() => {}} onStop={stop} />)

    const draft = screen.getByLabelText("Ask the AI Assistant")
    expect(draft).not.toBeDisabled()
    fireEvent.change(draft, { target: { value: "the next ask" } })
    expect(draft).toHaveValue("the next ask")

    expect(screen.queryByRole("button", { name: "Send message" })).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    expect(stop).toHaveBeenCalledTimes(1)
  })

  it("keeps the draft queued while the candidate edits it", () => {
    const send = vi.fn()
    render(<QueuedComposer busy onSend={send} onStop={() => {}} />)

    const draft = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(draft, { target: { value: "queue this one" } })
    fireEvent.keyDown(draft, { key: "Enter" })
    fireEvent.change(draft, { target: { value: "queue this one, edited" } })

    expect(screen.getByText("Queued")).toBeInTheDocument()
    expect(draft).toHaveValue("queue this one, edited")
    expect(send).not.toHaveBeenCalled()
  })

  it("clears the queued draft from the box's remove control", () => {
    const send = vi.fn()
    render(<QueuedComposer busy onSend={send} onStop={() => {}} />)

    const draft = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(draft, { target: { value: "queue this one" } })
    fireEvent.keyDown(draft, { key: "Enter" })

    fireEvent.click(screen.getByRole("button", { name: "Remove queued message" }))

    expect(screen.queryByText("Queued")).toBeNull()
    expect(draft).toHaveValue("")
    expect(send).not.toHaveBeenCalled()
  })

  it("clears the queue when the candidate sends the draft themselves", () => {
    const send = vi.fn()
    function Harness() {
      const [busy, setBusy] = useState(true)
      const [queuedDraft, setQueuedDraft] = useState<string | null>(null)
      return (
        <div>
          <button type="button" onClick={() => setBusy(false)}>
            end turn
          </button>
          <Composer
            onSend={send}
            busy={busy}
            onStop={() => {}}
            queuedDraft={queuedDraft}
            onQueueChange={setQueuedDraft}
          />
        </div>
      )
    }
    render(<Harness />)

    const draft = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(draft, { target: { value: "queue this one" } })
    fireEvent.keyDown(draft, { key: "Enter" })
    fireEvent.click(screen.getByRole("button", { name: "end turn" }))

    // No queue owner in this harness, so the candidate sends it by hand: the
    // queue must not survive to be drained a second time.
    fireEvent.keyDown(draft, { key: "Enter" })

    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith("queue this one")
    expect(screen.queryByText("Queued")).toBeNull()
    expect(draft).toHaveValue("")
  })
})
