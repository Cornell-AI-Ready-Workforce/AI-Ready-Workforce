import { io } from "next/cache"
import { cookies } from "next/headers"
import { redirect } from "next/navigation"

import { BeginAssessment, ContinueAssessment } from "@/components/candidate/session-launch"
import { Button } from "@/components/ui/button"
import {
  assessmentSessionCookieNames,
  sessionTokenMaxAgeSeconds,
} from "@/lib/aiw/assessment-session-cookies"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { verifySessionBinding } from "@/lib/aiw/session-binding"
import { AiwApiError, type SessionRecord } from "@/lib/aiw/types"

export const instant = false

type LaunchSearchParams = Record<string, string | string[] | undefined>

function buildStartAction(sessionId: string, searchParams: LaunchSearchParams): string {
  const query = new URLSearchParams()
  Object.entries(searchParams).forEach(([key, value]) => {
    if (Array.isArray(value)) {
      value.forEach((entry) => query.append(key, entry))
    } else if (value !== undefined) {
      query.set(key, value)
    }
  })

  const serialized = query.toString()
  return `/session/${sessionId}/start${serialized ? `?${serialized}` : ""}`
}

async function authorizedAssessmentToken(
  sessionId: string,
  cookieStore: Awaited<ReturnType<typeof cookies>>,
): Promise<string | null> {
  const names = assessmentSessionCookieNames(sessionId)
  const accessToken = cookieStore.get(names.token)?.value
  const boundSessionId = cookieStore.get(names.sessionId)?.value
  const boundSignature = cookieStore.get(names.signature)?.value
  const boundCandidateId = cookieStore.get(names.candidateId)?.value
  const boundOrganizationId = cookieStore.get(names.organizationId)?.value
  const expiresAt = cookieStore.get(names.expiresAt)?.value
  await io()
  if (
    !accessToken ||
    boundSessionId !== sessionId ||
    !boundSignature ||
    !verifySessionBinding(boundSessionId, boundSignature) ||
    !boundCandidateId ||
    !boundOrganizationId ||
    !expiresAt ||
    sessionTokenMaxAgeSeconds(expiresAt) === null
  ) {
    return null
  }
  return accessToken
}

// Lifecycle/bootstrap events a fresh assessment session carries with NO candidate
// work. Mirrors the backend ASSESSMENT_PREFLIGHT_BOOTSTRAP_EVENTS plus the
// inheritance-seeded `session_started` (a fresh Attempt 2 inherits these from
// Attempt 1 at launch). Any event outside this set is candidate work in the
// current attempt, which makes re-entry a genuine resume.
const NON_ACTIVITY_EVENT_TYPES = new Set<string>([
  "candidate_preflight_acknowledged",
  "preflight_completed",
  "session_started",
  "session_timebox_started",
  "session_timebox_tour_deferred",
  "cowork_tour_terminated",
  "notice_acknowledged",
])

// The source-pack seed links deliverables on the server before the candidate arrives;
// the same event type with any other actor is the candidate changing a link.
function isCandidateWork(event: { event_type: string; payload?: Record<string, unknown> }): boolean {
  if (event.event_type === "workspace_deliverable_selection_changed") {
    return event.payload?.actor_type !== "system"
  }
  return !NON_ACTIVITY_EVENT_TYPES.has(event.event_type)
}

async function currentAttemptHasCandidateActivity(
  client: ReturnType<typeof createAiwClientFromEnv>,
  accessToken: string,
  sessionId: string,
): Promise<boolean> {
  // Page through the whole event stream, short-circuiting on the first work event.
  // Reading only page 1 would miss real activity that sits behind a full page of
  // lifecycle events, and misclassify a worked-on attempt as fresh.
  let cursor = 0
  for (;;) {
    const page = await client.listSessionEvents(accessToken, sessionId, { limit: 500, cursor })
    if (page.items.some(isCandidateWork)) {
      return true
    }
    if (page.next_cursor === null || page.next_cursor <= cursor) {
      return false
    }
    cursor = page.next_cursor
  }
}

function attemptNumberFromPolicy(policy: { attempt_index?: number }): number {
  return typeof policy.attempt_index === "number" && policy.attempt_index >= 1
    ? policy.attempt_index
    : 1
}

function MinimalLaunch({
  action,
  actionLabel,
}: {
  action: string
  actionLabel: string
}) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--color-canvas)] px-4 py-8 text-[var(--color-heading)]">
      <div className="flex w-full max-w-md flex-col gap-5 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-8 shadow-[var(--shadow-ambient)]">
        <h1 className="text-[22px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
          Candidate Workspace
        </h1>
        <form action={action} method="post">
          <Button type="submit" variant="primary" size="lg" className="w-full">
            {actionLabel}
          </Button>
        </form>
      </div>
    </main>
  )
}

// Without a readable session the page knows neither the limit nor the task
// count, so it states neither (L217).
function launchTimebox(policy: SessionRecord["policy"] | undefined) {
  const timeLimitMinutes = policy?.time_limit_minutes
  return {
    timeLimitMinutes: typeof timeLimitMinutes === "number" ? timeLimitMinutes : null,
    secondTask: policy !== undefined && policy.attempt_role !== "single",
  }
}

export default async function CandidateSessionLaunchPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>
  searchParams: Promise<LaunchSearchParams>
}) {
  const [{ id }, resolvedSearchParams, cookieStore] = await Promise.all([params, searchParams, cookies()])
  const action = buildStartAction(id, resolvedSearchParams)
  const names = assessmentSessionCookieNames(id)
  const boundSessionId = cookieStore.get(names.sessionId)?.value
  const boundSignature = cookieStore.get(names.signature)?.value
  const requestedAssessment = resolvedSearchParams.assessment === "1" ||
    (boundSessionId === id && !!boundSignature && verifySessionBinding(boundSessionId, boundSignature))
  if (!requestedAssessment) {
    return <MinimalLaunch action={action} actionLabel="Start assessment" />
  }

  const client = createAiwClientFromEnv()
  const accessToken = await authorizedAssessmentToken(id, cookieStore)
  let isGenuineResume = false
  let workspaceRedirectPath: string | null = null
  let sessionPolicy: SessionRecord["policy"] | undefined
  if (accessToken) {
    try {
      const session = await client.getSession(accessToken, id)
      sessionPolicy = session.policy
      // Resume detection keys off the CURRENT attempt's candidate activity, never the
      // bare preflight acknowledgement: a fresh Attempt 2 inherits a
      // `candidate_preflight_acknowledged` event from Attempt 1 at launch, so
      // `preflight_acknowledged` is already true before any A2 work exists. "Welcome
      // back" is only honest once the candidate has actually worked in this attempt.
      if (session.policy.preflight_acknowledged === true) {
        if (await currentAttemptHasCandidateActivity(client, accessToken, id)) {
          isGenuineResume = true
        } else {
          // Preflight acknowledged with no work yet (fresh Attempt 2, or an Attempt 1
          // acknowledged but not started): enter the current attempt's workspace. The
          // `attempt` query param reflects the current attempt (see the note in the
          // session start route for why it is not the `assessment` mode flag).
          workspaceRedirectPath = `/session/${id}?attempt=${attemptNumberFromPolicy(session.policy)}`
        }
      }
    } catch (error) {
      // Only AiwApiError 401/403 falls through to the landing page; every other error remains explicit.
      if (!(error instanceof AiwApiError) || (error.status !== 401 && error.status !== 403)) {
        throw error
      }
    }
  }
  if (isGenuineResume) {
    return <ContinueAssessment action={action} />
  }
  const { timeLimitMinutes, secondTask } = launchTimebox(sessionPolicy)
  // redirect() throws NEXT_REDIRECT, so it must run outside the try/catch above.
  if (workspaceRedirectPath) {
    redirect(workspaceRedirectPath)
  }

  return <BeginAssessment action={action} timeLimitMinutes={timeLimitMinutes} secondTask={secondTask} />
}
