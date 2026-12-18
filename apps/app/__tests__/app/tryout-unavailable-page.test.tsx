import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

const { mockNextLink } = vi.hoisted(() => ({ mockNextLink: vi.fn(() => null) }))
vi.mock("next/link", () => ({ default: mockNextLink }))

import TryoutUnavailablePage, { metadata } from "@/app/tryout/unavailable/page"

async function renderNotice(reason: string | undefined) {
  const page = TryoutUnavailablePage({ searchParams: Promise.resolve({ reason }) })
  const notice = page.props.children
  render(await notice.type(notice.props))
}

describe("open entry unavailable page", () => {
  it.each([
    ["missing_fields", "Invalid assessment link"],
    ["toString", "Connection failed"],
    [undefined, "Connection failed"],
  ])("renders only the heading for %s", async (reason, heading) => {
    await renderNotice(reason)

    expect(screen.getByRole("heading", { level: 1, name: heading })).toBeInTheDocument()
    expect(screen.getByRole("main")).toHaveTextContent(heading)
    expect(screen.getByRole("main").textContent).toBe(heading)
    expect(screen.queryByRole("button")).not.toBeInTheDocument()
    expect(screen.queryByRole("link")).not.toBeInTheDocument()
    expect(metadata.title).toBe("AI Fluency Assessment")
  })

  // The shared host sends an unknown or unset scenario key here; /tryout is its library.
  it("adds one link back to the scenario library under the heading for scenario_unavailable", async () => {
    await renderNotice("scenario_unavailable")

    const heading = screen.getByRole("heading", { level: 1, name: "This scenario is not available" })
    const link = screen.getByRole("link", { name: "See all scenarios" })
    expect(screen.getAllByRole("link")).toHaveLength(1)
    expect(link).toHaveAttribute("href", "/tryout")
    expect(heading.compareDocumentPosition(link)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(screen.getByRole("main").textContent).toBe("This scenario is not availableSee all scenarios")
    expect(screen.queryByRole("button")).not.toBeInTheDocument()
  })

  // On an organization host /tryout creates a participant on GET, so the link
  // must be a plain anchor that Next never prefetches.
  it("renders the library link as a plain anchor, not a prefetching Next link", async () => {
    mockNextLink.mockClear()
    await renderNotice("scenario_unavailable")

    const link = screen.getByRole("link", { name: "See all scenarios" })
    expect(mockNextLink).not.toHaveBeenCalled()
    expect(link.tagName).toBe("A")
    expect(link).toHaveAttribute("href", "/tryout")
    expect(link.getAttributeNames().sort()).toEqual(["class", "href"])
  })
})
