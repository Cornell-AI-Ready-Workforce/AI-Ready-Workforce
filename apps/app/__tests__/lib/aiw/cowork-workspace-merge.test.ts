import { describe, expect, it, onTestFinished, vi } from "vitest"

import { buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import {
  CoworkWorkspaceStateError,
  stripWorkspaceFolderPrefix,
  mergeCoworkWorkspaceBackendState,
  parseCoworkWorkspaceBackendState,
  type CoworkWorkspaceBackendState,
} from "@/lib/aiw/cowork-workspace"

const snapshot = buildCoworkSnapshot("active")

const backendMessage = (overrides: Partial<Record<string, unknown>> = {}) => ({
  message_id: "msg-1",
  tenant_id: "tenant-a",
  session_id: "session-1",
  role: "candidate",
  body: "Persisted question",
  metadata: { interaction_type: "ask" },
  seq: 1,
  created_by_actor: "candidate",
  created_at: "2026-07-05T10:00:00Z",
  ...overrides,
})

const messageItem = (overrides: Partial<Record<string, unknown>> = {}) => ({
  kind: "message",
  stream_position: 1,
  occurred_at: "2026-07-05T10:00:00Z",
  message: backendMessage(),
  ...overrides,
})

const changeSet = (overrides: Partial<Record<string, unknown>> = {}) => ({
  changeset_id: "cs-1",
  status: "pending",
  summary: "Revise memo",
  rationale: "Clarify the recommendation.",
  operations: [
    {
      operation_type: "update_artifact",
      summary: "Update recommendation",
      before_preview: "Before",
      after_preview: "After",
      target_artifact_id: "artifact-1",
      target_artifact_type: "memo",
    },
  ],
  ...overrides,
})

const changeSetItem = (overrides: Partial<Record<string, unknown>> = {}) => ({
  kind: "change_set",
  stream_position: 2,
  occurred_at: "2026-07-05T10:00:01Z",
  request_message_id: "msg-1",
  display_state: "awaiting_approval",
  chat_opened_at: null,
  changeset: changeSet(),
  changed_artifacts: [],
  ...overrides,
})

const artifact = (overrides: Partial<Record<string, unknown>> = {}) => ({
  artifact_id: "artifact-1",
  title: "memo.md",
  artifact_type: "markdown",
  updated_at: "2026-07-05T10:00:02Z",
  status: "active",
  latest_revision: {
    revision_id: "revision-3",
    revision_number: 3,
    metadata: { path: "outputs/memo.md" },
    created_by_actor: "ai_assistant",
    created_from_changeset_id: "cs-1",
    created_at: "2026-07-05T10:00:02Z",
  },
  ...overrides,
})

const completeState = (overrides: Partial<CoworkWorkspaceBackendState> = {}): CoworkWorkspaceBackendState => ({
  artifacts: { items: [] },
  conversation: { active_turn: null, items: [] },
  progress: { steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: [] },
  ...overrides,
})

const rawResponses = () => ({
  artifacts: { items: [] },
  conversation: { active_turn: null, items: [] },
  progress: { steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: [] },
})

describe("parseCoworkWorkspaceBackendState — durable conversation contract", () => {
  it("returns a complete validated state", () => {
    expect(parseCoworkWorkspaceBackendState(rawResponses())).toEqual(completeState())
  })

  it("accepts the authoritative active assistant turn", () => {
    const conversation = {
      active_turn: {
        request_message_id: "msg-1",
        assistant_turn_id: "turn-retry",
        started_at: "2026-08-25T10:00:00Z",
        retry_of_assistant_turn_id: "turn-failed",
        progress: { steps: [] },
      },
      items: [],
    }

    expect(parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation,
    }).conversation).toEqual(conversation)
  })

  it.each([
    ["artifacts", { ...rawResponses(), artifacts: {} }],
    ["progress", { ...rawResponses(), progress: {} }],
  ])("rejects a partial %s response", (_name, raw) => {
    expect(() => parseCoworkWorkspaceBackendState(raw)).toThrow(CoworkWorkspaceStateError)
  })

  it("requires a valid whole-minute timer field", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      progress: { steps: [], deliverables: [] },
    })).toThrow(/time_remaining_minutes/)
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      progress: { steps: [], time_remaining_minutes: -1, deliverables: [] },
    })).toThrow(/time_remaining_minutes/)
  })

  it("requires a null or ISO timebox_deadline_at anchor", () => {
    // Missing the required anchor field entirely.
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      progress: { steps: [], time_remaining_minutes: 10, deliverables: [] },
    })).toThrow(/timebox_deadline_at/)
    // Present but not null and not a string.
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      progress: { steps: [], time_remaining_minutes: 10, timebox_deadline_at: 123, deliverables: [] },
    })).toThrow(/timebox_deadline_at/)
    // A string that is not a parseable date-time.
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      progress: { steps: [], time_remaining_minutes: 10, timebox_deadline_at: "not-a-date", deliverables: [] },
    })).toThrow(/timebox_deadline_at/)
  })

  it("requires explicit deliverable selection fields", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      progress: {
        steps: [],
        time_remaining_minutes: 10,
        deliverables: [{ label: "Memo", done: true }],
      },
    })).toThrow(/deliverable progress/)
  })

  it("rejects an unknown progress state before rendering", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      progress: {
        steps: [{ key: "review", label: "Review", state: "mystery" }],
        time_remaining_minutes: 10,
        deliverables: [],
      },
    })).toThrow(/unknown "state"/)
  })

  it.each([
    [
      "duplicate keys",
      [
        { key: "memo", label: "Memo", selected_artifact_id: null, selected_artifact_title: null, eligible_artifact_ids: [], linked_elsewhere: [] },
        { key: "memo", label: "Memo again", selected_artifact_id: null, selected_artifact_title: null, eligible_artifact_ids: [], linked_elsewhere: [] },
      ],
    ],
    [
      "a selected artifact outside the eligible set",
      [{ key: "memo", label: "Memo", selected_artifact_id: "artifact-2", selected_artifact_title: "memo.md", eligible_artifact_ids: ["artifact-1"], linked_elsewhere: [] }],
    ],
    [
      "a held file that names an unknown row",
      [{ key: "memo", label: "Memo", selected_artifact_id: null, selected_artifact_title: null, eligible_artifact_ids: [], linked_elsewhere: [{ artifact_id: "artifact-2", deliverable_key: "email" }] }],
    ],
  ])("rejects %s in deliverable progress", (_label, deliverables) => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      progress: { steps: [], time_remaining_minutes: 10, deliverables },
    })).toThrow(/deliverable progress/)
  })

  it("rejects malformed artifact revision metadata before rendering", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      artifacts: { items: [artifact({ latest_revision: { revision_id: "r", revision_number: 1, metadata: null, created_by_actor: "system", created_at: "now" } })] },
    })).toThrow(CoworkWorkspaceStateError)
  })

  it("accepts a source artifact without a revision", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      artifacts: { items: [artifact({ latest_revision: null })] },
    })).not.toThrow()
  })

  it("rejects out-of-order stream positions", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: { active_turn: null, items: [messageItem({ stream_position: 2 }), changeSetItem({ stream_position: 1 })] },
    })).toThrow(/strictly increasing/)
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: { active_turn: null, items: [messageItem({ stream_position: 0 })] },
    })).toThrow(/strictly increasing/)
  })

  it("rejects unknown message roles and malformed metadata", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: { active_turn: null, items: [messageItem({ message: backendMessage({ role: "tool" }) })] },
    })).toThrow(/unknown role/)
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: { active_turn: null, items: [messageItem({ message: backendMessage({ metadata: [] }) })] },
    })).toThrow(/metadata/)
  })

  it("rejects unknown Change Set display states and a missing chat timestamp field", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: { active_turn: null, items: [changeSetItem({ stream_position: 1, display_state: "pending" })] },
    })).toThrow(/unknown display_state/)
    const missingChat = changeSetItem({ stream_position: 1 })
    Reflect.deleteProperty(missingChat, "chat_opened_at")
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: { active_turn: null, items: [missingChat] },
    })).toThrow(/chat_opened_at/)
  })

  it.each([
    ["no changed_artifacts list", undefined],
    ["a changed file without a path", [{ artifact_id: "artifact-1", created: false }]],
    ["a changed file without a created flag", [{ artifact_id: "artifact-1", path: "outputs/memo.md" }]],
  ])("rejects a change set with %s", (_label, changedArtifacts) => {
    const item = changeSetItem({ stream_position: 1, display_state: "applied", changed_artifacts: changedArtifacts })
    if (changedArtifacts === undefined) Reflect.deleteProperty(item, "changed_artifacts")
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: { active_turn: null, items: [item] },
    })).toThrow(/changed[_ ]artifact/)
  })

  it("accepts a sanitized retryable assistant failure receipt", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: {
        active_turn: null,
        items: [{
          kind: "assistant_failure",
          stream_position: 1,
          occurred_at: "2026-07-05T10:00:01Z",
          request_message_id: "msg-1",
          assistant_turn_id: "turn-1",
          error_code: "assistant_turn_provider_unavailable",
          can_retry: true,
        }],
      },
    })).not.toThrow()
  })

  it("rejects an assistant failure without an explicit retry state", () => {
    expect(() => parseCoworkWorkspaceBackendState({
      ...rawResponses(),
      conversation: {
        active_turn: null,
        items: [{
          kind: "assistant_failure",
          stream_position: 1,
          occurred_at: "2026-07-05T10:00:01Z",
          request_message_id: "msg-1",
          assistant_turn_id: "turn-1",
          error_code: "assistant_turn_provider_unavailable",
        }],
      },
    })).toThrow(/can_retry/)
  })
})

describe("mergeCoworkWorkspaceBackendState — conversation and file presenter", () => {
  it("uses backend state without retaining stale fixture rows", () => {
    const merged = mergeCoworkWorkspaceBackendState(snapshot, completeState())
    expect(merged.messages).toEqual([])
    expect(merged.progress.steps).toEqual([])
    expect(merged.artifacts).toEqual([])
    expect(merged.task.deliverables).toEqual([])
  })

  it("maps ordered conversation messages without deriving action state", () => {
    const merged = mergeCoworkWorkspaceBackendState(snapshot, completeState({
      conversation: {
        active_turn: null,
        items: [
          messageItem() as never,
          messageItem({
            stream_position: 2,
            message: backendMessage({ message_id: "msg-2", role: "assistant", body: "Persisted answer", seq: 2, metadata: {} }),
          }) as never,
        ],
      },
    }))
    expect(merged.messages).toEqual([
      expect.objectContaining({ id: "msg-1", role: "user", body: "Persisted question" }),
      expect.objectContaining({ id: "msg-2", role: "assistant", body: "Persisted answer" }),
    ])
  })

  it("does not derive progress from a pending proposal", () => {
    const merged = mergeCoworkWorkspaceBackendState(snapshot, completeState({
      conversation: { active_turn: null, items: [changeSetItem({ stream_position: 1 }) as never] },
    }))
    expect(merged.progress.steps).toEqual([])
  })

  it("preserves path, revision, and approved-AI provenance for the file rail", () => {
    const merged = mergeCoworkWorkspaceBackendState(snapshot, completeState({
      artifacts: { items: [artifact() as never] },
    }))
    expect(merged.artifacts[0]).toMatchObject({
      name: "memo.md",
      path: "outputs/memo.md",
      revisionNumber: 3,
      createdFromChangeSetId: "cs-1",
      createdByActor: "ai_assistant",
    })
    expect(merged.artifacts[0]).not.toHaveProperty("deck")
  })

  it.each(["deck_html_v1", "output_html_v1"])("labels the deck profile of %s in the file list", (format) => {
    const deck = artifact({
      title: "q3-plan.html",
      profile: "deck",
      artifact_type: "html",
      latest_revision: {
        ...artifact().latest_revision,
        metadata: { path: "outputs/q3-plan.html", content_mode: format },
      },
    })
    const merged = mergeCoworkWorkspaceBackendState(snapshot, completeState({
      artifacts: { items: [deck as never] },
    }))
    expect(merged.artifacts[0]).toMatchObject({ name: "q3-plan.html", ext: "html", deck: true })
  })

  it("shows file and message times in the viewer's time zone", async () => {
    // The formatter reads the time zone when the module loads.
    vi.stubEnv("TZ", "America/New_York")
    onTestFinished(() => {
      vi.unstubAllEnvs()
    })
    vi.resetModules()
    const workspace = await import("@/lib/aiw/cowork-workspace")
    const at = "2026-10-05T18:38:00Z"
    const merged = workspace.mergeCoworkWorkspaceBackendState(snapshot, completeState({
      artifacts: { items: [artifact({ latest_revision: { ...artifact().latest_revision, created_at: at } }) as never] },
      conversation: { active_turn: null, items: [messageItem({ message: backendMessage({ created_at: at }) }) as never] },
    }))
    expect(merged.artifacts[0].updatedAt).toMatch(/^2:38\sPM$/)
    expect(merged.messages[0].createdAt).toMatch(/^2:38\sPM$/)
  })

  it("maps server progress states, the timebox anchor, and authoritative deliverables", () => {
    const merged = mergeCoworkWorkspaceBackendState(snapshot, completeState({
      progress: {
        steps: [{ key: "review", label: "Review", state: "todo" }],
        time_remaining_minutes: 19,
        timebox_deadline_at: "2026-07-07T00:30:00Z",
        deliverables: [{
          key: "memo",
          label: "Memo",
          selected_artifact_id: "artifact-1",
          selected_artifact_title: "memo.md",
          eligible_artifact_ids: ["artifact-1", "artifact-2"],
          linked_elsewhere: [],
        }],
      },
    }))
    expect(merged.progress.steps[0].state).toBe("todo")
    expect(merged.task.timeRemainingMinutes).toBe(19)
    // The poll's server anchor is authoritative for the timer, not the seed snapshot.
    expect(merged.task.timeboxDeadlineAt).toBe("2026-07-07T00:30:00Z")
    expect(merged.task.deliverables).toEqual([{
      key: "memo",
      label: "Memo",
      selectedArtifactId: "artifact-1",
      selectedArtifactTitle: "memo.md",
      eligibleArtifactIds: ["artifact-1", "artifact-2"],
      linkedElsewhere: [],
    }])
  })
})


describe("stripWorkspaceFolderPrefix", () => {
  it.each([
    ["(*sources/Dana's email*)", "(*Dana's email*)"],
    ["https://example.test/sources/x", "https://example.test/sources/x"],
    ["Open sources/a and outputs/b", "Open a and b"],
    ["_sources/a_ `outputs/b` \"sources/c\" 'outputs/d' [sources/e]", "_a_ `b` \"c\" 'd' [e]"],
    ["/sources/a :outputs/b otheroutputs/c", "/sources/a :outputs/b otheroutputs/c"],
  ])("normalizes %s", (input, expected) => {
    expect(stripWorkspaceFolderPrefix(input)).toBe(expected)
  })
})
