export const ASSESSMENT_SESSION_COOKIE_CAP = 4

// Host-only cookies can coexist across candidate and operator-preview tabs.
export function assessmentSessionCookieNames(sessionId: string) {
  return {
    token: `aiw-session.${sessionId}`,
    sessionId: `aiw-session-id.${sessionId}`,
    signature: `aiw-session-sig.${sessionId}`,
    candidateId: `aiw-session-candidate-id.${sessionId}`,
    organizationId: `aiw-session-organization-id.${sessionId}`,
    orgSlug: `aiw-session-org-slug.${sessionId}`,
    expiresAt: `aiw-session-expires-at.${sessionId}`,
    csrf: `aiw-csrf.${sessionId}`,
  }
}

export class AssessmentSessionExpiryError extends Error {
  constructor() {
    super("Assessment session token expiry is invalid or expired.")
    this.name = "AssessmentSessionExpiryError"
  }
}

export function sessionTokenMaxAgeSeconds(expiresAt: string): number | null {
  const expiresAtMilliseconds = Date.parse(expiresAt)
  if (!Number.isFinite(expiresAtMilliseconds)) {
    return null
  }
  const maxAge = Math.ceil(
    (expiresAtMilliseconds - Date.now()) / 1000,
  )
  return maxAge > 0 ? maxAge : null
}
