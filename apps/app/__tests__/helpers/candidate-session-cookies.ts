import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"

export function candidateSessionCookies(sessionId: string): Record<string, string> {
  const names = assessmentSessionCookieNames(sessionId)
  return {
    [names.token]: `token-${sessionId}`,
    [names.sessionId]: sessionId,
    [names.signature]: signSessionBinding(sessionId),
    [names.candidateId]: `candidate-${sessionId}`,
    [names.organizationId]: `organization-${sessionId}`,
    [names.orgSlug]: `org-${sessionId}`,
    [names.expiresAt]: "2099-01-01T00:00:00Z",
    [names.csrf]: `csrf-${sessionId}`,
  }
}

// Build the retired wire format only for negative tests; production never reads it.
export function legacyCandidateSessionCookies(sessionId: string): Record<string, string> {
  return Object.fromEntries(Object.entries(candidateSessionCookies(sessionId))
    .map(([name, value]) => [name.slice(0, -`.${sessionId}`.length), value]))
}
