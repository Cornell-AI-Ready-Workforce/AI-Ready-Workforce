import { AiwApiError } from "@/lib/aiw/types"

export type FrontDoorReason = "missing_fields" | "unavailable" | "closed" | "rate_limited" | "scenario_unavailable"

// The backend returns a same-origin relative path ("/assessment/start?token=…").
// Anything else is refused so a compromised or misconfigured backend can't turn
// the front door into an open redirect. Parsing against a fixed sentinel origin
// catches the full family of bypasses (absolute URLs, protocol-relative
// "//host", and backslash variants like "/\evil.test" that browsers normalize
// to slashes), and the pathname is pinned to the launch route.
export function isSafeRelativePath(url: string): boolean {
  if (!url.startsWith("/") || url.includes("\\")) return false
  try {
    const parsed = new URL(url, "http://aiw-sentinel.invalid")
    return (
      parsed.origin === "http://aiw-sentinel.invalid" &&
      parsed.pathname === "/assessment/start"
    )
  } catch {
    return false
  }
}

// Only a genuine transport or server failure falls through to "unavailable".
// A 404 ("unknown link or mismatched study ids") is a bad link, not a broken
// connection, so it takes the same invalid-link heading as absent ids.
export function mapApiError(error: unknown): FrontDoorReason {
  if (error instanceof AiwApiError) {
    if (error.status === 404 || error.status === 422) return "missing_fields"
    if (error.status === 409) return "closed"
    if (error.status === 429) return "rate_limited"
  }
  return "unavailable"
}

