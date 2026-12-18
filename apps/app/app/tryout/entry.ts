import { NextResponse } from "next/server"

import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { isSafeRelativePath, mapApiError, type FrontDoorReason } from "@/lib/aiw/front-door"
import { AiwApiError } from "@/lib/aiw/types"

function isTryoutKey(key: string) {
  return key === "recovery-day" || key === "customer-faq" ||
    key === "public-notice" || key === "customer-complaints"
}

export async function launchTryout(request: Request, key?: string) {
  // Reading request.headers stops prerendering under Cache Components.
  const headers = request.headers
  const orgSlug = headers.get("x-aiw-org-slug")
  if (key !== undefined && (orgSlug !== null || !isTryoutKey(key))) {
    return seeOther("/tryout/unavailable?reason=unavailable")
  }
  const visitorId = crypto.randomUUID()
  let reason: FrontDoorReason = "unavailable"

  try {
    const client = createAiwClientFromEnv()
    const result = await client.openEntry(
      { visitorId, ...(orgSlug ? { orgSlug } : {}), ...(key ? { key } : {}) },
      forwardedClientIp(headers),
    )
    if (isSafeRelativePath(result.start_url)) {
      return seeOther(result.start_url)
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
