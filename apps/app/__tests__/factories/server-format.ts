/**
 * Test-only stand-in for the server's resolved format fields
 * (architecture/workspace-formats.md § Resolution, § API): the fixtures say
 * what the API would say about a fixture artifact, so the frontend under test
 * reads `format`, `profile`, `format_editable` and `read_only` from its payload
 * as it does in production. Mirrors `resolve_format` (apps/api/app/content/formats/
 * registry.py), each FormatSpec's `profile` and `candidate_save_shapes` (apps/api/app/repositories/
 * sql_store_domains/workspace_content.py); the session-level Save predicates
 * are the tests' `editable` props.
 */

import { readFileSync } from "node:fs"
import { resolve } from "node:path"

import { KNOWN_FILE_EXTENSIONS } from "@/components/candidate/cowork/workspace-artifact-renderer"
import type { CandidateWorkspaceArtifact, CandidateWorkspaceArtifactRevision } from "@/lib/aiw/types"
import type { WorkspaceFormat, WorkspaceProfile } from "@/lib/aiw/workspace-artifact-types"

type ServerFields = "format" | "profile" | "format_editable" | "read_only"
type RevisionInput = Omit<CandidateWorkspaceArtifactRevision, ServerFields> & Partial<Pick<CandidateWorkspaceArtifactRevision, ServerFields>>
type ArtifactInput = Omit<CandidateWorkspaceArtifact, ServerFields | "latest_revision"> &
  Partial<Pick<CandidateWorkspaceArtifact, ServerFields>> & { latest_revision: RevisionInput | null }

const MARKERS = new Set(["document_v1", "deck_html_v1", "output_html_v1", "source_html_v1"])
const DATA_FORMATS: Record<string, WorkspaceFormat> = { csv: "csv", json: "json", xlsx: "workbook", xls: "workbook", html: "html_text", htm: "html_text" }
const DIRECT_EDIT = new Set(["csv", "html", "htm", "json", "markdown", "md", "txt", "text"])
const EDITABLE_STATUSES = new Set(["active", "candidate_owned"])

type Context = { artifact_type?: string; title?: string; status?: string }

function fileName(revision: RevisionInput, context: Context): string {
  const path = typeof revision.metadata?.path === "string" && revision.metadata.path ? revision.metadata.path : context.title ?? ""
  return path.trim().replaceAll("\\", "/").split("/").at(-1)?.trim() ?? ""
}

function extension(name: string): string {
  return name.includes(".") ? (name.split(".").at(-1) ?? "").trim().toLowerCase() : ""
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null
}

export function resolvedFormat(revision: RevisionInput, context: Context = {}): WorkspaceFormat {
  const mode = revision.metadata?.content_mode
  if (typeof mode === "string" && MARKERS.has(mode)) return mode as WorkspaceFormat
  const content = revision.content
  if (content === null || content === undefined) return "purged_unknown"
  if (isObject(content) && content.schema_version === "document_v1") return "document_v1"
  if (isObject(content) && content.encoding === "base64") return "binary"
  const type = (context.artifact_type ?? "").trim().toLowerCase()
  return DATA_FORMATS[type] ?? DATA_FORMATS[extension(fileName(revision, context))] ?? "text"
}

// document_v1.py's profile: the server refuses a thread or table presentation.
const DOCUMENT_PROFILES: Record<string, WorkspaceProfile> = { document: "document", email: "email" }

// Each FormatSpec's profile (apps/api/app/content/formats/profiles.py and
// document_v1.py): the html element's data-profile for HTML files,
// presentation_type for document_v1.
function resolvedProfile(format: WorkspaceFormat, content: unknown): WorkspaceProfile {
  if (format === "deck_html_v1") return "deck"
  if (format === "workbook" || format === "csv") return "spreadsheet"
  if (format === "document_v1") return isObject(content) ? DOCUMENT_PROFILES[String(content.presentation_type)] ?? null : null
  if ((format === "output_html_v1" || format === "source_html_v1") && typeof content === "string") {
    return (/<html\b[^>]*?\sdata-profile=["']?(document|email|deck)\b/i.exec(content)?.[1] as WorkspaceProfile | undefined) ?? null
  }
  return null
}

function formatEditable(revision: RevisionInput, context: Context): boolean {
  const mode = revision.metadata?.content_mode
  if (mode === "deck_html_v1" || mode === "output_html_v1") return true
  // A source takes no save (the registry's save shapes, REGISTRY_SAVE_FORMATS).
  if (mode === "source_html_v1") return false
  // document_v1 takes no save (L697), so it falls to the not-a-string case below.
  if (typeof revision.content !== "string") return false
  const known = extension(fileName(revision, context))
  return DIRECT_EDIT.has(KNOWN_FILE_EXTENSIONS.has(known) ? known : "text")
}

/** A revision as the API returns it; latest says it is its artifact's newest one. */
export function servedRevision(revision: RevisionInput, context: Context = {}, latest = false): CandidateWorkspaceArtifactRevision {
  const editable = formatEditable(revision, context)
  const retained = revision.content !== null && revision.content !== undefined && !revision.content_purged_at
  const format = resolvedFormat(revision, context)
  return {
    ...revision,
    format,
    profile: resolvedProfile(format, revision.content),
    format_editable: editable,
    read_only: !(latest && retained && editable && EDITABLE_STATUSES.has(context.status ?? "")),
  }
}

/** An artifact as the API returns it: its own fields follow its latest revision. */
export function served(artifact: ArtifactInput): CandidateWorkspaceArtifact {
  const latest = artifact.latest_revision ? servedRevision(artifact.latest_revision, artifact, true) : null
  return {
    ...artifact,
    latest_revision: latest,
    format: latest?.format ?? "purged_unknown",
    profile: latest?.profile ?? null,
    format_editable: latest?.format_editable ?? false,
    read_only: latest?.read_only ?? true,
  }
}

function looksLikeArtifact(value: Record<string, unknown>): boolean {
  return typeof value.artifact_id === "string" && "latest_revision" in value && typeof value.artifact_type === "string"
}

function looksLikeRevision(value: Record<string, unknown>): boolean {
  return typeof value.revision_id === "string" && typeof value.revision_number === "number" && "content_hash" in value
}

/** Every artifact inside an API response, served; anything else as it is. */
export function servedDeep<T>(value: T): T {
  if (Array.isArray(value)) return value.map(servedDeep) as T
  if (!isObject(value) || value instanceof Error) return value
  if (looksLikeArtifact(value)) return served(value as unknown as ArtifactInput) as T
  // A revision on its own (History, a conflict) knows only its path; it is never the one a Save starts from.
  if (looksLikeRevision(value)) return servedRevision(value as unknown as RevisionInput) as T
  return Object.fromEntries(Object.entries(value).map(([key, entry]) => [key, servedDeep(entry)])) as T
}

const OUTPUT_TEMPLATES = resolve(__dirname, "../../../api/app/resources/output_templates")

/** A served output_html_v1 artifact holding one of the server's output templates (document.html, email.html, deck.html). */
export function outputTemplateArtifact(name: string): CandidateWorkspaceArtifact {
  const created_at = "2026-11-03T09:00:00Z"
  const revision = {
    revision_id: "revision-a", tenant_id: "tenant-a", session_id: "session-a", artifact_id: "artifact-a",
    parent_revision_id: null, revision_number: 1, content: readFileSync(resolve(OUTPUT_TEMPLATES, name), "utf8"),
    content_hash: "a".repeat(64), metadata: { path: `outputs/${name}`, content_mode: "output_html_v1" },
    created_by_actor: "system", created_from_changeset_id: null, created_at,
  }
  return served({
    artifact_id: "artifact-a", tenant_id: "tenant-a", session_id: "session-a", artifact_type: "html", title: name,
    status: "active", latest_revision_id: "revision-a", latest_revision: revision, created_by_actor: "system",
    created_at, updated_at: created_at,
  })
}
