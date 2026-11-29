import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"

export function generateCsrfToken(): string {
  return crypto.randomUUID()
}

export function getCsrfToken(sessionId: string): string | null {
  if (typeof document === "undefined") return null
  const names = assessmentSessionCookieNames(sessionId)
  const prefix = `${names.csrf}=`
  const cookie = document.cookie.split(";").map((value) => value.trim()).find((value) => value.startsWith(prefix))
  return cookie ? decodeURIComponent(cookie.slice(prefix.length)) : null
}
