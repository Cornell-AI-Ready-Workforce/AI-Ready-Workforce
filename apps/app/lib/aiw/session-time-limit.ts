import "server-only"

import { cookies } from "next/headers"

import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { isTransientReadError } from "@/lib/aiw/score-wait-read"
import { AiwApiError, type SessionRecord } from "@/lib/aiw/types"

// No token, 401, or 403 gives null. Every other error stays explicit.
export async function readParticipantSession(sessionId: string) {
  const cookieStore = await cookies()
  const accessToken = cookieStore.get(assessmentSessionCookieNames(sessionId).token)?.value
  if (!accessToken) return null
  try {
    return await createAiwClientFromEnv().getSession(accessToken, sessionId)
  } catch (error) {
    if (error instanceof AiwApiError && (error.status === 401 || error.status === 403)) return null
    throw error
  }
}

// A transient wait read leaves the slug unknown so the view can keep the last known slug.
export async function readWaitScenarioSlug(sessionId: string): Promise<string | null | undefined> {
  try {
    const session = await readParticipantSession(sessionId)
    return session?.scenario_slug ?? null
  } catch (error) {
    if (isTransientReadError(error)) return undefined
    throw error
  }
}

// L217: the Task 2 hand-off uses the current session's time limit.
export function sessionTimeLimitMinutes(session: SessionRecord | null): number | null {
  const minutes = session?.policy.time_limit_minutes
  return typeof minutes === "number" ? minutes : null
}
