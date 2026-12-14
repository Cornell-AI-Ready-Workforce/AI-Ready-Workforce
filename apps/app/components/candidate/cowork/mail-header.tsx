import { Fragment } from "react"

import type { CandidateWorkspaceDocumentBlock } from "@/lib/aiw/types"

import { decorateMail, PARTICIPANT_NAME } from "./profiles/email"
import { ProfileStyle, useProfileRoot } from "./profiles/profile-root"

export type EmailHeaderBlock = Extract<CandidateWorkspaceDocumentBlock, { block_type: "email_header" }>

type MailItem = { role: string; text: string | null } | { block: EmailHeaderBlock }

// decorateMail decides the drawn nodes (the initials, the labels, "to me"), as
// it does in a source frame and an output. It runs on a detached copy of the
// stored fields, and React renders the nodes it leaves, in its order.
function mailItems(blocks: EmailHeaderBlock[]): MailItem[] {
  const header = document.createElement("header")
  for (const block of blocks) {
    const field = document.createElement("p")
    field.setAttribute("data-field", block.attributes.field)
    field.textContent = block.text
    header.append(field)
  }
  decorateMail(header, null, PARTICIPANT_NAME, null)
  let next = 0
  return Array.from(header.children, (node) => {
    const role = node.getAttribute("data-aiw-render")
    return role ? { role, text: node.getAttribute("data-aiw-text") } : { block: blocks[next++] }
  })
}

/**
 * The email profile (L589) of an older-format email, document_v1 with
 * presentation "email" (L594). The header is the profile root: the email
 * profile's stylesheet draws it as it draws a source email and an email
 * output, from the document tokens and the session's look. field renders each
 * stored field as a p[data-field], the element the stylesheet styles. The
 * view is read-only (L697), so a To that names the participant shows as "to me".
 */
export function MailHeader({
  blocks,
  field,
}: {
  blocks: EmailHeaderBlock[]
  field: (block: EmailHeaderBlock) => React.ReactNode
}) {
  const root = useProfileRoot("email")
  return (
    <>
      <ProfileStyle profile="email" />
      <header data-email="" {...root}>
        {mailItems(blocks).map((item) => "block" in item ? (
          <Fragment key={item.block.block_id}>{field(item.block)}</Fragment>
        ) : (
          <span
            key={item.role}
            data-aiw-render={item.role}
            data-aiw-text={item.text ?? undefined}
            aria-hidden={item.role === "avatar" ? "true" : undefined}
          />
        ))}
      </header>
    </>
  )
}
