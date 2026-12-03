/**
 * Once a hover or focus prefetch has loaded the viewer code, the first file
 * open of the page shows the viewer at once. A suspended render would hold the
 * loading fallback for React's reveal throttle. Its own file: the viewer must
 * not have rendered in this module registry before the test.
 */

import { describe, expect, it, vi } from "vitest"
import { fireEvent, screen } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { polledPlanApi } from "@/__tests__/components/cowork/polled-plan-fixture"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"
import { loadFileViewerPane } from "@/components/candidate/cowork/load-file-viewer-pane"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

describe("Cowork Workspace — prefetched viewer", () => {
  it("opens the first file on the viewer with no loading fallback", async () => {
    await loadFileViewerPane()
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={polledPlanApi()}
      />,
    )
    const open = await screen.findByRole("button", { name: "Open plan.md" })

    let fallbackSeen = false
    const observer = new MutationObserver(() => {
      if (screen.queryByRole("status", { name: "Loading" })) fallbackSeen = true
    })
    observer.observe(document.body, { subtree: true, childList: true })

    fireEvent.click(open)
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Polled body")
    observer.disconnect()
    expect(fallbackSeen).toBe(false)
  })
})
