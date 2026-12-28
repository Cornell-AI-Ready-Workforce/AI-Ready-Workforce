import { useRef, useState } from "react"
import { flushSync } from "react-dom"

// The corner chat's minimized state (L787): which replies the person has seen,
// so that a later one marks the button, and where they were reading.
export function useChatMinimize({ loaded, finishedReplies, narrow }: {
  /** The history has loaded. */
  loaded: boolean
  finishedReplies: number
  narrow: boolean
}) {
  // The finished replies the person had seen when the chat was minimized; null while it is open.
  const [seenReplies, setSeenReplies] = useState<number | null>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const readingRef = useRef<{ top: number; replies: number } | null>(null)

  // Infinity stands for a history that has not loaded: its replies are not new,
  // so the count starts when it loads. On a narrow page the chat shows in the
  // report, so its replies are seen there.
  const allSeen = loaded && (narrow || seenReplies === Infinity)
  if (seenReplies !== null && allSeen && seenReplies !== finishedReplies) setSeenReplies(finishedReplies)

  function minimize(): void {
    readingRef.current = loaded && listRef.current ? { top: listRef.current.scrollTop, replies: finishedReplies } : null
    flushSync(() => setSeenReplies(loaded ? finishedReplies : Infinity))
  }

  // The list mounts at its end, where a reply that came in meanwhile is. With
  // no such reply, it goes back to where the person was reading.
  function open(): void {
    flushSync(() => setSeenReplies(null))
    const reading = readingRef.current
    readingRef.current = null
    if (listRef.current && reading?.replies === finishedReplies) listRef.current.scrollTop = reading.top
  }

  return {
    listRef,
    // The window in the report has no minimize control, so it is never minimized.
    minimized: !narrow && seenReplies !== null,
    newReply: seenReplies !== null && finishedReplies > seenReplies,
    minimize,
    open,
  }
}
