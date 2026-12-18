import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import TryoutUnavailablePage, { metadata } from "@/app/tryout/unavailable/page"

describe("open entry unavailable page", () => {
  it.each([
    ["scenario_unavailable", "This scenario is not available"],
    ["missing_fields", "Invalid assessment link"],
    ["toString", "Connection failed"],
    [undefined, "Connection failed"],
  ])("renders only the heading for %s", async (reason, heading) => {
    const page = TryoutUnavailablePage({ searchParams: Promise.resolve({ reason }) })
    const notice = page.props.children
    render(await notice.type(notice.props))

    expect(screen.getByRole("heading", { level: 1, name: heading })).toBeInTheDocument()
    expect(screen.getByRole("main")).toHaveTextContent(heading)
    expect(screen.getByRole("main").textContent).toBe(heading)
    expect(screen.queryByRole("button")).not.toBeInTheDocument()
    expect(screen.queryByRole("link")).not.toBeInTheDocument()
    expect(metadata.title).toBe("AI Fluency Assessment")
  })
})
