// File profiles (L601; architecture/workspace-formats.md § Frontend registry): the
// server names a file's profile, and the app draws each profile from one
// platform stylesheet in every mount: a source frame, an output's shadow root,
// and a document_v1 file or a workbook under its profile root
// (profile-root.tsx). Deck keeps its frozen stylesheet (H9).

import type { WorkspaceProfile } from "@/lib/aiw/workspace-artifact-types"

import { DOCUMENT_CSS } from "./document"
import { MAIL_CSS } from "./email"
import { SPREADSHEET_CSS } from "./spreadsheet"

export { PARTICIPANT_NAME } from "./email"

const PROFILE_CSS: Partial<Record<NonNullable<WorkspaceProfile>, string>> = {
  document: DOCUMENT_CSS,
  email: MAIL_CSS,
  spreadsheet: SPREADSHEET_CSS,
}

/** The profile's platform stylesheet; empty for a profile without one, or none. */
export function profileStylesheet(profile: WorkspaceProfile): string {
  return (profile && PROFILE_CSS[profile]) ?? ""
}
