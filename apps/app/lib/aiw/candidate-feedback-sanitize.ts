import { stripWorkspaceFolderPrefix } from "@/lib/aiw/cowork-workspace"

// Render-time cleanup for model-written candidate feedback text. No word list
// withholds this text (L176): the writer prompt keeps verdict and confidence
// language out, and the backend checks every quote against the transcript or a
// source. Bidi controls can make the browser show text in an order other than
// the stored one, so they are removed before render. Workspace folder prefixes
// are removed so a file shows by its own name.
const BIDI_CONTROL_PATTERN = /[\u061C\u200E\u200F\u202A-\u202E\u2066-\u2069]/g

/** Return the trimmed text without bidi controls, or null when nothing is left to render. */
export function sanitizeCoachingText(text: string | null | undefined): string | null {
  const trimmed = text?.replace(BIDI_CONTROL_PATTERN, "").trim()
  if (!trimmed) return null
  return stripWorkspaceFolderPrefix(trimmed)
}

// Quoting text once skipped the word check inside quotes; with no check, it is the same function.
export const sanitizeQuotingText = sanitizeCoachingText

/** Drop empty entries from a coaching list so no empty bullet renders. */
export function sanitizeCoachingList(items: readonly string[]): string[] {
  return items
    .map((item) => sanitizeCoachingText(item))
    .filter((item): item is string => item !== null)
}
