import { readFileSync } from "node:fs"

import { appPath } from "@/__tests__/test-paths"
import type { CandidateWorkspaceArtifact, CandidateWorkspaceArtifactRevision } from "@/lib/aiw/types"

import { served } from "./server-format"

// The deck_html_v1 Output the deck editor tests open (split from
// deck-editor.test.tsx at its size limit).
const SAMPLE = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")

export function deckArtifact(content = SAMPLE): CandidateWorkspaceArtifact {
  return served({
    artifact_id: "artifact-deck",
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: "html",
    title: "q3-workforce-plan.html",
    status: "active",
    latest_revision_id: "revision-a",
    latest_revision: {
      revision_id: "revision-a",
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: "artifact-deck",
      parent_revision_id: null,
      revision_number: 1,
      content,
      content_hash: "a".repeat(64),
      metadata: { path: "outputs/q3-workforce-plan.html", content_mode: "deck_html_v1" },
      created_by_actor: "assistant",
      created_from_changeset_id: null,
      created_at: "2026-10-11T12:00:00Z",
    },
    created_by_actor: "assistant",
    created_at: "2026-10-11T12:00:00Z",
    updated_at: "2026-10-11T12:00:00Z",
  })
}

// A later revision of the deck, and the deck with it as its latest.
export function deckRevision(id: string, number: number, content: string): CandidateWorkspaceArtifactRevision {
  return { ...deckArtifact(content).latest_revision!, revision_id: id, revision_number: number, content_hash: id.at(-1)!.repeat(64) }
}

export function deckAt(latest: CandidateWorkspaceArtifactRevision): CandidateWorkspaceArtifact {
  return { ...deckArtifact(String(latest.content)), latest_revision_id: latest.revision_id, latest_revision: latest }
}
