import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { StatusBadge } from "@/components/ui/status-badge"
import {
  describeScenarioStatus,
  describeSessionStatus,
  unknownStatus,
} from "@/lib/aiw/status-display"

describe("StatusBadge", () => {

  it("renders the running tone as a live region with the named verb", () => {
    render(<StatusBadge display={describeSessionStatus("scoring")} />)
    const region = screen.getByRole("status")
    expect(region).toHaveTextContent("Scoring now…")
  })

  it("renders an unknown value honestly with a marker and disclosed raw value", () => {
    render(<StatusBadge display={unknownStatus("weird_backend_value")} />)
    expect(screen.getByText("Unknown")).toBeInTheDocument()
    expect(screen.getByTitle("Unknown status (weird_backend_value)")).toBeInTheDocument()
  })

  it("discloses the raw unknown value in the accessible name, not just the title", () => {
    render(<StatusBadge display={unknownStatus("weird_backend_value")} />)
    // Visually hidden text so assistive tech hears the raw value, not the bare
    // "? Unknown" chip.
    expect(screen.getByText("Unknown status: weird_backend_value")).toBeInTheDocument()
  })

  it("renders an optional leading icon on the static form", () => {
    render(
      <StatusBadge
        display={describeScenarioStatus("draft")}
        icon={<svg data-testid="flag-icon" />}
      />,
    )
    expect(screen.getByTestId("flag-icon")).toBeInTheDocument()
    expect(screen.getByText("Draft")).toBeInTheDocument()
  })
})
