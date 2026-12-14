import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

import { PausedPage } from "@/components/candidate/cowork/paused-page"

// L743: while the timer is paused, a page of its own covers the workspace.

afterEach(cleanup)

function renderPage(props: Partial<Parameters<typeof PausedPage>[0]> = {}) {
  const onResume = vi.fn()
  render(<PausedPage remainingSeconds={2472} resuming={false} error={null} onResume={onResume} {...props} />)
  return onResume
}

describe("PausedPage", () => {
  it("shows the time left from the server and a Resume button that takes focus", () => {
    const onResume = renderPage()

    expect(screen.getByRole("dialog", { name: "Paused" })).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Paused" })).toBeInTheDocument()
    expect(screen.getByText("41:12")).toBeInTheDocument()
    expect(screen.getByText("Time left")).toBeInTheDocument()
    expect(screen.getByText("The timer is stopped. Your work is saved.")).toBeInTheDocument()
    expect(screen.getByText("AI-Ready Workforce")).toBeInTheDocument()
    const resume = screen.getByRole("button", { name: "Resume" })
    expect(resume).toHaveFocus()
    fireEvent.click(resume)
    expect(onResume).toHaveBeenCalledTimes(1)
  })

  it("writes an hour or more as minutes", () => {
    renderPage({ remainingSeconds: 4500 })

    expect(screen.getByText("75:00")).toBeInTheDocument()
  })

  it("names a running resume and takes no second click", () => {
    const onResume = renderPage({ resuming: true })

    const resume = screen.getByRole("button", { name: "Resuming…" })
    expect(resume).toBeDisabled()
    fireEvent.click(resume)
    expect(onResume).not.toHaveBeenCalled()
  })

  it("says when the timer did not resume", () => {
    renderPage({ error: "The timer did not resume. Try again." })

    expect(screen.getByRole("alert")).toHaveTextContent("The timer did not resume. Try again.")
  })

  // DESIGN.md §2: token radii, and gap rather than sibling margins.
  it("uses a token radius and spaces its parts with gap", () => {
    renderPage({ error: "The timer did not resume. Try again." })

    const page = screen.getByRole("dialog", { name: "Paused" })
    const classes = [page, ...page.querySelectorAll("*")].map((element) => element.getAttribute("class") ?? "")
    expect(classes.filter((value) => /rounded-\[(?!var\()/.test(value))).toEqual([])
    expect(classes.filter((value) => /(^|\s)-?m[trblxy]?-/.test(value))).toEqual([])
  })
})
