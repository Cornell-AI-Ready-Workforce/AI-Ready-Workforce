import type { CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"
import {
  startPerformanceMeasurement,
  type PerformanceMeasurement,
  type PerformanceOutcome,
} from "@/lib/aiw/performance"

type ConversationItems = CoworkWorkspaceBackendState["conversation"]["items"]

// The operational timings of one candidate send (lib/aiw/performance): its
// first visible reply, and its terminal turn with the changes it delivered.
// A turn returns whole messages, so the first reply is the first whole
// message or change, not a first token. Only the send's own requests carry
// the trace, and only the complete timing reports it.
export type AssistantTurnTiming = {
  readonly firstResponse: PerformanceMeasurement
  readonly complete: PerformanceMeasurement
  // Known once the candidate message is stored.
  requestMessageId: string | null
  // Set with the state the turn ends in; the next commit ends both timings.
  settled: PerformanceOutcome | null
}

export function startAssistantTurnTiming(): AssistantTurnTiming | null {
  const firstResponse = startPerformanceMeasurement("assistant.first_response")
  const complete = startPerformanceMeasurement("assistant.complete")
  if (!firstResponse || !complete) return null
  return { firstResponse, complete, requestMessageId: null, settled: null }
}

// How a settled request ended in the durable conversation.
export function assistantTurnOutcome(items: ConversationItems, requestMessageId: string): PerformanceOutcome {
  const failed = items.some((item) => item.kind === "assistant_failure" && item.request_message_id === requestMessageId)
  const stopped = items.some(
    (item) => item.kind === "assistant_turn" && item.outcome === "stopped" && item.request_message_id === requestMessageId,
  )
  return failed ? "error" : stopped ? "cancelled" : "ok"
}

function hasReply(items: ConversationItems, requestMessageId: string): boolean {
  return items.some((item) =>
    item.kind === "change_set"
      ? item.request_message_id === requestMessageId
      : item.kind === "message" &&
        item.message.role === "assistant" &&
        item.message.metadata.request_message_id === requestMessageId,
  )
}

// Callback-ref body: runs at each commit of the conversation, for every send
// the workspace still owns. The first commit that shows a reply ends the
// first-response timing; the first commit after the turn settled ends both.
// A send is released once both timings have ended, after their paint.
export function observeAssistantTurnPaint(timings: Set<AssistantTurnTiming>, items: ConversationItems): void {
  for (const timing of timings) {
    if (timing.firstResponse.ended && timing.complete.ended) {
      timings.delete(timing)
    } else if (timing.settled) {
      timing.firstResponse.endAfterPaint(timing.settled)
      timing.complete.endAfterPaint(timing.settled)
    } else if (timing.requestMessageId && hasReply(items, timing.requestMessageId)) {
      timing.firstResponse.endAfterPaint("ok")
    }
  }
}

// Leaving the workspace cancels every send still owned, even one whose paint
// is already scheduled.
export function cancelAssistantTurnTimings(timings: Set<AssistantTurnTiming>): void {
  for (const timing of timings) {
    timing.firstResponse.end("cancelled")
    timing.complete.end("cancelled")
  }
  timings.clear()
}
