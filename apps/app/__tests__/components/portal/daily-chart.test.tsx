import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { DailyChart } from "@/components/portal/dashboard-overview"

describe("DailyChart", () => {
  it("renders an empty range without a curve instead of crashing", () => {
    const { container } = render(<DailyChart days={[]} />)

    expect(screen.getByRole("img", { name: "No days in range" })).toBeInTheDocument()
    expect(container.querySelector("svg path")).toBeNull()
  })
})
