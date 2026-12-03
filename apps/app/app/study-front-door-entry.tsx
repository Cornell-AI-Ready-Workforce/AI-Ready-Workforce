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

type StudyEntryIds = { participantId: string; assignmentId: string; projectId: string }

// Where the participant goes: into the assessment, to the expired-link page,
// or to a branded notice.
type StudyEntryOutcome =
  | { kind: "start"; startUrl: string }
  | { kind: "expired" }
  | { kind: "notice"; reason: FrontDoorReason }

function firstParam(value: string | string[] | undefined): string {
  return (typeof value === "string" ? value : "").trim()
}

// The three Connect ids, or null when one is missing or blank.
function studyEntryIds(params: Record<string, string | string[] | undefined>): StudyEntryIds | null {
  const ids = {
    participantId: firstParam(params.participantId),
    assignmentId: firstParam(params.assignmentId),
    projectId: firstParam(params.projectId),
  }
  return ids.participantId && ids.assignmentId && ids.projectId ? ids : null
}

// The server-side exchange of the ids for a launch. It does not redirect:
// redirect() throws NEXT_REDIRECT, so it must run outside this try/catch.
async function exchangeStudyEntry(ids: StudyEntryIds): Promise<StudyEntryOutcome> {
  try {
    const headerStore = await headers()
    const orgSlug = headerStore.get("x-aiw-org-slug")
    const client = createAiwClientFromEnv()
    const result = await client.studyEntry(
      { ...ids, ...(orgSlug ? { orgSlug } : {}) },
      forwardedClientIp(headerStore),
    )
    if (isSafeRelativePath(result.start_url)) return { kind: "start", startUrl: result.start_url }
    // The ids are pseudonymous participant identifiers — never log them.
    console.error("[study-entry] refused a non-relative start_url from the backend")
    return { kind: "notice", reason: "unavailable" }
  } catch (error) {
    if (error instanceof AiwApiError && error.status === 410) return { kind: "expired" }
    const reason = mapApiError(error)
    console.error("[study-entry] launch failed", {
      reason,
      status: error instanceof AiwApiError ? error.status : null,
      errorCode: error instanceof AiwApiError ? error.errorCode : null,
      requestId: error instanceof AiwApiError ? error.requestId : null,
    })
    return { kind: "notice", reason }
  }
}

export default async function StudyFrontDoorEntry({
  searchParams,
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>
}) {
  await connection()

  const ids = studyEntryIds(searchParams ? await searchParams : {})
  const outcome: StudyEntryOutcome = ids ? await exchangeStudyEntry(ids) : { kind: "notice", reason: "missing_fields" }

  if (outcome.kind === "notice") {
    return <FrontDoorNotice heading={REASON_COPY[outcome.reason].heading} />
  }
  redirect(outcome.kind === "expired" ? "/link-unavailable?reason=expired" : outcome.startUrl)
}
