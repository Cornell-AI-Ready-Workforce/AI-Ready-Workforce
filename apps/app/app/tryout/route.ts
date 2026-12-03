import { cookies } from "next/headers"
import { NextResponse } from "next/server"

import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { isSafeRelativePath, mapApiError, type FrontDoorReason } from "@/lib/aiw/front-door"
import { AiwApiError } from "@/lib/aiw/types"

const VISITOR_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/

export async function GET(request: Request) {
  // Request cookies keep this handler uncached under Cache Components.
  const cookieStore = await cookies()
  const storedId = cookieStore.get("aiw_open_visitor")?.value
  const visitorId = storedId && VISITOR_ID_PATTERN.test(storedId) ? storedId : crypto.randomUUID()
  let reason: FrontDoorReason = "unavailable"

  try {
    const client = createAiwClientFromEnv()
    const orgSlug = request.headers.get("x-aiw-org-slug")
    const result = await client.openEntry(
      { visitorId, ...(orgSlug ? { orgSlug } : {}) },
      forwardedClientIp(request.headers),
    )
    if (isSafeRelativePath(result.start_url)) {
      const response = seeOther(result.start_url)
      response.cookies.set("aiw_open_visitor", visitorId, {
        httpOnly: true,
        secure: process.env.NODE_ENV === "production",
        sameSite: "lax",
        path: "/tryout",
        maxAge: 30 * 24 * 60 * 60,
      })
      return response
    }
  } catch (error) {
    reason = mapApiError(error)
    // The visitor id is a pseudonymous identifier — never log it.
    console.error("[open-entry] launch failed", {
      reason,
      status: error instanceof AiwApiError ? error.status : null,
      errorCode: error instanceof AiwApiError ? error.errorCode : null,
      requestId: error instanceof AiwApiError ? error.requestId : null,
    })
  }

  return seeOther(`/tryout/unavailable?reason=${reason}`)
}

// Relative Location, like the front door's redirect(): the container behind the
// ALB sees http and an internal host, so an absolute URL built from request.url
// would bake those in.
function seeOther(location: string): NextResponse {
  return new NextResponse(null, { status: 303, headers: { Location: location } })
}
