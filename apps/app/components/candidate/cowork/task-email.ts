import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import { decorateMail, PARTICIPANT_NAME } from "./profiles/email"

// The task email as the notification draws it: what a source_html_v1 email
// stores in its header[data-email] fields and its section[data-body].
export type TaskEmail = {
  sender: string
  initials: string
  time: string
  subject: string
  snippet: string
}

function fieldText(header: Element, name: string): string {
  const field = Array.from(header.children).find((child) => child.getAttribute("data-field") === name)
  return (field?.textContent ?? "").replace(/\s+/g, " ").trim()
}

/**
 * The task email of a source_html_v1 source whose server profile is email, or
 * null for any other source: the notification then does not show. Parsing
 * builds an inert document: nothing in it runs or loads. The initials come
 * from decorateMail, so they match the avatar the viewer draws. The sender is
 * the name part of the From line; the time is the clock time of the Date line
 * when it has one, else the whole line.
 */
export function readTaskEmail(artifact: CandidateWorkspaceArtifact | undefined): TaskEmail | null {
  const revision = artifact?.latest_revision
  if (!revision || artifact.format !== "source_html_v1" || artifact.profile !== "email") return null
  if (typeof revision.content !== "string") return null
  const doc = new DOMParser().parseFromString(revision.content, "text/html")
  const header = doc.querySelector("header[data-email]")
  if (!header) return null
  const from = fieldText(header, "from")
  const subject = fieldText(header, "subject")
  if (!from || !subject) return null
  decorateMail(header, null, PARTICIPANT_NAME, null)
  const date = fieldText(header, "date")
  return {
    sender: from.replace(/\s*<[^<>]*>$/, "") || from,
    initials: header.querySelector('[data-aiw-render="avatar"]')?.getAttribute("data-aiw-text") ?? "",
    time: /\d{1,2}:\d{2}(?:\s?[AP]M)?/i.exec(date)?.[0] ?? date,
    subject,
    snippet: (doc.querySelector("section[data-body]")?.textContent ?? "").replace(/\s+/g, " ").trim(),
  }
}
