/**
 * Test-only factory for the Cowork Workspace surface (WS10 B2 / D26).
 *
 * Replaces the deleted Cowork Workspace content fixture that used to live under
 * `lib/aiw/` (production code, imported by the dev-preview route) — which is
 * exactly what the fixture-free Candidate Workspace removes. The seed scenarios
 * move here — test scaffolding only, never shipped — alongside the standard
 * injected-`api` mock the live surface is exercised through.
 *
 * Time fields hold display-ready labels rather than ISO timestamps so a
 * snapshot renders deterministically (no `now`-relative formatting at render
 * time); the real presenter formats API timestamps into these labels.
 */

import { vi } from "vitest"

import type { CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import type { CoworkWorkspaceSnapshot } from "@/lib/aiw/cowork-workspace"
import type { CandidateWorkspaceChangeSet, CandidateWorkspaceMessage } from "@/lib/aiw/types"

import { servedDeep } from "./server-format"

export { served, servedDeep, servedRevision } from "./server-format"

export type CoworkScenario = "active" | "empty"

const ASSISTANT_ANALYSIS = `I pulled the **Q2 ad-set export** (14 sets, Apr–Jun) and ranked every set by blended ROAS against its share of spend. The split is cleaner than last quarter:

1. **Scale** \`Ad set 7\` and \`Ad set 3\` — ROAS \`4.81\` and \`3.94\`, each under 18% of spend, so there is real headroom before efficiency decays.
2. **Hold** the four mid-pack sets sitting near the \`2.50\` line. Stable, but not efficient enough to take budget from the leaders.
3. **Cut** \`Ad set 11\` and \`Ad set 2\` — ROAS \`0.84\` and \`1.12\` after three full months, both well under the \`2.00\` break-even.

The ranked table and a one-paragraph recommendation are in the workspace artifacts. I have **not** written the risk note yet — cutting \`Ad set 2\` retires a retargeting audience, so a holdout test is worth a line before you turn it fully off.`

// ─────────────────────────────────────────────────────────────────
// Scenario · "active" — the canonical mid-run state (default).
// The candidate has asked for a risk note + export; the AI Assistant is working it
// (one active step, two queued), three steps already done, four artifacts.
// ─────────────────────────────────────────────────────────────────
function activeSnapshot(): CoworkWorkspaceSnapshot {
  return {
    task: {
      id: "task-aurora-q3-ads",
      project: "Aurora Outfitters",
      title: "Recommend Q3 ad-set budget reallocation",
      objective:
        "Decide which ad sets to scale, hold, or cut for Q3 and justify the reallocation from last quarter's performance.",
      status: "in_progress",
      deliverables: [
        {
          key: "ranked_ad_sets",
          label: "Ranked ad-set table — ROAS, CPA, spend share",
          selectedArtifactId: "artifact-ranking",
          selectedArtifactTitle: "ad-set-ranking.csv",
          eligibleArtifactIds: ["artifact-ranking"],
          linkedElsewhere: [],
        },
        {
          key: "recommendation",
          label: "One-paragraph reallocation recommendation",
          selectedArtifactId: "artifact-recommendation",
          selectedArtifactTitle: "reallocation-recommendation.md",
          eligibleArtifactIds: ["artifact-recommendation"],
          linkedElsewhere: [],
        },
        {
          key: "risk_note",
          label: "Risk note on the two cut ad sets",
          selectedArtifactId: null,
          selectedArtifactTitle: null,
          eligibleArtifactIds: [],
          linkedElsewhere: [],
        },
        {
          key: "summary_export",
          label: "Shareable summary export",
          selectedArtifactId: null,
          selectedArtifactTitle: null,
          eligibleArtifactIds: [],
          linkedElsewhere: [],
        },
      ],
    },
    messages: [
      {
        id: "m-user-1",
        role: "user",
        body: "Here's the Q2 ad-set export. Which sets should we scale into Q3, and which should we cut? Keep the recommendation to one paragraph I can paste into the planning doc.",
        createdAt: "2:09 PM",
      },
      {
        id: "m-assistant-1",
        role: "assistant",
        body: ASSISTANT_ANALYSIS,
        createdAt: "2:11 PM",
        model: "ai-assistant-runtime",
      },
      {
        id: "m-user-2",
        role: "user",
        body: "Good split. Add the risk note for the two cut sets, then export the whole readout as a summary I can share.",
        createdAt: "2:13 PM",
      },
    ],
    progress: {
      steps: [
        { id: "s1", label: "Read Q2 ad-set export", state: "done", messageId: "m-assistant-1" },
        { id: "s2", label: "Rank ad sets by ROAS vs spend share", state: "done", messageId: "m-assistant-1" },
        { id: "s3", label: "Draft reallocation recommendation", state: "done", messageId: "m-assistant-1" },
        { id: "s4", label: "Write risk note for the cut ad sets", state: "active", detail: "MCP call 15" },
        { id: "s5", label: "Export shareable readout", state: "todo" },
        { id: "s6", label: "Attach summary to deliverables", state: "todo" },
      ],
    },
    artifacts: [
      { name: "ad-set-ranking.csv", ext: "csv", updatedAt: "2m ago", href: "#ad-set-ranking", status: "active" },
      { name: "reallocation-recommendation.md", ext: "md", updatedAt: "4m ago", href: "#recommendation", status: "active" },
      { name: "roas-by-week.png", ext: "png", updatedAt: "9m ago", href: "#roas-by-week", status: "generated_evidence" },
      { name: "q2-adset-export.csv", ext: "csv", updatedAt: "12m ago", href: "#q2-export", status: "source" },
    ],
  }
}

// ─────────────────────────────────────────────────────────────────
// Scenario · "empty" — first moments of a run. No concrete step yet
// (the progress section stays hidden), no artifacts ("No files yet").
// ─────────────────────────────────────────────────────────────────
function emptySnapshot(): CoworkWorkspaceSnapshot {
  return {
    task: {
      id: "task-aurora-q3-ads",
      project: "Aurora Outfitters",
      title: "Recommend Q3 ad-set budget reallocation",
      objective:
        "Decide which ad sets to scale, hold, or cut for Q3 and justify the reallocation from last quarter's performance.",
      status: "in_progress",
      deliverables: [
        { key: "ranked_ad_sets", label: "Ranked ad-set table — ROAS, CPA, spend share", selectedArtifactId: null, selectedArtifactTitle: null, eligibleArtifactIds: [], linkedElsewhere: [] },
        { key: "recommendation", label: "One-paragraph reallocation recommendation", selectedArtifactId: null, selectedArtifactTitle: null, eligibleArtifactIds: [], linkedElsewhere: [] },
        { key: "risk_note", label: "Risk note on the two cut ad sets", selectedArtifactId: null, selectedArtifactTitle: null, eligibleArtifactIds: [], linkedElsewhere: [] },
        { key: "summary_export", label: "Shareable summary export", selectedArtifactId: null, selectedArtifactTitle: null, eligibleArtifactIds: [], linkedElsewhere: [] },
      ],
    },
    messages: [
      {
        id: "m-user-1",
        role: "user",
        body: "Here's the Q2 ad-set export. Which sets should we scale into Q3, and which should we cut? Keep the recommendation to one paragraph I can paste into the planning doc.",
        createdAt: "2:09 PM",
      },
    ],
    progress: { steps: [] },
    artifacts: [],
  }
}

/**
 * Build a seed `CoworkWorkspaceSnapshot` by scenario. `active` is the canonical
 * mid-run state. A fresh object is returned each call so tests never share
 * mutable state.
 */
export function buildCoworkSnapshot(scenario: CoworkScenario): CoworkWorkspaceSnapshot {
  switch (scenario) {
    case "active":
      return activeSnapshot()
    case "empty":
      return emptySnapshot()
  }
}

/**
 * Standard injected-`api` mock for a live cowork session: every workspace read
 * resolves empty and the composer post resolves a persisted candidate row.
 * Override per test with the specific responses under exercise.
 */
export type LegacyWorkspaceOverrides = Partial<CoworkWorkspaceApi> & {
  getActiveChangeSet?: () => Promise<{ changeset: CandidateWorkspaceChangeSet | null }>
  listWorkspaceMessages?: () => Promise<{ items: CandidateWorkspaceMessage[] }>
}

function displayState(status: string) {
  if (status === "applied") return "applied" as const
  if (status === "denied") return "not_applied" as const
  if (status === "superseded") return "replaced" as const
  if (status === "applying") return "applying" as const
  if (status === "apply_failed") return "apply_failed" as const
  return "awaiting_approval" as const
}

export function buildCoworkApi(overrides: LegacyWorkspaceOverrides = {}): CoworkWorkspaceApi {
  const { getActiveChangeSet, listWorkspaceMessages, ...currentOverrides } = overrides
  const getWorkspaceConversation = currentOverrides.getWorkspaceConversation ?? vi.fn().mockImplementation(async () => {
    const messages = listWorkspaceMessages ? (await listWorkspaceMessages()).items : []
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
        display_state: displayState(active.status),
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
      time_remaining_minutes: null,
      timebox_deadline_at: null,
      deliverables: activeSnapshot().task.deliverables.map((deliverable) => ({
        key: deliverable.key,
        label: deliverable.label,
        selected_artifact_id: null,
        selected_artifact_title: null,
        eligible_artifact_ids: [],
        linked_elsewhere: [],
      })),
    }),
    postWorkspaceMessage: vi.fn().mockResolvedValue({
      message_id: "msg-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      role: "candidate",
      body: "sent",
      metadata: {},
      seq: 1,
      created_by_actor: "candidate",
      created_at: "2026-07-05T10:00:00Z",
    }),
    ...currentOverrides,
  })
}

/** A workspace progress response as the API sends it; each slot starts unlinked. */
export function progressResponse(
  fields: Record<string, unknown>,
  slots: Array<{ key: string; label: string }> = [],
) {
  return {
    steps: [],
    time_remaining_minutes: null,
    timebox_deadline_at: null,
    timebox_state: "running",
    deliverables: slots.map(({ key, label }) => ({
      key,
      label,
      selected_artifact_id: null,
      selected_artifact_title: null,
      eligible_artifact_ids: [],
      linked_elsewhere: [],
    })),
    ...fields,
  }
}

/**
 * The api with every response's artifacts served as the API returns them
 * (format, format_editable, read_only). Each method stays a mock that records
 * its calls.
 */
export function servedApi<T extends object>(api: T): T {
  return Object.fromEntries(Object.entries(api).map(([name, method]) => [
    name,
    typeof method === "function"
      // A function expression keeps the call's this, which some tests check.
      ? vi.fn(async function (this: unknown, ...args: unknown[]) {
          const response = servedDeep(await method.apply(this, args))
          // The API sends timebox_state on every progress read (L615); a
          // fixture that names none is a running session.
          return name === "getWorkspaceProgress" ? { timebox_state: "running", ...response } : response
        })
      : method,
  ])) as T
}
