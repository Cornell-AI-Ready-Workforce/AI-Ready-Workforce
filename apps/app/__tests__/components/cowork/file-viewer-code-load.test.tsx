/**
 * The open-file viewer loads on demand. While its code loads for a file the
 * workspace already holds, no "Opening file…" status shows: that status means
 * a detail read is running (the e2e file-open walk asserts the same).
 */

import { describe, expect, it, vi } from "vitest"
import { fireEvent, screen } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { polledPlanApi } from "@/__tests__/components/cowork/polled-plan-fixture"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

const empty = buildCoworkSnapshot("empty")

describe("Cowork Workspace — viewer code load", () => {
  it("shows no Opening file status while the viewer code loads for a polled file", async () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={polledPlanApi()} />)

    let openingSeen = false
    const observer = new MutationObserver(() => {
      if (screen.queryByText("Opening file…")) openingSeen = true
    })
    observer.observe(document.body, { subtree: true, childList: true, characterData: true })

    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))
    expect(screen.queryByText("Opening file…")).toBeNull()
    expect(await screen.findByTestId("cowork-file-viewer")).toHaveTextContent("Polled body")
    observer.disconnect()
    expect(openingSeen).toBe(false)
  })
})
