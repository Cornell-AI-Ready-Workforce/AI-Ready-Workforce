/**
 * The open-file viewer loads on demand. While its code loads for a file the
 * workspace already holds, no "Opening file…" status shows: that status means
 * a detail read is running (the e2e file-open walk asserts the same).
 */

import { describe, expect, it, vi } from "vitest"
import { fireEvent, screen } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

const empty = buildCoworkSnapshot("empty")

const revision = {
  revision_id: "rev-plan-1",
  tenant_id: "tenant-a",
  session_id: "session-1",
  artifact_id: "artifact-plan",
  parent_revision_id: null,
  revision_number: 1,
  content: "Polled body",
  content_hash: "sha256:plan-1",
  metadata: {},
  created_by_actor: "system",
  created_from_changeset_id: null,
  created_at: "2026-07-09T14:05:00Z",
}

const plan = {
  artifact_id: "artifact-plan",
  tenant_id: "tenant-a",
  session_id: "session-1",
  artifact_type: "markdown",
  title: "plan.md",
  status: "active",
  latest_revision_id: revision.revision_id,
  latest_revision: revision,
  created_by_actor: "system",
  created_at: "2026-07-09T14:00:00Z",
  updated_at: "2026-07-09T14:05:00Z",
}

describe("Cowork Workspace — viewer code load", () => {
  it("shows no Opening file status while the viewer code loads for a polled file", async () => {
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [plan] }),
      // Never settles: the polled copy is what the viewer shows.
      getWorkspaceArtifact: vi.fn(() => new Promise<never>(() => {})),
      listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [revision] }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)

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
