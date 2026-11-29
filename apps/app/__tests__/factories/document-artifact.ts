import type { CandidateWorkspaceArtifact, CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"

import { served } from "./server-format"

// The document_v1 Output the workspace document tests open (split from
// workspace-document.test.tsx at its size limit).
export function documentArtifact(
  content: CandidateWorkspaceDocumentV1,
  overrides: Partial<CandidateWorkspaceArtifact> = {},
): CandidateWorkspaceArtifact {
  const revisionNumber = overrides.latest_revision?.revision_number ?? 1
  return served({
    artifact_id: "artifact-plan",
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: "document",
    title: "working-session-plan.document",
    status: "active",
    latest_revision_id: `revision-${revisionNumber}`,
    latest_revision: {
      revision_id: `revision-${revisionNumber}`,
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: "artifact-plan",
      parent_revision_id: revisionNumber === 1 ? null : `revision-${revisionNumber - 1}`,
      revision_number: revisionNumber,
      content,
      content_hash: `hash-${revisionNumber}`,
      metadata: { path: "outputs/working-session-plan.document" },
      created_by_actor: revisionNumber === 1 ? "system" : "assistant",
      creation_reason: revisionNumber === 1 ? "system_seed" : "changeset_apply",
      created_from_changeset_id: revisionNumber === 1 ? null : "changeset-1",
      created_at: `2026-08-28T0${revisionNumber}:00:00Z`,
      ...overrides.latest_revision,
    },
    created_by_actor: "system",
    created_at: "2026-08-28T01:00:00Z",
    updated_at: `2026-08-28T0${revisionNumber}:00:00Z`,
    ...overrides,
  })
}
