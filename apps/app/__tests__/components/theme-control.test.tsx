import { afterEach, describe, expect, it } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

import { ThemeControl } from "@/components/theme-control"
import { THEME_STORAGE_KEY } from "@/lib/theme"

afterEach(() => {
  cleanup()
  window.localStorage.clear()
})

describe("ThemeControl — quiet sun/moon toggle", () => {
  it("renders a single icon toggle with no system option", () => {
    render(<ThemeControl />)
    // The dropdown is gone: exactly one control, no combobox, no "System" item.
    expect(screen.getByRole("button", { name: "Switch to dark theme" })).toBeInTheDocument()
    expect(screen.queryByRole("combobox")).toBeNull()
    expect(screen.queryByText("System")).toBeNull()
  })

  it("pins dark on first click from a system/light-resolved default and swaps the aria-label", () => {
    render(<ThemeControl />)
    fireEvent.click(screen.getByRole("button", { name: "Switch to dark theme" }))

    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark")
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Switch to dark theme" })).toBeNull()
  })

  it("pins light on first click when the system resolves to dark", () => {
    const originalMatchMedia = window.matchMedia
    window.matchMedia = ((query: string) =>
      ({
        matches: query.includes("dark"),
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }) as MediaQueryList) as typeof window.matchMedia
    try {
      render(<ThemeControl />)
      // Default preference stays "system"; it resolves dark, so the toggle offers light.
      fireEvent.click(screen.getByRole("button", { name: "Switch to light theme" }))
      expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light")
      expect(screen.getByRole("button", { name: "Switch to dark theme" })).toBeInTheDocument()
    } finally {
      window.matchMedia = originalMatchMedia
    }
  })

  it("keeps the cross-rotate visual contract (both icons, colour, reduced-motion)", () => {
    // Approved visual contract — golden class-presence pins so deleting an icon,
    // the quiet colour, the cross-rotation, or the reduced-motion guard fails a
    // test. The icons render sun first, moon second.
    render(<ThemeControl />)
    const button = screen.getByRole("button", { name: "Switch to dark theme" })

    const icons = button.querySelectorAll("svg")
    expect(icons).toHaveLength(2)
    const [sun, moon] = Array.from(icons, (icon) => icon.getAttribute("class") ?? "")
    for (const c of [sun, moon]) {
      // Both icons sit on the quiet control's body colour; neither is tinted.
      expect(c).toContain("text-[var(--color-body)]")
      expect(c).toContain("motion-reduce:transition-none")
    }

    // Light-resolved: sun shown, moon rotated out (exact cross-rotation pins).
    expect(sun).toContain("rotate-0 scale-100 opacity-100")
    expect(moon).toContain("rotate-90 scale-0 opacity-0")

    // Dark: the pair cross-rotates — moon shown, sun rotated out.
    fireEvent.click(button)
    const [darkSun, darkMoon] = Array.from(
      screen.getByRole("button", { name: "Switch to light theme" }).querySelectorAll("svg"),
      (icon) => icon.getAttribute("class") ?? "",
    )
    expect(darkSun).toContain("-rotate-90 scale-0 opacity-0")
    expect(darkMoon).toContain("rotate-0 scale-100 opacity-100")
  })
})
