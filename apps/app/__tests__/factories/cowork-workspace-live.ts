import { vi } from "vitest"

import type { CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import type { CandidateSession, CandidateWorkspaceMessage } from "@/lib/aiw/types"

import { type LegacyWorkspaceOverrides, servedApi } from "./cowork-workspace"

// The live session and backend the Cowork Workspace live tests share (split
// from cowork-workspace-live.test.tsx at its size limit).

export function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

export function liveSession(): CandidateSession {
  return {
    id: "session-live",
    organization_id: "org-1",
    task_family_id: "tf-1",
    candidate_id: "cand-1",
    status: "in_progress",
    policy: {
      raw_content_opt_in: false,
      retention_ttl_days: 90,
      time_limit_minutes: null,
      cowork_brief: {
        project: "Bowers Research Office",
        title: "PRO Intake & Kickoff Email",
        objective: "Prepare a first internal kickoff note.",
        deliverables: [
          { key: "proposal_summary", label: "Proposal summary", done: false },
          { key: "kickoff_email", label: "Kickoff email", done: false },
        ],
      },
    } as CandidateSession["policy"],
    final_response: null,
    created_at: "2026-07-07T00:00:00Z",
    updated_at: "2026-07-07T00:00:00Z",
    task_prompt: "Complete the proposal summary and the first internal kickoff email.",
    workspace_modes: ["cowork"],
  }
}

function changeSetDisplayState(status: string) {
  if (status === "applied") return "applied" as const
  if (status === "denied") return "not_applied" as const
  if (status === "superseded") return "replaced" as const
  if (status === "applying") return "applying" as const
  if (status === "apply_failed") return "apply_failed" as const
  return "awaiting_approval" as const
}

export function backendApi(overrides: LegacyWorkspaceOverrides = {}): CoworkWorkspaceApi {
  const { getActiveChangeSet, listWorkspaceMessages, ...currentOverrides } = overrides
  const durableMessages: CandidateWorkspaceMessage[] = []
  const readMessages = listWorkspaceMessages ?? vi.fn().mockImplementation(async () => ({
    items: [...durableMessages],
  }))
  const getWorkspaceConversation = currentOverrides.getWorkspaceConversation ?? vi.fn().mockImplementation(async () => {
    const messages: CandidateWorkspaceMessage[] = (await readMessages()).items
    const active = getActiveChangeSet ? (await getActiveChangeSet()).changeset : null
    const items: Array<Record<string, unknown>> = messages.map((message) => ({
      kind: "message",
      stream_position: message.seq,
      occurred_at: message.created_at,
      message,
    }))
    if (active) {
      items.push({
        kind: "change_set",
        stream_position: Math.max(0, ...messages.map((message) => message.seq)) + 1,
        occurred_at: active.created_at,
        request_message_id: messages.at(-1)?.message_id ?? "msg-request",
        display_state: changeSetDisplayState(active.status),
        chat_opened_at: null,
        changeset: active,
        // An applied set lists the files it wrote; any other state wrote none.
        changed_artifacts: active.status === "applied"
          ? active.operations.flatMap((operation) =>
              operation.target_artifact_id
                ? [{ artifact_id: operation.target_artifact_id, path: operation.target_artifact_id, created: false }]
                : [],
            )
          : [],
      })
    }
    return { active_turn: null, items }
  })
  return servedApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [] }),
    getWorkspaceConversation,
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: 28,
      timebox_deadline_at: null,
      deliverables: [
        {
          key: "proposal_summary",
          label: "Proposal summary",
          selected_artifact_id: null,
          selected_artifact_title: null,
          eligible_artifact_ids: ["art-summary"],
          linked_elsewhere: [],
        },
        {
          key: "kickoff_email",
          label: "Kickoff email",
          selected_artifact_id: null,
          selected_artifact_title: null,
          eligible_artifact_ids: ["art-email"],
          linked_elsewhere: [],
        },
      ],
    }),
    postWorkspaceMessage: vi.fn().mockImplementation(async (body: string) => {
      const message: CandidateWorkspaceMessage = {
        message_id: "msg-1",
        tenant_id: "tenant-a",
        session_id: "session-live",
        role: "candidate",
        body,
        metadata: {},
        seq: durableMessages.length + 1,
        created_by_actor: "candidate",
        created_at: "2026-07-07T00:00:01Z",
      }
      durableMessages.push(message)
      return message
    }),
    assistantTurn: vi.fn().mockImplementation(async () => {
      const message: CandidateWorkspaceMessage = {
        message_id: "msg-assistant-1",
        tenant_id: "tenant-a",
        session_id: "session-live",
        role: "assistant",
        body: "Grounded in bowers_routing_guide.md — the kickoff owner is the routing lead.",
        metadata: {},
        seq: durableMessages.length + 1,
        created_by_actor: "ai_assistant",
        created_at: "2026-07-07T00:00:02Z",
      }
      durableMessages.push(message)
      return { kind: "assistant_message" as const, message }
    }),
    ...currentOverrides,
  })
}
