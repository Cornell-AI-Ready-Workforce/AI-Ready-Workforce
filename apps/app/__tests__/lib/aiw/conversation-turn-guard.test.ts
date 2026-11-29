import { describe, expect, it } from "vitest"

import { CoworkWorkspaceStateError, parseCoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"

const AT = "2026-11-07T10:00:00Z"
const LATER = "2026-11-07T10:00:04.250000Z"

const modelStep = (overrides: Record<string, unknown> = {}) => ({
  kind: "model", heading: "Comparing the two drafts", started_at: AT, ended_at: LATER, ...overrides,
})
const toolStep = (overrides: Record<string, unknown> = {}) => ({
  kind: "tool", label: "Read candidate-memo.md", started_at: AT, ended_at: LATER, ...overrides,
})
const activeTurn = (overrides: Record<string, unknown> = {}) => ({
  request_message_id: "msg-1",
  assistant_turn_id: "turn-2",
  started_at: AT,
  progress: { steps: [modelStep(), toolStep(), modelStep({ heading: null, ended_at: null })] },
  ...overrides,
})
const turnItem = (overrides: Record<string, unknown> = {}) => ({
  kind: "assistant_turn",
  stream_position: 2,
  assistant_turn_id: "turn-1",
  request_message_id: "msg-1",
  started_at: AT,
  ended_at: LATER,
  outcome: "completed",
  steps: [modelStep(), toolStep({ label: "Reading candidate-memo.md", ended_at: null })],
  ...overrides,
})

function parse(conversation: Record<string, unknown>) {
  return parseCoworkWorkspaceBackendState({
    artifacts: { items: [] },
    conversation: { items: [], active_turn: null, ...conversation },
    progress: { steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: [] },
  })
}

function problem(conversation: Record<string, unknown>): string {
  try {
    parse(conversation)
  } catch (error) {
    expect(error).toBeInstanceOf(CoworkWorkspaceStateError)
    return (error as Error).message
  }
  throw new Error("expected the guard to reject the conversation")
}

describe("conversation turn guard", () => {
  it("accepts live progress and ended turns of every outcome", () => {
    const items = ["completed", "stopped", "failed"].map((outcome, index) =>
      turnItem({ outcome, stream_position: index + 1, assistant_turn_id: `turn-${index}` }),
    )
    const state = parse({ items, active_turn: activeTurn() })
    expect(state.conversation.items.map((item) => item.kind)).toEqual(["assistant_turn", "assistant_turn", "assistant_turn"])
    expect(state.conversation.active_turn?.progress.steps).toHaveLength(3)
    expect(parse({ items: [turnItem({ steps: [] })], active_turn: activeTurn({ progress: { steps: [] } }) })).toBeTruthy()
  })

  it.each([
    ["no progress", { progress: undefined }, "Malformed workspace conversation active turn: expected progress"],
    ["no steps", { progress: {} }, "Malformed workspace conversation active turn progress: expected steps[]"],
    ["empty turn id", { assistant_turn_id: "" }, 'Malformed workspace conversation active turn: "assistant_turn_id" must be non-empty'],
    ["bare-year start", { started_at: "2026" }, 'Malformed workspace conversation active turn: "started_at" must be an RFC3339 date-time'],
  ])("rejects an active turn with %s", (_name, overrides, message) => {
    expect(problem({ active_turn: activeTurn(overrides) })).toBe(message)
  })

  it.each([
    ["an unknown kind", modelStep({ kind: "thinking" }), 'unknown kind "thinking"'],
    ["a number heading", modelStep({ heading: 3 }), '"heading" must be a non-empty string or null'],
    ["no heading", modelStep({ heading: undefined }), '"heading" must be a non-empty string or null'],
    ["an empty heading", modelStep({ heading: "" }), '"heading" must be a non-empty string or null'],
    ["no label", toolStep({ label: undefined }), '"label" must be a non-empty string'],
    ["an empty label", toolStep({ label: "" }), '"label" must be a non-empty string'],
    ["a bare-year start", toolStep({ started_at: "2026" }), '"started_at" must be an RFC3339 date-time'],
    ["an impossible start", modelStep({ started_at: "2026-13-45T99:99:99Z" }), '"started_at" must be an RFC3339 date-time'],
    ["no end", toolStep({ ended_at: undefined }), '"ended_at" must be an RFC3339 date-time or null'],
    ["an end before its start", toolStep({ started_at: LATER, ended_at: AT }), '"ended_at" is before "started_at"'],
    ["a non-object", "Thinking", "expected an object"],
  ])("rejects a step with %s, live or ended", (_name, step, message) => {
    const expected = `Malformed workspace conversation turn step: ${message}`
    expect(problem({ active_turn: activeTurn({ progress: { steps: [step] } }) })).toBe(expected)
    expect(problem({ items: [turnItem({ steps: [modelStep(), step] })] })).toBe(expected)
  })

  it.each([
    ["an open step before the last", [modelStep({ ended_at: null }), toolStep()]],
    ["two open steps", [toolStep({ ended_at: null }), modelStep({ ended_at: null })]],
  ])("rejects live progress with %s", (_name, steps) => {
    expect(problem({ active_turn: activeTurn({ progress: { steps } }) })).toBe(
      "Malformed workspace conversation active turn progress: only the last step may be open",
    )
  })

  it.each([
    ["an unknown outcome", { outcome: "cancelled" }, 'unknown outcome "cancelled"'],
    ["no end", { ended_at: undefined }, '"ended_at" must be an RFC3339 date-time'],
    ["an unparseable start", { started_at: "2026-02-30T25:00:00Z" }, '"started_at" must be an RFC3339 date-time'],
    ["an empty turn id", { assistant_turn_id: "" }, '"assistant_turn_id" must be a non-empty string'],
    ["no request message", { request_message_id: undefined }, '"request_message_id" must be a non-empty string'],
    ["no steps", { steps: undefined }, "expected steps[]"],
  ])("rejects an ended turn with %s", (_name, overrides, message) => {
    expect(problem({ items: [turnItem(overrides)] })).toBe(`Malformed workspace conversation assistant turn: ${message}`)
  })

  it("keeps the stream order check for ended turns", () => {
    expect(problem({ items: [turnItem({ stream_position: 3 }), turnItem({ stream_position: 3 })] })).toBe(
      'Malformed workspace conversation item: "stream_position" must be strictly increasing',
    )
  })
})
