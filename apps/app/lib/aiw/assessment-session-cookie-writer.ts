import "server-only"

import { cookies } from "next/headers"

import { ASSESSMENT_SESSION_COOKIE_CAP, assessmentSessionCookieNames, AssessmentSessionExpiryError, sessionTokenMaxAgeSeconds } from "@/lib/aiw/assessment-session-cookies"
import { generateCsrfToken } from "@/lib/aiw/csrf"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import type { AuthenticatedAssessmentLaunchResponse } from "@/lib/aiw/types"

interface AssessmentSessionCookieWriter {
  set(
    name: string,
    value: string,
    options: {
      httpOnly: boolean
      secure: boolean
      sameSite: "lax"
      path: string
      maxAge: number
    },
  ): unknown
}

export async function setAssessmentSessionCookies(
  writer: AssessmentSessionCookieWriter,
  launch: Pick<AuthenticatedAssessmentLaunchResponse,
    "session_id" | "access_token" | "candidate_id" | "organization_id" | "organization_slug" | "expires_at"
  >,
): Promise<void> {
  const maxAge = sessionTokenMaxAgeSeconds(launch.expires_at)
  if (maxAge === null) {
    throw new AssessmentSessionExpiryError()
  }
  const cookieOptions = {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax" as const,
    path: "/",
    maxAge,
  }
  const expiryPrefix = assessmentSessionCookieNames("").expiresAt
  const otherSessions = (await cookies()).getAll()
    .filter((cookie) => cookie.name.startsWith(expiryPrefix))
    .map((cookie) => ({ sessionId: cookie.name.slice(expiryPrefix.length), expiresAt: Date.parse(cookie.value) }))
    .filter((session) => session.sessionId !== launch.session_id)
    .sort((left, right) => left.expiresAt - right.expiresAt)
  const evictionCount = Math.max(0, otherSessions.length + 1 - ASSESSMENT_SESSION_COOKIE_CAP)
  for (const session of otherSessions.slice(0, evictionCount)) {
    const names = assessmentSessionCookieNames(session.sessionId)
    for (const name of Object.values(names)) {
      writer.set(name, "", { ...cookieOptions, maxAge: 0, httpOnly: name !== names.csrf })
    }
  }
  const names = assessmentSessionCookieNames(launch.session_id)
  writer.set(names.token, launch.access_token, cookieOptions)
  writer.set(names.sessionId, launch.session_id, cookieOptions)
  writer.set(
    names.signature,
    signSessionBinding(launch.session_id),
    cookieOptions,
  )
  writer.set(names.candidateId, launch.candidate_id, cookieOptions)
  writer.set(
    names.organizationId,
    launch.organization_id,
    cookieOptions,
  )
  writer.set(
    names.orgSlug,
    launch.organization_slug ?? "",
    cookieOptions,
  )
  // This unsigned cookie determines eviction order; the backend JWT exp
  // remains authoritative for session access.
  writer.set(
    names.expiresAt,
    launch.expires_at,
    cookieOptions,
  )
  writer.set(names.csrf, generateCsrfToken(), {
    ...cookieOptions,
    httpOnly: false,
  })
}
