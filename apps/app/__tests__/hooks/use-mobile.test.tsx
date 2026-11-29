import { act, renderHook } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { useIsMobile } from "@/hooks/use-mobile"

describe("useIsMobile", () => {
  const originalMatchMedia = window.matchMedia
  let matches = false
  let listener: (() => void) | null = null

  beforeEach(() => {
    matches = false
    listener = null
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn((query: string) => ({
        matches,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn((type: string, callback: () => void) => {
          if (type === "change") listener = callback
        }),
        removeEventListener: vi.fn((type: string, callback: () => void) => {
          if (type === "change" && listener === callback) listener = null
        }),
        dispatchEvent: vi.fn(() => false),
      })),
    })
  })

  afterEach(() => {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: originalMatchMedia,
    })
    vi.restoreAllMocks()
  })

  it("reads the current mobile media-query state", () => {
    const { result } = renderHook(() => useIsMobile())

    expect(window.matchMedia).toHaveBeenCalledWith("(max-width: 767px)")
    expect(result.current).toBe(false)
  })

  it("updates when the mobile media query changes", () => {
    const { result } = renderHook(() => useIsMobile())

    act(() => {
      matches = true
      listener?.()
    })

    expect(result.current).toBe(true)
  })
})
