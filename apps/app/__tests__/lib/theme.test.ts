import { afterEach, describe, expect, it, vi } from "vitest"

import {
  applyThemePreference,
  readThemePreference,
  resolveTheme,
  setThemePreference,
  subscribeToThemeChanges,
  THEME_BOOTSTRAP_SCRIPT,
  THEME_STORAGE_KEY,
} from "@/lib/theme"

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
  document.documentElement.classList.remove("dark")
  document.documentElement.removeAttribute("data-theme")
  document.documentElement.style.removeProperty("color-scheme")
})

function mediaQueryList(matches: boolean) {
  const listeners = new Set<(event: MediaQueryListEvent) => void>()
  let currentMatches = matches
  return {
    get matches() {
      return currentMatches
    },
    media: "(prefers-color-scheme: dark)",
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn((_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.add(listener)
    }),
    removeEventListener: vi.fn((_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.delete(listener)
    }),
    dispatchEvent: vi.fn(),
    change(nextMatches: boolean) {
      currentMatches = nextMatches
      const event = { matches: nextMatches } as MediaQueryListEvent
      listeners.forEach((listener) => listener(event))
    },
  } as MediaQueryList & { change(nextMatches: boolean): void }
}

describe("theme preference", () => {
  it("uses a valid stored preference and otherwise follows the system", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dark")
    expect(readThemePreference()).toBe("dark")
    expect(resolveTheme(readThemePreference(), false)).toBe("dark")

    localStorage.setItem(THEME_STORAGE_KEY, "invalid")
    expect(readThemePreference()).toBe("system")
    expect(resolveTheme(readThemePreference(), true)).toBe("dark")

    localStorage.removeItem(THEME_STORAGE_KEY)
    expect(readThemePreference()).toBe("system")
    expect(resolveTheme(readThemePreference(), false)).toBe("light")
  })

  it("persists manual choices and applies the resolved root class", () => {
    const media = mediaQueryList(false)
    setThemePreference("dark", media)

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark")
    expect(document.documentElement).toHaveClass("dark")
    expect(document.documentElement).toHaveAttribute("data-theme", "dark")

    setThemePreference("system", media)
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system")
    expect(document.documentElement).not.toHaveClass("dark")
    expect(document.documentElement).toHaveAttribute("data-theme", "light")
  })

  it("reacts to system changes only while the preference is system", () => {
    const media = mediaQueryList(false)
    localStorage.setItem(THEME_STORAGE_KEY, "system")
    applyThemePreference("system", media)
    const listener = vi.fn()
    const unsubscribe = subscribeToThemeChanges(listener, media)

    media.change(true)
    expect(document.documentElement).toHaveClass("dark")
    expect(listener).toHaveBeenCalledTimes(1)

    setThemePreference("light", media)
    listener.mockClear()
    media.change(false)
    media.change(true)
    expect(document.documentElement).not.toHaveClass("dark")
    expect(listener).toHaveBeenCalledTimes(2)

    unsubscribe()
    expect(media.removeEventListener).toHaveBeenCalledOnce()
  })

  it("bootstraps the stored preference before React hydrates", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dark")
    Function(THEME_BOOTSTRAP_SCRIPT)()

    expect(document.documentElement).toHaveClass("dark")
    expect(document.documentElement).toHaveAttribute("data-theme", "dark")
  })

  it("bootstraps the system preference when no choice is stored", () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true })))
    Function(THEME_BOOTSTRAP_SCRIPT)()

    expect(document.documentElement).toHaveClass("dark")
    expect(document.documentElement).toHaveAttribute("data-theme", "dark")
  })
})
