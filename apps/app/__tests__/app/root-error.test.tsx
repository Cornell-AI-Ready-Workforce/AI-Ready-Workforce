import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import RootError from "@/app/error"

describe("root error boundary", () => {
  it("shows a sanitized retry action", () => {
    const retry = vi.fn()
    render(<RootError error={new Error("private upstream detail")} retry={retry} />)

    expect(screen.getByRole("alert")).toHaveTextContent("Service temporarily unavailable")
    expect(screen.queryByText("private upstream detail")).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Try again" }))
    expect(retry).toHaveBeenCalledOnce()
  })
})
