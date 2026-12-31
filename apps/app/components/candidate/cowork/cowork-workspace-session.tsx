"use client"

import { useState } from "react"

import { submitCoworkSession } from "@/actions/session"
import { CandidateApiClient } from "@/lib/aiw/candidate-client"
import { buildCoworkSnapshotFromSession, coworkDocumentLook } from "@/lib/aiw/cowork-session"
import type { components } from "@/lib/aiw/api-schema"
import type { CandidateSession, FeedbackCondition } from "@/lib/aiw/types"

import { CoworkPreflight } from "./cowork-preflight"
import { DocLookContext } from "./doc-theme-tokens"
import type { CoworkTourTerminationReason } from "./cowork-tour"
import { CoworkWorkspace } from "./cowork-workspace"

// Real candidate Cowork Workspace route for a live session (WS2 finding 2).
// Seeds the left brief from the session (typed boundary in
// `lib/aiw/cowork-session.ts`) and lets `CoworkWorkspace` source the thread,
// progress, and artifacts from the live backend for `session.id`. The
// warm candidate register (`data-register="candidate"`) is applied by the
// (candidate) route-group layout that renders this route.
//
// Every assessment-gated endpoint (assistant/message, submit) 409s until a
// candidate_preflight_acknowledged event exists, so the workspace is gated
// behind CoworkPreflight until the candidate acknowledges. The browser reports
// preflight intent; the backend commits the authoritative session start.

const PREFLIGHT_CHECKBOX = "I've read the overview and I'm ready to begin."

// The session read carries the clock; lib/aiw/types.ts is at its size cap, so
// the fields come from the schema here.
type SessionClock = Partial<Pick<components["schemas"]["SessionDetail"], "timebox_state" | "timebox_remaining_seconds">>

export function CoworkWorkspaceSession({ session }: { session: CandidateSession & SessionClock }) {
  // React Compiler keeps these identities stable across unchanged session input;
  // CoworkWorkspace keys its local composer state and backend poller on snapshot.
  const snapshot = buildCoworkSnapshotFromSession(session)
  const api = new CandidateApiClient(session.id)
  const handleSubmit = () => submitCoworkSession(session.id)

  // Behind the in-page preflight the workspace mounts after the candidate reads
  // the overview, so its load is not measured from the navigation.
  const [acknowledgedOnArrival] = useState(() => Boolean(session.policy?.preflight_acknowledged))
  const [acknowledged, setAcknowledged] = useState(acknowledgedOnArrival)

  const assessmentType =
    typeof session.policy?.assessment_type === "string" ? session.policy.assessment_type : null

  // Frozen RCT arm for this sitting. Sessions minted before the RCT carry no
  // condition and ran the AI-feedback journey, so they map to it explicitly —
  // same rule the backend applies in `_session_feedback_condition`.
  const feedbackCondition: FeedbackCondition =
    session.policy?.feedback_condition === "self_reflection" ? "self_reflection" : "ai_feedback"

  // Attempt-1 onboarding tour: eligible on attempt 1 only. Two-attempt runs tag
  // the second attempt as "final_memo"; everything else (single or
  // baseline_evidence) is attempt 1. Whether it actually raises is decided in
  // CoworkWorkspace from the live payload — never over a resumed mid-attempt
  // session, which carries candidate messages/outputs — so the gate no longer
  // leans on the preflight lifecycle (preflight is acknowledged on the entry
  // page now, so the workspace always mounts acknowledged). The seen-flag stays
  // the secondary suppressor.
  const attemptOneTourSeenKey =
    session.policy?.attempt_role === "final_memo" ? null : `aiw:cowork-tour-seen:${session.id}`

  // Returns the ingestion promise so the workspace can await the server-side
  // timebox anchor (recorded off this event) before flipping the header timer
  // from its frozen full-allocation state to the live server deadline.
  const reportTourTermination = (reason: CoworkTourTerminationReason) =>
    api.ingestEvents([
      { event_type: "cowork_tour_terminated", payload: { reason } },
    ])

  const acknowledgePreflight = async () => {
    const ackPayload = {
      acknowledged_items: [
        "task_expectations",
        "ai_policy",
        "feedback_visibility",
      ],
      checklist_items: [PREFLIGHT_CHECKBOX],
      surface: "cowork_workspace",
      ...(assessmentType ? { assessment_type: assessmentType } : {}),
    }
    await api.ingestEvents([
      { event_type: "candidate_preflight_acknowledged", payload: ackPayload },
      { event_type: "preflight_completed", payload: { source: "cowork_preflight" } },
    ])
    setAcknowledged(true)
  }

  // The desktop-only gate (D39) wraps this component at the route layer
  // (session page + dev preview), so the whole three-pane surface — preflight
  // and live workspace — is inert below `md`.
  if (!acknowledged) {
    return <CoworkPreflight session={session} onAcknowledge={acknowledgePreflight} />
  }

  // The session's files take the brief's look.
  return (
    <DocLookContext value={coworkDocumentLook(session)}>
      <CoworkWorkspace
        snapshot={snapshot}
        sessionId={session.id}
        timeLimitMinutes={session.policy.time_limit_minutes}
        directEditEnabled={session.policy.direct_edit_capability_version === "1.0"}
        dictationMode={session.policy.dictation_mode ?? "off"}
        feedbackCondition={feedbackCondition}
        studyExit={session.policy.study_exit}
        onSubmit={handleSubmit}
        attemptOneTourSeenKey={attemptOneTourSeenKey}
        onAttemptOneTourTerminate={reportTourTermination}
        measureLoad={acknowledgedOnArrival}
        initialTimebox={
          session.timebox_state
            ? { timebox_state: session.timebox_state, timebox_remaining_seconds: session.timebox_remaining_seconds ?? null }
            : undefined
        }
      />
    </DocLookContext>
  )
}
