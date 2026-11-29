import type { components } from "./api-schema"

type ApiSchemas = components["schemas"]

/** The server-resolved format of a revision (architecture/workspace-formats.md § API). */
export type WorkspaceFormat = ApiSchemas["CandidateWorkspaceArtifact"]["format"]
/** The server-resolved drawing profile of a revision, or null (L601). */
export type WorkspaceProfile = ApiSchemas["CandidateWorkspaceArtifact"]["profile"]

// Resolved by the server on every artifact and revision payload: the frontend
// never detects a format or a profile, and never computes whether the candidate
// can save.
type ServerFormatFields = {
  format: WorkspaceFormat
  profile: WorkspaceProfile
  format_editable: boolean
  read_only: boolean
}

export interface CandidateWorkspaceArtifactRevision extends ServerFormatFields {
  revision_id: string
  tenant_id: string
  session_id: string
  artifact_id: string
  parent_revision_id: string | null
  revision_number: number
  content: unknown
  content_hash: string
  metadata: Record<string, unknown>
  created_by_actor: string
  created_by_subject?: string | null
  creation_reason?: "candidate_save" | "candidate_restore" | "changeset_apply" | "system_seed" | "import"
  created_from_changeset_id: string | null
  content_purged_at?: string | null
  created_at: string
}

export interface CandidateWorkspaceArtifact extends ServerFormatFields {
  artifact_id: string
  tenant_id: string
  session_id: string
  artifact_type: string
  title: string
  status: string
  latest_revision_id: string | null
  latest_revision: CandidateWorkspaceArtifactRevision | null
  created_by_actor: string
  created_at: string
  updated_at: string
}

export interface CandidateWorkspaceArtifactListResponse {
  items: CandidateWorkspaceArtifact[]
}

export interface CandidateWorkspaceArtifactRevisionListResponse {
  items: CandidateWorkspaceArtifactRevision[]
}

// A data-id element's span, or a source_html_v1 quote (architecture/source-html-v1.md § Source context items).
export type CandidateWorkspaceContextSegment =
  | ApiSchemas["CandidateWorkspaceContextSegment"]
  | ApiSchemas["CandidateWorkspaceContextQuoteSegment"]

export interface CandidateWorkspaceContextItemCreateInput {
  context_item_id: string
  source_kind: "artifact_revision" | "assistant_message"
  source_id: string
  source_revision_id: string | null
  source_content_hash: string
  segments: CandidateWorkspaceContextSegment[]
}

export interface CandidateWorkspaceContextItem extends CandidateWorkspaceContextItemCreateInput {
  tenant_id: string
  session_id: string
  created_by_subject: string
  source_label: string
  resolved_quote: string
  created_at: string
  removed_at: string | null
  consumed_by_request_message_id: string | null
}

export interface CandidateWorkspaceContextItemListResponse {
  items: CandidateWorkspaceContextItem[]
}

// deck_transaction_v1: a deck's save, a top-level alternative to the content
// body of CandidateWorkspaceArtifactRevisionCreateInput.
export type CandidateWorkspaceDeckTransactionCreateInput = ApiSchemas["CandidateWorkspaceDeckTransactionCreate"]
export type CandidateWorkspaceDeckOperation = CandidateWorkspaceDeckTransactionCreateInput["ops"][number]

// output_transaction_v1 (architecture/output-html-v1.md § Edits).
export type CandidateWorkspaceOutputTransactionCreateInput = ApiSchemas["CandidateWorkspaceOutputTransactionCreate"]
export type CandidateWorkspaceOutputOperation = CandidateWorkspaceOutputTransactionCreateInput["ops"][number]
