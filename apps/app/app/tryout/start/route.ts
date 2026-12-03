import { cookies } from "next/headers"
import { NextResponse } from "next/server"

import { acknowledgeAssessmentPreflight } from "@/lib/aiw/assessment-preflight"
import { AssessmentSessionExpiryError } from "@/lib/aiw/assessment-session-cookies"
import { setAssessmentSessionCookies } from "@/lib/aiw/assessment-session-cookie-writer"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { isSafeRelativePath } from "@/lib/aiw/front-door"
import { brandedLinkUnavailable } from "@/lib/aiw/link-unavailable"
import { boundedBody, sameOrigin } from "@/lib/aiw/portal-bff"
import { parseTryoutOffer, tryoutUnavailable, tryoutVisitorId } from "@/lib/aiw/tryout-launch"
import { TRYOUT_VISITOR_COOKIE, tryoutVisitorCookieOptions } from "@/lib/aiw/tryout-visitor"
import { AiwApiError } from "@/lib/aiw/types"

function seeOther(location: string, visitorId?: string): NextResponse {
  // A relative Location preserves the origin behind the public load balancer.
  const response = new NextResponse(null, { status: 303, headers: { Location: location, "Cache-Control": "private, no-store" } })
  if (visitorId) {
    response.cookies.set(TRYOUT_VISITOR_COOKIE, visitorId, tryoutVisitorCookieOptions())
  }
  return response
}

export async function POST(request: Request): Promise<Response> {
  if (!sameOrigin(request)) return new Response(null, { status: 403 })
  const orgSlug = request.headers.get("x-aiw-org-slug")
  const contentType = request.headers.get("content-type")?.split(";")[0]
  if (contentType !== "application/x-www-form-urlencoded") return new Response(null, { status: 415 })
  const bytes = await boundedBody(request, 1024)
  if (bytes instanceof Response) return bytes
  const form = new URLSearchParams(new TextDecoder().decode(bytes))
  const offer = parseTryoutOffer(form.get("offer"), orgSlug, tryoutVisitorId(await cookies()))
  if (!offer) return seeOther("/tryout")

  let storedVisitor: string | undefined
  let openingLaunch = false
  try {
    const client = createAiwClientFromEnv()
    const forwardedFor = forwardedClientIp(request.headers)
    const entry = await client.openEntry({
      visitorId: offer.visitorId, ...(orgSlug ? { orgSlug } : {}), viewVersion: offer.version,
    }, forwardedFor)
    storedVisitor = offer.visitorId
    const token = isSafeRelativePath(entry.start_url)
      ? new URL(entry.start_url, request.url).searchParams.get("token")
      : null
    if (!token) throw new Error("Open entry returned no valid launch token")

    openingLaunch = true
    const launch = await client.launchAssessment(token, forwardedFor)
    openingLaunch = false
    const base = `/session/${launch.session_id}`
    const target = launch.session_start_url
    if (target === `${base}/feedback` || target === `${base}/reflection`) {
      const response = seeOther(target, storedVisitor)
      await setAssessmentSessionCookies(response.cookies, launch)
      return response
    }
    if (target !== `${base}/start` && target !== `${base}/launch`) throw new Error("Open entry returned an invalid destination")
    const session = await client.getSession(launch.access_token, launch.session_id)
    if (session.id !== launch.session_id || session.candidate_id !== launch.candidate_id ||
        session.organization_id !== launch.organization_id || session.policy.assessment_mode !== "assessment" ||
        !session.task_prompt?.trim()) {
      throw new Error("Open entry session failed the assessment start checks")
    }
    if (session.policy.preflight_acknowledged !== true && (offer.mode !== "begin" ||
        (session.policy.time_limit_minutes ?? null) !== offer.timeLimitMinutes ||
        (session.policy.attempt_role !== "single") !== offer.secondTask)) {
      return seeOther("/tryout", storedVisitor)
    }
    const attempt = typeof session.policy.attempt_index === "number" && session.policy.attempt_index >= 1
      ? session.policy.attempt_index
      : 1
    const response = seeOther(`${base}?attempt=${attempt}`, storedVisitor)
    await setAssessmentSessionCookies(response.cookies, launch)
    await acknowledgeAssessmentPreflight(client, session, launch.access_token)
    return response
  } catch (error) {
    if (error instanceof AiwApiError && error.errorDetail === "open_entry_view_changed") {
      return seeOther("/tryout", storedVisitor)
    }
    const refused = openingLaunch && error instanceof AiwApiError && [404, 409, 410].includes(error.status) ? error : null
    if (refused || error instanceof AssessmentSessionExpiryError) {
      const unavailable = brandedLinkUnavailable({
        status: refused?.status ?? 401, redirectStatus: 303, sessionId: null,
        refusal: refused?.status === 409 ? { errorCode: refused.errorCode, requestId: refused.requestId } : undefined,
      })
      return seeOther(unavailable.headers.get("location")!, storedVisitor)
    }
    return seeOther(tryoutUnavailable(error), storedVisitor)
  }
}
