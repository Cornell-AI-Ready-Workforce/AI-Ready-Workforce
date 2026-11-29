// Single, acronym-aware humanizer for scorer dimension / event / trigger keys.
//
// The backend emits machine keys ("data_qa", "human_ai_collaboration",
// "sql_query_run"). Title-casing them blindly yields "Data Qa" / "Human Ai" /
// "Sql Query Run"; uppercase the known acronyms so employers read "Data QA" /
// "Human AI" / "SQL Query Run". This is the one chokepoint every render path
// delegates to, so no raw snake_case token ever reaches the employer console and
// the four previously-divergent local helpers can't drift apart again.
//
// humanizeKey is idempotent: feeding it an already-spaced label ("Data QA",
// "Data Hygiene") returns the same string, so it is safe to apply defensively at
// render time even when upstream data is already humanized.

const ACRONYM_PARTS = new Set(["ai", "qa", "sql"])

export function humanizeKey(key: string): string {
  return key
    .replace(/_/g, " ")
    .split(" ")
    .filter(Boolean)
    .map((part) =>
      ACRONYM_PARTS.has(part.toLowerCase())
        ? part.toUpperCase()
        : part.charAt(0).toUpperCase() + part.slice(1),
    )
    .join(" ")
}

// Display-name overrides where the humanized key is not the product name.
// "deliver" stays the frozen score key but reads "Deliverable Quality" on
// every candidate/employer surface (WS16 R-2).
const DIMENSION_LABEL_OVERRIDES: Record<string, string> = {
  deliver: "Deliverable Quality",
}

const DIMENSION_DEFINITIONS: Record<string, string> = {
  delegation: "Deciding what the AI should handle and what stays yours.",
  description: "Briefing the AI clearly — goal, context, and what a good answer must include.",
  discernment:
    "Critically evaluating AI output against the actual evidence before it ships.",
  diligence: "Taking responsibility for what ships — every claim backed by checking you actually did.",
  // Backend definition source: apps/api/app/services/fluency_framework.py.
  adaptive_flexibility: "Taking feedback and adjusting to improve how you work.",
  deliver: "Producing a decision-ready artifact for the audience it names.",
}

export const FLUENCY_DIMENSION_KEYS = [
  "delegation",
  "description",
  "discernment",
  "diligence",
  "deliver",
  "adaptive_flexibility",
] as const

// Semantic aliases — same transform, named for the field they label so call
// sites read clearly (a dimension key vs. an event-type key).
export function dimensionLabel(key: string): string {
  return DIMENSION_LABEL_OVERRIDES[key.trim().toLowerCase()] ?? humanizeKey(key)
}

export function dimensionDefinition(key: string): string | null {
  return DIMENSION_DEFINITIONS[key.trim().toLowerCase()] ?? null
}
export const eventTypeLabel = humanizeKey

// Coarse candidate/employer-facing score: 0-1 rendered as a whole number out
// of 5 (PI round 2026-06-12: 0-100 read as overly precise). Math.round is
// half-up, and an observed score never displays below the 1-5 band floor —
// Adaptive Flexibility's zero-gain clamp yields raw 0.0, which must read as
// 1, not an out-of-band 0. Parity with the backend's display_dimension_score.
export function fiveScale(score: number): number {
  return Math.max(1, Math.round(score * 5))
}
