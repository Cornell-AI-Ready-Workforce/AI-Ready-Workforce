import { NextResponse } from "next/server"
import { setAssessmentSessionCookies } from "@/lib/aiw/assessment-session-cookie-writer"
import { AssessmentSessionExpiryError } from "@/lib/aiw/assessment-session-cookies"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { brandedLinkUnavailable, ORGANIZATION_REFUSALS } from "@/lib/aiw/link-unavailable"
import { portalError } from "@/lib/aiw/portal-bff"
import { AiwApiError } from "@/lib/aiw/types"
import { resolveAiwHost } from "@/lib/org-host"

export async function POST(request: Request, context: { params: Promise<{ token: string }> }): Promise<Response> {
  const url = new URL(request.url)
  const rawHost = request.headers.get("host") ?? url.host
  const host = resolveAiwHost(rawHost)
  if (host.kind !== "organization" || !host.orgSlug) return portalError(404)
  const protocol = process.env.NODE_ENV === "production" ? "https:" : url.protocol
  if (request.headers.get("origin") !== `${protocol}//${rawHost}`) return portalError(403)
  const { token } = await context.params
  if (!token || token.length > 256) return portalError(404)
  try {
    const launch = await createAiwClientFromEnv().launchAssessment(token, forwardedClientIp(request.headers), host.orgSlug)
    const target = launch.session_start_url
    const prefix = `/session/${launch.session_id}/`
    if (launch.organization_slug !== host.orgSlug || typeof target !== "string" || !target.startsWith(prefix) || !/^[a-z-]+$/.test(target.slice(prefix.length))) return portalError(502)
    const response = new NextResponse(null, { status: 303, headers: { Location: target, "Cache-Control": "private, no-store" } })
    await setAssessmentSessionCookies(response.cookies, launch)
    return response
  } catch (error) {
    if (error instanceof AssessmentSessionExpiryError || (error instanceof AiwApiError && [404, 409, 410].includes(error.status))) {
      // A suspended or archived organization refuses a valid link: show "can't start yet", not "expired".
      const refusal = error instanceof AiwApiError && ORGANIZATION_REFUSALS.has(error.errorCode)
        ? { errorCode: error.errorCode, requestId: error.requestId }
        : undefined
      const response = brandedLinkUnavailable({ status: error instanceof AiwApiError ? error.status : 410, redirectStatus: 303, sessionId: null, refusal })
      response.headers.set("Cache-Control", "private, no-store")
      return response
    }
    return portalError(error instanceof AiwApiError && error.status === 429 ? 429 : 503)
  }
}
