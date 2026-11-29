// Shared entity-status → tone + label mapper (WS17 R2).
//
// Single source of truth for how every entity status renders across the app.
// Consolidates the six divergent status→tone vocabularies that previously lived
// inline in each console into one module governed by the locked semantics:
//
//   - neutral  — not started / waiting / inactive (Draft, Waiting, Submitted)
//   - warn     — in progress / attention-soon (In review, Delayed) — ochre, never alarmist
//   - success  — done / published / positive terminal (Reviewed, Delivered, Scored)
//   - error    — needs attention / negative terminal (Bounced, Disputed)
//   - unavailable — cannot be picked: out of use or not yet set up (Retired,
//                Not registered); sunken fill, so it reads apart from Draft
//   - running  — an async job executing right now; renders a spinner + named verb
//                ("Scoring now…"). Every async op shows a job-running state.
//
// (WS17 spec §1 L2 locked the fixed semantic status colors product-wide; §1 L3
// requires plain labels — backend status strings are NEVER rendered verbatim, and
// an unrecognized value renders an honest fallback, not a silent default.)
//
// Status colors are register-invariant (DESIGN.md §1). Callers render a
// StatusDisplay through <StatusBadge> (components/ui/status-badge.tsx).

import type { BadgeTone } from "@/design/tokens"
import type { ReviewLifecycleStatus } from "@/lib/aiw/types"

export type StatusTone = "neutral" | "warn" | "success" | "error" | "unavailable" | "running"

export interface StatusDisplay {
  tone: StatusTone
  /** Plain human label. Never the raw backend string. */
  label: string
  /** True when tone is "running" (spinner + verb). */
  running: boolean
  /** True when the raw value was not recognized (honest fallback, L3). */
  unknown: boolean
  /** The raw backend value; carried only for the unknown fallback's disclosure. */
  raw?: string
}

/** Static tones map onto the badge cva variants; "running" is rendered separately. */
export const TONE_TO_BADGE_VARIANT: Record<Exclude<StatusTone, "running">, BadgeTone> = {
  neutral: "neutral",
  warn: "warn",
  success: "success",
  error: "ruby",
  unavailable: "navy",
}

interface Entry {
  tone: StatusTone
  label: string
}

function present(entry: Entry): StatusDisplay {
  return { tone: entry.tone, label: entry.label, running: entry.tone === "running", unknown: false }
}

/**
 * Honest fallback for an unrecognized status value (WS17 L3 + AGENTS.md: no
 * silent default hiding integration errors). Renders a neutral, `?`-marked
 * "Unknown" chip that discloses the raw value in its accessible name.
 */
export function unknownStatus(raw: string): StatusDisplay {
  return { tone: "neutral", label: "Unknown", running: false, unknown: true, raw }
}

function fromMap<K extends string>(map: Record<K, Entry>, raw: string): StatusDisplay {
  const entry = (map as Record<string, Entry | undefined>)[raw]
  return entry ? present(entry) : unknownStatus(raw)
}

// ── Review lifecycle (candidate review stage) ──────────────────────────────
const REVIEW_LIFECYCLE: Record<ReviewLifecycleStatus, Entry> = {
  awaiting_review: { tone: "neutral", label: "Awaiting review" },
  in_review: { tone: "warn", label: "In review" },
  review_complete: { tone: "success", label: "Review completed" },
}

export function describeReviewLifecycle(raw: string): StatusDisplay {
  return fromMap(REVIEW_LIFECYCLE, raw)
}

// ── Operator scenario library (WS23) ───────────────────────────────────────
// `not_registered` is not a backend status: the library shows it beside the
// publish state when a family has no registration.
const SCENARIO_STATUS: Record<string, Entry> = {
  published: { tone: "success", label: "Published" },
  draft: { tone: "neutral", label: "Draft" },
  retired: { tone: "unavailable", label: "Retired" },
  not_registered: { tone: "unavailable", label: "Not registered" },
}

export function describeScenarioStatus(raw: string): StatusDisplay {
  return fromMap(SCENARIO_STATUS, raw)
}

// ── Organization lifecycle (WS23 ops organization page) ────────────────────
// Suspended and archived refuse staff sign-in and new employee-link starts.
const ORGANIZATION_STATUS: Record<string, Entry> = {
  active: { tone: "success", label: "Active" },
  suspended: { tone: "warn", label: "Suspended" },
  archived: { tone: "unavailable", label: "Archived" },
}

export function describeOrganizationStatus(raw: string): StatusDisplay {
  return fromMap(ORGANIZATION_STATUS, raw)
}

// ── Assessment run lifecycle (the run itself) ──────────────────────────────
const ASSESSMENT_RUN_STATUS: Record<string, Entry> = {
  draft: { tone: "neutral", label: "Draft" },
  active: { tone: "warn", label: "Active" },
  closed: { tone: "neutral", label: "Closed" },
}

export function describeAssessmentRunStatus(raw: string): StatusDisplay {
  return fromMap(ASSESSMENT_RUN_STATUS, raw)
}

// ── Candidate session status ───────────────────────────────────────────────
// `session_status` is a free-form backend string; map the known lifecycle
// values and fall back honestly for anything unrecognized.
const SESSION_STATUS: Record<string, Entry> = {
  active: { tone: "warn", label: "In progress" },
  in_progress: { tone: "warn", label: "In progress" },
  ready: { tone: "neutral", label: "Ready" },
  submitted: { tone: "neutral", label: "Submitted" },
  scoring: { tone: "running", label: "Scoring now…" },
  scored: { tone: "success", label: "Scored" },
  completed: { tone: "success", label: "Completed" },
  published: { tone: "success", label: "Published" },
  expired: { tone: "error", label: "Expired" },
  void: { tone: "neutral", label: "Void" },
}

export function describeSessionStatus(raw: string): StatusDisplay {
  return fromMap(SESSION_STATUS, (raw ?? "").toLowerCase())
}

// ── Staff account status (WS23 employer portal) ───────────────────────────
// An expired setup link is attention-soon (warn); the admin issues a new one.
const STAFF_ACCOUNT_STATUS: Record<string, Entry> = {
  active: { tone: "success", label: "Active" },
  pending: { tone: "neutral", label: "Setup pending" },
  expired: { tone: "warn", label: "Setup link expired" },
  disabled: { tone: "neutral", label: "Disabled" },
}

export function describeStaffAccountStatus(raw: string): StatusDisplay {
  return fromMap(STAFF_ACCOUNT_STATUS, (raw ?? "").toLowerCase())
}

// ── Operator tenant read status (WS17 R7b) ─────────────────────────────────
// The cross-tenant fan-out marks each org read reachable ("available"),
// deliberately out of reach ("unavailable" — e.g. a dedicated deployment), or
// failed ("error"). A failed read is surfaced honestly (its code + sanitized
// detail render beside the chip); it is never blended with a reachable read.
const OPERATOR_TENANT_STATUS: Record<string, Entry> = {
  available: { tone: "success", label: "Available" },
  unavailable: { tone: "neutral", label: "Unavailable" },
  error: { tone: "error", label: "Read error" },
}

export function describeOperatorTenantStatus(raw: string): StatusDisplay {
  return fromMap(OPERATOR_TENANT_STATUS, (raw ?? "").toLowerCase())
}

// ── Operator queue-runtime health (WS17 R7b) ───────────────────────────────
// The per-tenant queue_runtime SLO probe reports "ok" or "degraded"; degraded
// is warn (attention-soon), never alarmist.
const OPERATOR_QUEUE_HEALTH: Record<string, Entry> = {
  ok: { tone: "success", label: "Healthy" },
  degraded: { tone: "warn", label: "Degraded" },
}

export function describeOperatorQueueHealth(raw: string): StatusDisplay {
  return fromMap(OPERATOR_QUEUE_HEALTH, (raw ?? "").toLowerCase())
}
