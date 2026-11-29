/**
 * Submitted-session terminal guard (ADR 0014 worklist item 3 / F-2): reopening a
 * submitted or scored Cowork Workspace session must render a terminal state with
 * a link to feedback, never a live Submit button (which would re-submit / 409).
 *
 * The guard is `liveSnapshot.task.status === "in_progress"` → live Submit, every
 * other status → terminal footer. `CoworkTaskStatus` is a closed three-member
 * union (`in_progress | in_review | complete`), so the matrix below is
 * exhaustive over the real contract: `in_progress` is the only non-terminal
 * state; `in_review` (the mapped "submitted" state) and `complete` (scored /
 * finished) are terminal.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, screen, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"
import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import type { CoworkTaskStatus, CoworkWorkspaceSnapshot } from "@/lib/aiw/cowork-workspace"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(cleanup)

// The guard reads only `task.status`; override it on the canonical mid-run
// snapshot so each case differs by exactly the status under test.
function snapshotWithStatus(status: CoworkTaskStatus): CoworkWorkspaceSnapshot {
  const base = buildCoworkSnapshot("active")
  return { ...base, task: { ...base.task, status } }
}

function workspaceApiWithMutationSurfaces() {
  const base = buildCoworkSnapshot("active")
  return buildCoworkApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({
      items: [{
        artifact_id: "artifact-ranking",
        tenant_id: "tenant-a",
        session_id: "session-1",
        artifact_type: "csv",
        title: "ad-set-ranking.csv",
        status: "active",
        latest_revision_id: "revision-1",
        latest_revision: null,
        created_by_actor: "candidate",
        created_at: "2026-07-05T10:00:00Z",
        updated_at: "2026-07-05T10:00:00Z",
      }],
    }),
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: 10,
      timebox_deadline_at: null,
      deliverables: base.task.deliverables.map((deliverable, index) => ({
        key: deliverable.key,
        label: deliverable.label,
        selected_artifact_id: index === 0 ? "artifact-ranking" : null,
        selected_artifact_title: index === 0 ? "ad-set-ranking.csv" : null,
        eligible_artifact_ids: index === 0 ? ["artifact-ranking"] : [],
        linked_elsewhere: [],
      })),
    }),
    getWorkspaceConversation: vi.fn().mockResolvedValue({
      active_turn: null,
      items: [{
        kind: "change_set",
        stream_position: 1,
        occurred_at: "2026-07-05T10:01:00Z",
        request_message_id: "message-1",
        display_state: "applied",
        chat_opened_at: null,
        changeset: {
          changeset_id: "changeset-1",
          tenant_id: "tenant-a",
          session_id: "session-1",
          status: "applied",
          summary: "Revise the ranked output",
          rationale: "Clarify the ranking.",
          operations: [{
            operation_type: "update_artifact",
            target_artifact_id: "artifact-ranking",
            target_artifact_type: "csv",
            base_revision_id: "revision-1",
            operation_payload: {},
            before_preview: "before",
            after_preview: "after",
            summary: "Revise the ranked output",
          }],
          created_by_actor: "ai_assistant",
          supersedes_changeset_id: null,
          apply_error_code: null,
          created_at: "2026-07-05T10:01:00Z",
          decided_at: "2026-07-05T10:01:00Z",
          applied_at: "2026-07-05T10:01:00Z",
        },
        changed_artifacts: [{ artifact_id: "artifact-ranking", path: "outputs/ad-set-ranking.csv", created: false }],
      }],
    }),
    selectWorkspaceDeliverable: vi.fn(),
  })
}

describe("Cowork Workspace — submitted-session terminal guard", () => {
  it("shows the live Submit control while the session is in progress", () => {
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={snapshotWithStatus("in_progress")}
        sessionId="session-1"
        api={workspaceApiWithMutationSurfaces()}
        onSubmit={vi.fn()}
      />,
    )

    expect(screen.getByRole("button", { name: /^submit$/i })).toBeInTheDocument()
    expect(screen.queryByText("Submitted — your work can't be changed.")).toBeNull()
    expect(screen.queryByRole("link", { name: /view your feedback/i })).toBeNull()
  })

  // Exhaustive over the terminal members of CoworkTaskStatus: a reopened session
  // in any non-in_progress status must render the terminal footer (feedback link,
  // no live Submit).
  it.each<[CoworkTaskStatus]>([["in_review"], ["complete"]])(
    "renders a terminal feedback link instead of the Submit button when status is %s",
    async (status) => {
      render(
        <CoworkWorkspace
          feedbackCondition="ai_feedback"
          snapshot={snapshotWithStatus(status)}
          sessionId="session-1"
          api={workspaceApiWithMutationSurfaces()}
          onSubmit={vi.fn()}
        />,
      )

      expect(screen.queryByRole("button", { name: /^submit$/i })).toBeNull()
      expect(screen.getByText("Submitted — your work can't be changed.")).toBeInTheDocument()
      expect(screen.queryByText(/feedback opens on its own page/i)).toBeNull()
      expect(screen.getByRole("link", { name: /view your feedback/i })).toHaveAttribute(
        "href",
        "/session/session-1/feedback",
      )
      expect(await screen.findByText("Spreadsheet · Updated")).toBeInTheDocument()
      expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
      expect(screen.queryByRole("button", { name: "Request change" })).toBeNull()
      expect(screen.queryByRole("button", { name: /^chat$/i })).toBeNull()
      expect(screen.queryByRole("checkbox", {
        name: "Select ad-set-ranking.csv for Ranked ad-set table — ROAS, CPA, spend share",
      })).toBeNull()
      const rail = screen.getByRole("complementary", { name: "Files & activity" })
      expect(within(rail).getByRole("button", { name: "Open ad-set-ranking.csv" })).toBeInTheDocument()
      const card = screen.getByRole("article", { name: "Changes" })
      expect(await within(card).findByRole("button", { name: "Open ad-set-ranking.csv" })).toBeInTheDocument()
    },
  )
})
