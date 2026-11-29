import "server-only"

export const SESSION_UNAVAILABLE_MESSAGE =
  "This session isn't available."

export function logSessionUnavailable(sessionId: string): void {
  console.error("[candidate/start] session unavailable", {
    reason: "AIW_DEV_SESSION_TOKEN_MINT is not enabled",
    sessionId,
  })
}
