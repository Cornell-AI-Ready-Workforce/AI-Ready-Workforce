import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

vi.mock("next/server", () => ({ connection: vi.fn() }))

import LinkUnavailablePage from "@/app/(candidate)/link-unavailable/page"

async function renderPage(reason: string | undefined) {
  render(await LinkUnavailablePage({ searchParams: Promise.resolve({ reason }) }))
}

describe("link unavailable page", () => {
  it("says the session couldn't be found for an unknown token", async () => {
    await renderPage("not_found")

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("This session couldn’t be found")
    expect(screen.getByText("We couldn’t open a session from this link. Contact your facilitator for a new invitation.")).toBeInTheDocument()
  })

  it("says the assessment can't start yet for a refused launch", async () => {
    await renderPage("not_ready")

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("This assessment can’t start yet")
    expect(screen.getByText("Contact your facilitator.")).toBeInTheDocument()
  })

  it.each(["constructor", "<b>Pay here</b>"])("shows the expired-link copy for the unknown reason %s and never its text", async (reason) => {
    await renderPage(reason)

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("This link has expired or been used")
    expect(document.body).not.toHaveTextContent(reason)
  })
})
