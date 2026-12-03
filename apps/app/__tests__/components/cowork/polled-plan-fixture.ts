import { vi } from "vitest"

import { buildCoworkApi } from "@/__tests__/factories/cowork-workspace"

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

/** A workspace API whose file list holds plan.md with the body "Polled body". */
export function polledPlanApi() {
  return buildCoworkApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [plan] }),
    // Never settles: the polled copy is what the viewer shows.
    getWorkspaceArtifact: vi.fn(() => new Promise<never>(() => {})),
    listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [revision] }),
  })
}
