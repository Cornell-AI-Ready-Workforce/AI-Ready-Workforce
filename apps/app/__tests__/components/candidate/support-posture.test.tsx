/** Support-posture coverage for the desktop-only viewport gate. */

import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"

import { ViewportGate } from "@/components/candidate/viewport-gate"

afterEach(cleanup)

describe("ViewportGate", () => {
  it("pins the responsive workspace gate and shows the branded fallback", () => {
    render(
      <ViewportGate>
        <button>enter workspace</button>
      </ViewportGate>,
    )

    // The branded gate is shown and reachable below md.
    expect(screen.getByRole("heading", { name: "This window is too narrow. Make it wider, or open this page on a laptop or desktop." })).toBeVisible()
    expect(screen.queryByText("Open this link again on a larger screen.")).not.toBeInTheDocument()

    // jsdom applies neither Tailwind CSS nor media queries, so it cannot assert
    // the actual display cascade. A cascade-level assertion requires a real
    // browser. Pin the contract that prevents Tailwind v4's !important
    // `[hidden]` preflight rule from defeating `md:block`.
    const gatedContent = screen.getByTestId("viewport-gated-content")
    expect(gatedContent).not.toHaveAttribute("hidden")
    expect(gatedContent).toHaveClass("hidden", "md:block")
  })
})
