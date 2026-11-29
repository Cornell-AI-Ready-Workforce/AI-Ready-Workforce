import { connection } from "next/server"
import { headers } from "next/headers"
import { redirect } from "next/navigation"

import { FrontDoorNotice, REASON_COPY } from "@/components/candidate/front-door-notice"
import { isSafeRelativePath, mapApiError, type FrontDoorReason } from "@/lib/aiw/front-door"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { AiwApiError } from "@/lib/aiw/types"

// External-panel front door (root `/`). A study participant finishes the
// Qualtrics survey and is redirected here with three pseudonymous CloudResearch
// Connect ids. We exchange them server-side for a resumable launch and redirect
// into the assessment. Every failure lands on an explicit, terse, branded state
// — never a silent redirect elsewhere, and never the ids in copy or the log.
function firstParam(value: string | string[] | undefined): string {
  return (typeof value === "string" ? value : "").trim()
}

export default async function StudyFrontDoorEntry({
  searchParams,
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>
}) {
  await connection()

  const params = searchParams ? await searchParams : {}
  const participantId = firstParam(params.participantId)
  const assignmentId = firstParam(params.assignmentId)
  const projectId = firstParam(params.projectId)

  let startUrl: string | null = null
  let reason: FrontDoorReason | null = null
  let linkExpired = false

  if (!participantId || !assignmentId || !projectId) {
    reason = "missing_fields"
  } else {
    try {
      const headerStore = await headers()
      const orgSlug = headerStore.get("x-aiw-org-slug")
      const client = createAiwClientFromEnv()
      const result = await client.studyEntry(
        { participantId, assignmentId, projectId, ...(orgSlug ? { orgSlug } : {}) },
        forwardedClientIp(headerStore),
      )
      if (isSafeRelativePath(result.start_url)) {
        startUrl = result.start_url
      } else {
        reason = "unavailable"
        // The ids are pseudonymous participant identifiers — never log them.
        console.error("[study-entry] refused a non-relative start_url from the backend")
      }
    } catch (error) {
      if (error instanceof AiwApiError && error.status === 410) {
        linkExpired = true
      } else {
        reason = mapApiError(error)
        console.error("[study-entry] launch failed", {
          reason,
          status: error instanceof AiwApiError ? error.status : null,
          errorCode: error instanceof AiwApiError ? error.errorCode : null,
          requestId: error instanceof AiwApiError ? error.requestId : null,
        })
      }
    }
  }

  // redirect() throws NEXT_REDIRECT, so it must run outside the try/catch above.
  if (linkExpired) {
    redirect("/link-unavailable?reason=expired")
  }
  if (startUrl) {
    redirect(startUrl)
  }

  const copy = REASON_COPY[reason ?? "unavailable"]
  return (
    <FrontDoorNotice heading={copy.heading} />
  )
}
