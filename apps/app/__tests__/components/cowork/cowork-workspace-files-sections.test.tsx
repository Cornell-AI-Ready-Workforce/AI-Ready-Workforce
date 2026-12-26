import { afterEach, expect, it, vi } from "vitest"
import { cleanup, fireEvent, screen, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkApi, buildCoworkSnapshot, served } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

const panel = vi.hoisted(() => ({
  collapse: vi.fn(),
  expand: vi.fn(),
  getSize: vi.fn(() => ({ asPercentage: 22, inPixels: 316 })),
  isCollapsed: vi.fn(() => false),
  resize: vi.fn(),
}))
vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))
vi.mock("react-resizable-panels", () => ({ usePanelRef: () => ({ current: panel }) }))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const railFile = (
  artifactId: string,
  title: string,
  status: string,
  path: string,
  fromChangeSet: string | null = null,
): CandidateWorkspaceArtifact => served({
  artifact_id: artifactId,
  tenant_id: "tenant-a",
  session_id: "session-1",
  artifact_type: title.split(".").at(-1) ?? "file",
  title,
  status,
  latest_revision_id: `${artifactId}-revision`,
  latest_revision: {
    revision_id: `${artifactId}-revision`,
    tenant_id: "tenant-a",
    session_id: "session-1",
    artifact_id: artifactId,
    parent_revision_id: null,
    revision_number: 3,
    content: `Contents of ${title}`,
    content_hash: "hash",
    metadata: { path, content_mode: "full" },
    created_by_actor: fromChangeSet ? "ai_assistant" : "candidate",
    created_from_changeset_id: fromChangeSet,
    created_at: "2026-07-29T17:02:00Z",
  },
  created_by_actor: "candidate",
  created_at: "2026-07-29T16:00:00Z",
  updated_at: "2026-07-29T17:02:00Z",
})

it("flattens the implicit source root while keeping real subfolders and unknown statuses", async () => {
  const artifacts = [
    railFile("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt", "cs-1"),
    railFile("artifact-evidence", "chart.png", "generated_evidence", "outputs/chart.png"),
    railFile("artifact-source", "routing.md", "source", "sources/ops/routing.md"),
    railFile("artifact-read-only", "policy.md", "read_only", "sources/policy.md"),
    railFile("artifact-generated", "legacy.txt", "generated", "legacy.txt"),
    railFile("artifact-unknown", "mystery.bin", "archived", "mystery.bin"),
  ]
  const api = buildCoworkApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: artifacts }),
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: null,
      timebox_deadline_at: null,
      deliverables: buildCoworkSnapshot("empty").task.deliverables.map((deliverable, index) => ({
        key: deliverable.key,
        label: deliverable.label,
        selected_artifact_id: null,
        selected_artifact_title: null,
        eligible_artifact_ids: index === 0 ? ["artifact-evidence"] : [],
        linked_elsewhere: [],
      })),
    }),
  })
  render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

  expect(screen.getByTestId("resizable-panel-task")).toHaveAttribute("data-default-size", "18%")
  expect(screen.getByTestId("resizable-panel-conversation")).toHaveAttribute("data-default-size", "60%")
  expect(screen.getByTestId("resizable-panel-files")).toHaveAttribute("data-default-size", "22%")
  expect(screen.getByLabelText("Resize task and conversation")).toBeInTheDocument()
  expect(screen.getByLabelText("Resize conversation and files")).toBeInTheDocument()
  const rail = screen.getByRole("complementary", { name: "Files & activity" })
  expect(await within(rail).findByText("kickoff.txt")).toBeInTheDocument()
  expect(within(rail).getByText("Outputs")).toBeInTheDocument()
  expect(within(rail).getByText("Sources")).toBeInTheDocument()
  expect(within(rail).getByText("Unclassified files")).toBeInTheDocument()
  expect(within(rail).queryByText("AI-assisted")).toBeNull()
  const outputs = within(rail).getByText("Outputs").closest("section") as HTMLElement
  const sources = within(rail).getByText("Sources").closest("section") as HTMLElement
  const unclassified = within(rail).getByText("Unclassified files").closest("section") as HTMLElement
  expect(within(outputs).getByRole("button", { name: /open kickoff\.txt/i })).toBeInTheDocument()
  expect(within(outputs).getByRole("button", { name: /open chart\.png/i })).toBeInTheDocument()
  expect(within(outputs).queryByRole("button", { name: /outputs folder/i })).toBeNull()
  expect(within(outputs).queryByRole("checkbox", {
    name: /select chart\.png for ranked ad-set table/i,
  })).toBeNull()
  expect(within(outputs).queryByRole("button", { name: /open legacy\.txt/i })).toBeNull()
  expect(within(sources).getByRole("button", { name: /open policy\.md/i })).toBeInTheDocument()
  expect(within(sources).queryByRole("button", { name: /sources folder/i })).toBeNull()
  expect(within(sources).queryByText(/Revision \d+/)).toBeNull()
  // Any clock time, so the check holds in every local time zone.
  expect(within(sources).queryByText(/\d:\d{2}\s[AP]M/)).toBeNull()
  expect(within(sources).getByRole("button", { name: /open routing\.md/i })).toBeInTheDocument()
  fireEvent.click(within(sources).getByRole("button", { name: /ops folder/i }))
  expect(within(sources).queryByRole("button", { name: /open routing\.md/i })).toBeNull()
  fireEvent.click(within(sources).getByRole("button", { name: /ops folder/i }))
  expect(within(sources).getByRole("button", { name: /open routing\.md/i })).toBeInTheDocument()
  expect(within(unclassified).getByRole("button", { name: /open legacy\.txt/i })).toBeInTheDocument()
  expect(within(unclassified).getByRole("button", { name: /open mystery\.bin/i })).toBeInTheDocument()
})

it("marks the open file in the list until it closes, and Files reopens at its size beside a document (L787)", async () => {
  const source = railFile("artifact-source", "routing.md", "source", "sources/routing.md")
  const api = buildCoworkApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [source, railFile("artifact-other", "policy.md", "source", "sources/policy.md")] }),
    getWorkspaceArtifact: vi.fn().mockResolvedValue(source),
  })
  render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)
  const row = await screen.findByRole("button", { name: "Open routing.md" })
  expect(row).not.toHaveAttribute("aria-current")

  fireEvent.click(row)
  // The first open in a test file loads the file pane's code.
  const close = await screen.findByRole("button", { name: "Close file" }, { timeout: 4_000 })
  expect(row).toHaveAttribute("aria-current", "true")
  expect(screen.getByRole("button", { name: "Open policy.md" })).not.toHaveAttribute("aria-current")

  fireEvent.click(screen.getByRole("button", { name: "Hide Files" }))
  panel.resize.mockClear()
  fireEvent.click(screen.getByRole("button", { name: "Files" }))
  expect(panel.resize).toHaveBeenCalledWith("17%")

  fireEvent.click(close)
  expect(screen.getByRole("button", { name: "Open routing.md" })).not.toHaveAttribute("aria-current")
})
