import Image from "next/image"
import { io } from "next/cache"
import type { ReactNode } from "react"
import { cookies } from "next/headers"
import { redirect } from "next/navigation"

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

function ContinueAssessment({ action }: { action: string }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--color-canvas)] px-6 py-12 text-[var(--color-heading)]">
      {/* L609: the launch view's paper sheet, narrower for the short content. */}
      <div className="flex w-full max-w-[520px] flex-col gap-7 rounded-[var(--radius-sheet)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-8 py-10 sm:px-12 sm:py-12">
        <h1 className="text-[36px] font-medium leading-[1.2] tracking-[-0.02em] text-[var(--color-heading)]">
          Welcome back
        </h1>
        <form action={action} method="post">
          <Button type="submit" variant="primary" size="lg" className="h-12 w-full rounded-[var(--radius-box)]">
            Continue your assessment
          </Button>
        </form>
      </div>
    </main>
  )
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

// The facts box states the time limit and the second task, so the paragraph
// does not repeat them. The clock sentence shows only when the run has a time
// limit. Without a readable session the page knows neither the limit nor the
// task count, so it states neither.
function launchTimeboxCopy(policy: SessionRecord["policy"] | undefined) {
  const timeLimitMinutes = policy?.time_limit_minutes
  return {
    timeLimitMinutes: typeof timeLimitMinutes === "number" ? timeLimitMinutes : null,
    clockSentence: typeof timeLimitMinutes === "number" ? "The clock starts once you begin. " : null,
    secondTask: policy !== undefined && policy.attempt_role !== "single",
  }
}

// Key facts are bold and underlined so a participant who skims the page still
// sees them. Labels and skill names stay bold only.
function KeyFact({ children }: { children: ReactNode }) {
  return (
    <strong className="font-semibold text-[var(--color-heading)] underline decoration-1 underline-offset-3">
      {children}
    </strong>
  )
}

// The facts box is platform copy for every scenario, so no row names a scenario,
// a company or a kind of task. The Role and Two tasks text is one constant each,
// so a wording change is a one-line edit; the Time row follows the run.
const ROLE_FACT = "You play a role on a made-up team. The people and data are invented."
const TWO_TASKS_FACT = "There will be two isomorphic tasks."

function TimeFact({ timeLimitMinutes, secondTask }: { timeLimitMinutes: number; secondTask: boolean }) {
  return (
    <>
      <KeyFact>{`${timeLimitMinutes} minutes`}</KeyFact>
      {` for ${secondTask ? "each task" : "the task"}. At 0:00 your saved work will be submitted. You can `}
      <KeyFact>pause the timer</KeyFact>.
    </>
  )
}

function LaunchFact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[96px_1fr] gap-3">
      <dt className="font-semibold text-[var(--color-heading)]">{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function LaunchFacts({ timeLimitMinutes, secondTask }: { timeLimitMinutes: number | null; secondTask: boolean }) {
  return (
    <dl className="flex flex-col gap-2 rounded-[var(--radius-box)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-5 py-4 text-[17px] leading-[1.65] text-[var(--color-label)]">
      <LaunchFact label="Role">{ROLE_FACT}</LaunchFact>
      {timeLimitMinutes === null ? null : (
        <LaunchFact label="Time">
          <TimeFact timeLimitMinutes={timeLimitMinutes} secondTask={secondTask} />
        </LaunchFact>
      )}
      {secondTask ? <LaunchFact label="Two tasks">{TWO_TASKS_FACT}</LaunchFact> : null}
    </dl>
  )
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
  const { timeLimitMinutes, clockSentence, secondTask } = launchTimeboxCopy(sessionPolicy)
  // redirect() throws NEXT_REDIRECT, so it must run outside the try/catch above.
  if (workspaceRedirectPath) {
    redirect(workspaceRedirectPath)
  }

  return (
    <main className="min-h-screen bg-[var(--color-canvas)] px-6 pt-14 pb-12 text-[var(--color-heading)]">
      {/* L609: one paper sheet holds the whole column. */}
      <div className="mx-auto flex w-full max-w-[760px] flex-col gap-7 rounded-[var(--radius-sheet)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-8 py-10 sm:px-16 sm:pt-14 sm:pb-12">
        <div className="flex items-stretch gap-5">
          <Image
            src="/brand/logo.png"
            width={86}
            height={86}
            alt=""
            aria-hidden="true"
            unoptimized
            className="h-[86px] w-[86px] shrink-0 object-contain"
          />
          <h1 className="self-center text-balance text-[36px] font-medium leading-[1.2] tracking-[-0.02em] text-[var(--color-heading)]">
            Cornell AI-Ready Workforce Initiative Simulation Center
          </h1>
        </div>

        <div className="flex flex-col gap-3 text-[17px] leading-[1.65] text-[var(--color-label)]">
          <p>
            In the following simulation, you will step into a role and work through a realistic task inside a workspace that looks like a common AI tool (e.g., Claude, ChatGPT). You will receive a scenario, a set of source materials, and a deliverable or final work product to complete. Everything you need is provided here in the simulation center, so you should not consult outside sources and you do not need prior background.
          </p>
          <p>
            Carefully read the task description on the next page and use your best judgement on how to work through the task. You can read the source materials and produce the requested output directly in your workspace. You will have access to an AI assistant within the workspace which <KeyFact>you should use</KeyFact> to help you with the task.
          </p>
          <p>The AI Assistant <KeyFact>reads only the sources you attach</KeyFact>. Use + or drag a file from Files.</p>
          <p>
            {clockSentence}
            Once you are done or the time is up, you may receive feedback as described below, or a reflection opportunity.
          </p>
        </div>

        <div className="flex flex-col gap-3 border-t border-[var(--color-border-default)] pt-7 text-[17px] leading-[1.65] text-[var(--color-label)]">
          <p>
            Feedback covers the quality of your deliverable and how you work with the AI assistant. We evaluate this using the 4D AI-fluency framework, which covers the following skills related to working with AI:
          </p>
          <p><strong className="font-semibold text-[var(--color-heading)]">Delegation:</strong> Decide wisely what to ask AI to do, what to do yourself, and when to take back control.</p>
          <p><strong className="font-semibold text-[var(--color-heading)]">Description:</strong> Give the AI clear context, goals, constraints, and feedback so it can help effectively.</p>
          <p><strong className="font-semibold text-[var(--color-heading)]">Discernment:</strong> Critically judge whether the AI’s responses are accurate, useful, and appropriate for the task.</p>
          <p><strong className="font-semibold text-[var(--color-heading)]">Diligence:</strong> Verify, refine, and improve the AI’s work rather than accepting it at face value.</p>
        </div>

        <LaunchFacts timeLimitMinutes={timeLimitMinutes} secondTask={secondTask} />

        <form method="post" action={action}>
          <Button type="submit" variant="primary" size="lg" className="h-12 w-full rounded-[var(--radius-box)]">
            Begin the task
          </Button>
        </form>
      </div>
    </main>
  )
}
