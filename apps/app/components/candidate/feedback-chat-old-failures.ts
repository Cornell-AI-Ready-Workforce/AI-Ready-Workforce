import { useState } from "react"

import type { FeedbackChatMessage } from "@/lib/aiw/types"

export type ChatPlace = "corner" | "report" | "minimized"

/** What a screen reader does not announce: the failures that show without an alert, and the rows outside the live region. */
export interface OldFailures {
  /** Every row that had finished, delivered or failed, the person's own messages included. */
  replyIds: ReadonlySet<string>
  loadErrors: number
  /** Send failure ids rise, so this id and the lower ones are old. */
  sendFailureId: number
}

// A failure is old when it came with the loaded history, or when the open chat
// already showed it. One that happens while the chat is minimized stays new
// until the chat opens and closes once. Without this, a screen reader would
// announce the old ones again each time the chat opens.
export function useOldFailures(
  place: ChatPlace,
  messages: FeedbackChatMessage[] | undefined,
  loadErrors: number,
  sendFailureId: number,
): OldFailures {
  const loaded = messages !== undefined
  const present = {
    replyIds: new Set(messages?.filter((message) => message.status !== "pending").map((message) => message.id)),
    loadErrors,
    sendFailureId,
  }
  const [old, setOld] = useState<OldFailures>(present)
  const [previous, setPrevious] = useState({ place, loaded })
  // Set during render, so the chat never paints an old failure as an alert.
  if (previous.place !== place || previous.loaded !== loaded) {
    setPrevious({ place, loaded })
    if (previous.loaded !== loaded || previous.place !== "minimized") setOld(present)
  }
  return old
}
