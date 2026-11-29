import { NextResponse } from "next/server"

import {
  AssessmentSessionExpiryError,
} from "@/lib/aiw/assessment-session-cookies"
import { setAssessmentSessionCookies } from "@/lib/aiw/assessment-session-cookie-writer"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { brandedLinkUnavailable } from "@/lib/aiw/link-unavailable"
import { AiwApiError } from "@/lib/aiw/types"

export async function GET(request: Request): Promise<Response> {
  const requestUrl = new URL(request.url)
  const token = requestUrl.searchParams.get("token")?.trim()
  if (!token) {
    // COPY? Provisional generic launch-error wording.
    return NextResponse.json({ detail: "Missing assessment token." }, { status: 400 })
  }

  let sessionId: string | null = null
  try {
    const client = createAiwClientFromEnv()
    const launch = await client.launchAssessment(
      token,
      forwardedClientIp(request.headers),
    )
    sessionId = launch.session_id
    const response = new NextResponse(null, {
      status: 307,
      headers: { Location: launch.session_start_url },
    })
    await setAssessmentSessionCookies(response.cookies, launch)
    return response
  } catch (error) {
    if (error instanceof AssessmentSessionExpiryError) {
      return brandedLinkUnavailable({
        status: 401,
        redirectStatus: 307,
        sessionId,
      })
    }
    if (error instanceof AiwApiError) {
      if (error.status === 404 || error.status === 410) {
        return brandedLinkUnavailable({
          status: error.status,
          redirectStatus: 307,
          sessionId,
        })
      }
      // A 409 refuses this launch, such as the chat arm on a family that cannot
      // run it; the person can only contact the facilitator.
      if (error.status === 409) {
        return brandedLinkUnavailable({
          status: 409,
          redirectStatus: 307,
          sessionId,
          refusal: { errorCode: error.errorCode, requestId: error.requestId },
        })
      }
      return NextResponse.json({ detail: error.errorDetail }, { status: error.status })
    }
    const detail = error instanceof Error ? error.message : "Unknown assessment launch error"
    return NextResponse.json({ detail }, { status: 500 })
  }
}
