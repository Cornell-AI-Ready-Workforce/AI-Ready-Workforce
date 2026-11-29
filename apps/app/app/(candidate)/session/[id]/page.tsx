import { connection } from "next/server"
import { redirect } from "next/navigation"
import Link from "next/link"

import { loadSessionForCandidate } from "@/actions/session"
import { CoworkWorkspaceSession } from "@/components/candidate/cowork/cowork-workspace-session"
import { ViewportGate } from "@/components/candidate/viewport-gate"
import { isCoworkWorkspaceSession } from "@/lib/aiw/cowork-session"

export const instant = false

const RETIRED_ASSESSMENT_TYPES = new Set([
  "assessment_core_task_assessment_v1",
  "assessment_survey_signal_assessment_v1",
])

// Statuses a sitting reaches once its work is frozen: `submitted` on the submit
// write, `scored` once the scoring job publishes. Both are terminal for the
// candidate — nothing in the workspace can change again.
const FROZEN_SESSION_STATUSES = new Set(["submitted", "scored"])

export default async function SessionPage({
  params,
}: {
  params: Promise<{ id: string }>
}) {
  await connection()

  const { id } = await params
  const result = await loadSessionForCandidate(id)

  if (result.session?.next_attempt_session_id) {
    redirect(`/session/${result.session.next_attempt_session_id}`)
  }

  if (result.error || !result.session) {
    return (
      <div className="flex h-screen items-center justify-center bg-[var(--ops-surface-muted)]">
        <div className="ops-surface max-w-md p-8 text-center">
          <h1 className="text-[22px] font-semibold text-[var(--ops-text)]">
            Session Unavailable
          </h1>
          <p className="mt-2 text-[17px] text-[var(--ops-text-muted)]">
            {result.error ?? "This session could not be loaded."}
          </p>
          <Link
            href="/"
            className="mt-5 inline-flex items-center justify-center rounded-[var(--radius-control)] border border-[var(--ops-border)] bg-[var(--ops-surface)] px-4 py-2 text-[16px] font-medium text-[var(--ops-text)] hover:bg-[var(--ops-surface-subtle)]"
          >
            Return to home
          </Link>
        </div>
      </div>
    )
  }

  if (
    typeof result.session.policy?.assessment_type === "string" &&
    RETIRED_ASSESSMENT_TYPES.has(result.session.policy.assessment_type)
  ) {
    return (
      <div
        className="flex h-screen items-center justify-center bg-[var(--ops-surface-muted)]"
        data-error-code="retired_assessment_type"
        data-testid="candidate-session-error"
      >
        <div className="ops-surface max-w-md p-8 text-center">
          <h1 className="text-[22px] font-semibold text-[var(--ops-text)]">
            Assessment run unavailable
          </h1>
        </div>
      </div>
    )
  }

  // All supported candidate sessions render the canonical Candidate Workspace.
  // Discriminator + brief mapping live in `lib/aiw/cowork-session.ts`.
  if (isCoworkWorkspaceSession(result.session)) {
    // A frozen sitting must never reopen as a workspace: the candidate belongs
    // on their next step. The feedback route is the only resolver — it forwards
    // the control arm to self-reflection, shows the scoring wait, and carries
    // the reaction step plus the next-attempt action.
    if (FROZEN_SESSION_STATUSES.has(result.session.status)) {
      redirect(`/session/${id}/feedback`)
    }
    // Desktop-only gate (D39): the three-pane Candidate Workspace is genuinely
    // inert below `md`; the gate wraps the surface at the route layer.
    return (
      <ViewportGate>
        <CoworkWorkspaceSession session={result.session} />
      </ViewportGate>
    )
  }

  return (
    <div
      className="flex h-screen items-center justify-center bg-[var(--ops-surface-muted)]"
      data-error-code="unsupported_workspace_runtime"
      data-testid="candidate-session-error"
    >
      <div className="ops-surface max-w-md p-8 text-center">
        <h1 className="text-[22px] font-semibold text-[var(--ops-text)]">
          Assessment run unavailable
        </h1>
      </div>
    </div>
  )
}
