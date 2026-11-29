// The candidate conversation thread sticks to the newest messages, but only when
// the candidate is already reading them. Anything within this many pixels of the
// bottom counts as "at the bottom" for the scroll-on-append decision.
export const CONVERSATION_NEAR_BOTTOM_PX = 100

/**
 * Decide whether the conversation should jump to its newest content on a commit.
 * A forced sync (the candidate's own send, or a fresh mount/reload) always lands
 * on the bottom; otherwise only newly appended content follows the viewport, and
 * only when the candidate had not scrolled up to read older messages.
 */
export function resolveConversationAutoScroll({
  forced,
  grew,
  scrollTop,
  clientHeight,
  previousScrollHeight,
  nearBottomPx = CONVERSATION_NEAR_BOTTOM_PX,
}: {
  forced: boolean
  grew: boolean
  scrollTop: number
  clientHeight: number
  previousScrollHeight: number
  nearBottomPx?: number
}): boolean {
  if (forced) return true
  if (!grew) return false
  return scrollTop + clientHeight >= previousScrollHeight - nearBottomPx
}
