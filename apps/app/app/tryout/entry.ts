import { NextResponse } from "next/server"

import type { components } from "@/lib/aiw/api-schema"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { isSafeRelativePath, mapApiError, type FrontDoorReason } from "@/lib/aiw/front-door"
import { AiwApiError } from "@/lib/aiw/types"

type TryoutKey = NonNullable<components["schemas"]["OpenEntryRequest"]["key"]>

// The generated union has no runtime values, so validate URL segments against this exhaustive copy.
const tryoutKeys: Record<TryoutKey, true> = {
  "recovery-day": true,
  "customer-faq": true,
  "public-notice": true,
  "customer-complaints": true,
}

function isTryoutKey(key: string): key is TryoutKey {
  return Object.hasOwn(tryoutKeys, key)
}

export async function launchTryout(request: Request, key?: string) {
  // Reading request.headers stops prerendering under Cache Components.
  const headers = request.headers
  const orgSlug = headers.get("x-aiw-org-slug")
  if (key !== undefined && orgSlug !== null) {
    return seeOther("/tryout/unavailable?reason=unavailable")
  }
  if (key !== undefined && !isTryoutKey(key)) {
    return seeOther("/tryout/unavailable?reason=scenario_unavailable")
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
    if (key !== undefined && error instanceof AiwApiError && error.status === 503 && error.errorCode === "scenario_unavailable") {
      reason = "scenario_unavailable"
    } else {
      reason = mapApiError(error)
    }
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
