// The live PRO Intake session and the HTTP router that cowork-workspace-session.test.tsx
// runs the real candidate route against. Moved out of that file unchanged.

import { vi } from "vitest"

import type { CandidateSession } from "@/lib/aiw/types"

export const SESSION_ID = "session-pro-intake"
export const BASE = "http://api.test"

const PRO_INTAKE_DELIVERABLES = [
  { key: "proposal_summary", label: "Proposal summary" },
  { key: "kickoff_email", label: "Kickoff email" },
]

export function proIntakeSession(): CandidateSession {
  return {
    id: SESSION_ID,
    organization_id: "org-1",
    task_family_id: "tf-1",
    candidate_id: "cand-1",
    status: "in_progress",
    policy: {
      raw_content_opt_in: false,
      retention_ttl_days: 90,
      time_limit_minutes: null,
      assessment_mode: "assessment",
      assessment_type: "pro_intake_kickoff_v1",
      workspace_runtime: "candidate_workspace",
      // Workspace-behaviour tests start past the preflight gate; the gate itself
      // is exercised with an un-acknowledged session below.
      preflight_acknowledged: true,
      cowork_brief: {
        project: "Bowers Research Office",
        title: "PRO Intake & Kickoff Email",
        objective: "Prepare a first internal kickoff note that is useful but not overconfident.",
        deliverables: PRO_INTAKE_DELIVERABLES,
      },
    } as CandidateSession["policy"],
    final_response: null,
    created_at: "2026-07-07T00:00:00Z",
    updated_at: "2026-07-07T00:00:00Z",
    task_prompt: "Complete the proposal summary and the first internal kickoff email.",
    workspace_modes: ["cowork"],
  }
}

interface FetchCall {
  url: string
  method: string
  body: unknown
}

// A candidate-owned output the pilot family pre-seeds at session start. At
// revision 1 it is the untouched template; a revision > 1 means the candidate
// has edited it.
export function seededOutput(
  revisionNumber: number,
  createdByActor = "candidate",
  createdFromChangeSetId: string | null = null,
) {
  return {
    artifact_id: "art-plan",
    tenant_id: "org-1",
    session_id: SESSION_ID,
    artifact_type: "md",
    title: "working_session_plan.md",
    status: "candidate_owned",
    latest_revision_id: "rev-plan",
    latest_revision: {
      revision_id: "rev-plan",
      created_at: "2026-07-07T00:00:00Z",
      created_by_actor: createdByActor,
      revision_number: revisionNumber,
      metadata: { path: "outputs/working_session_plan.md" },
      created_from_changeset_id: createdFromChangeSetId,
    },
    created_by_actor: createdByActor,
    created_at: "2026-07-07T00:00:00Z",
    updated_at: "2026-07-07T00:00:00Z",
  }
}

export function installFetchRouter({
  deliverablesReady = false,
  resumed = false,
  preSeededOutputs,
  deadline = null,
}: {
  deliverablesReady?: boolean
  resumed?: boolean
  preSeededOutputs?: ReturnType<typeof seededOutput>[]
  deadline?: string | null
} = {}): FetchCall[] {
  // A resumed mid-attempt session carries prior candidate activity in its live
  // payload (a candidate-authored message here); the tour keys off that, not the
  // preflight lifecycle, so it must stay down on the resume.
  const resumedConversation = {
    active_turn: null,
    items: [
      {
        kind: "message",
        stream_position: 1,
        occurred_at: "2026-07-07T00:00:01Z",
        message: {
          message_id: "msg-resume-1",
          tenant_id: "org-1",
          session_id: SESSION_ID,
          role: "candidate",
          body: "Picking up where I left off.",
          metadata: {},
          seq: 1,
          created_by_actor: "candidate",
          created_at: "2026-07-07T00:00:01Z",
        },
      },
    ],
  }
  // A session whose deliverables are already linked has candidate-owned outputs;
  // returning them keeps the tour (which keys off prior activity) down for the
  // submit path, and mirrors reality (a linked deliverable references a real file).
  const readyArtifacts = [
    {
      artifact_id: "art-1",
      tenant_id: "org-1",
      session_id: SESSION_ID,
      artifact_type: "json",
      title: "proposal_summary.json",
      status: "active",
      latest_revision_id: "rev-1",
      latest_revision: null,
      created_by_actor: "candidate",
      created_at: "2026-07-07T00:00:00Z",
      updated_at: "2026-07-07T00:00:00Z",
    },
    {
      artifact_id: "art-2",
      tenant_id: "org-1",
      session_id: SESSION_ID,
      artifact_type: "md",
      title: "kickoff_email.md",
      status: "active",
      latest_revision_id: "rev-2",
      latest_revision: null,
      created_by_actor: "candidate",
      created_at: "2026-07-07T00:00:00Z",
      updated_at: "2026-07-07T00:00:00Z",
    },
  ]
  const calls: FetchCall[] = []
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined
      calls.push({ url, method, body })
      // Workspace polling from the browser client (relative /api/candidate/*).
      if (url.includes("/api/candidate/")) {
        if (url.endsWith("/workspace/artifacts")) {
          if (deliverablesReady) return Response.json({ items: readyArtifacts })
          if (preSeededOutputs) return Response.json({ items: preSeededOutputs })
          return Response.json({ items: [] })
        }
        if (url.endsWith("/workspace/conversation")) {
          return Response.json(resumed ? resumedConversation : { active_turn: null, items: [] })
        }
        if (url.endsWith("/workspace/changesets/active")) return Response.json({ changeset: null })
        if (url.endsWith("/workspace/messages")) return Response.json({ items: [] })
        if (url.endsWith("/workspace/progress")) {
          return Response.json({
            steps: [],
            time_remaining_minutes: 27,
            timebox_deadline_at: deadline,
            timebox_state: "running",
            deliverables: PRO_INTAKE_DELIVERABLES.map(
              (deliverable, index) => ({
                key: deliverable.key,
                label: deliverable.label,
                selected_artifact_id: deliverablesReady ? `art-${index + 1}` : null,
                selected_artifact_title: deliverablesReady
                  ? index === 0
                    ? "proposal_summary.json"
                    : "kickoff_email.md"
                  : null,
                eligible_artifact_ids: [`art-${index + 1}`],
                linked_elsewhere: [],
              }),
            ),
          })
        }
        return Response.json({})
      }
      // Server-action boundary (submitCoworkSession raw HTTP).
      if (url === `${BASE}/v1/sessions/${SESSION_ID}/workspace/artifacts` && method === "GET") {
        return Response.json({
          items: [
            {
              artifact_id: "art-1",
              tenant_id: "org-1",
              session_id: SESSION_ID,
              artifact_type: "json",
              title: "00_ai_assistant_drafts/ai_draft_proposal_summary.json",
              status: "active",
              latest_revision_id: "rev-1",
              latest_revision: { content: '{"sponsor": "NSF"}' },
              created_by_actor: "ai_assistant",
              created_at: "2026-07-07T00:00:00Z",
              updated_at: "2026-07-07T00:00:00Z",
            },
            {
              artifact_id: "art-2",
              tenant_id: "org-1",
              session_id: SESSION_ID,
              artifact_type: "md",
              title: "00_ai_assistant_drafts/ai_draft_kickoff_email.md",
              status: "active",
              latest_revision_id: "rev-2",
              latest_revision: { content: "Subject: Kickoff — verified facts and next steps." },
              created_by_actor: "ai_assistant",
              created_at: "2026-07-07T00:00:00Z",
              updated_at: "2026-07-07T00:00:00Z",
            },
          ],
        })
      }
      if (url === `${BASE}/v1/sessions/${SESSION_ID}/submit` && method === "POST") {
        return Response.json({ status: "submitted", score_job_id: "job-1" })
      }
      throw new Error(`Unexpected fetch in test: ${method} ${url}`)
    }),
  )
  return calls
}
