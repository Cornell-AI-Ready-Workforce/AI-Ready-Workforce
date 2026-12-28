import { act, renderHook } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { useChatMinimize } from "@/components/candidate/feedback-chat-minimize"

// Which replies count as new while the chat is minimized (L787). The tests of
// the button, the window and the focus are in feedback-chat-minimize.test.tsx.

type Chat = Parameters<typeof useChatMinimize>[0]

function minimizedChat(chat: Chat) {
  const hook = renderHook((props: Chat) => useChatMinimize(props), { initialProps: chat })
  act(() => hook.result.current.minimize())
  return hook
}

describe("useChatMinimize", () => {
  it("marks a reply that ends after the history loaded into the minimized chat, and none of the loaded ones", () => {
    const { result, rerender } = minimizedChat({ loaded: false, finishedReplies: 0, narrow: false })
    rerender({ loaded: true, finishedReplies: 2, narrow: false })
    expect(result.current).toMatchObject({ minimized: true, newReply: false })

    rerender({ loaded: true, finishedReplies: 3, narrow: false })
    expect(result.current).toMatchObject({ minimized: true, newReply: true })
  })

  it("marks none of the loaded replies when the page was narrow for a time before the history loaded", () => {
    const { result, rerender } = minimizedChat({ loaded: false, finishedReplies: 0, narrow: false })
    rerender({ loaded: false, finishedReplies: 0, narrow: true })
    rerender({ loaded: false, finishedReplies: 0, narrow: false })
    rerender({ loaded: true, finishedReplies: 2, narrow: false })
    expect(result.current).toMatchObject({ minimized: true, newReply: false })

    rerender({ loaded: true, finishedReplies: 3, narrow: false })
    expect(result.current.newReply).toBe(true)
  })

  it("does not mark a reply that showed in the report while the page was narrow", () => {
    const { result, rerender } = minimizedChat({ loaded: true, finishedReplies: 1, narrow: false })
    rerender({ loaded: true, finishedReplies: 1, narrow: true })
    expect(result.current.minimized).toBe(false)
    rerender({ loaded: true, finishedReplies: 2, narrow: true })
    rerender({ loaded: true, finishedReplies: 2, narrow: false })
    expect(result.current).toMatchObject({ minimized: true, newReply: false })

    rerender({ loaded: true, finishedReplies: 3, narrow: false })
    expect(result.current.newReply).toBe(true)
  })
})
