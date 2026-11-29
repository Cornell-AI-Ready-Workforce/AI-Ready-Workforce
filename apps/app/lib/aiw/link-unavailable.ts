import { NextResponse } from "next/server"

type LinkUnavailableRedirectStatus = 303 | 307

// A suspended or archived organization refuses a valid employee link (409):
// it shows "can't start yet" (`not_ready`), not the invalid-link state.
export const ORGANIZATION_REFUSALS = new Set(["organization_suspended", "organization_archived"])

// The API's code and request id for a launch it refused (409). Every refusal
// shows the same candidate page, so only the server log tells them apart.
interface LaunchRefusal {
  errorCode: string
  requestId: string | null
}

interface BrandedLinkUnavailableOptions {
  status: number
  redirectStatus: LinkUnavailableRedirectStatus
  sessionId: string | null
  /** Set when the link is valid but the API refused the launch. */
  refusal?: LaunchRefusal
}

// API error codes are snake_case identifiers. Anything else can hold free
// text, so the log keeps a fixed category instead of the value.
function safeErrorCode(code: string): string {
  return /^[a-z][a-z0-9_]{0,63}$/.test(code) ? code : "unclassified"
}

// The API's request ids are UUIDs (uuid4 in its request middleware, or the
// BFF's crypto.randomUUID). Any other value is logged as null.
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function safeRequestId(requestId: string | null): string | null {
  return requestId !== null && UUID.test(requestId) ? requestId : null
}

export function brandedLinkUnavailable({
  status,
  redirectStatus,
  sessionId,
  refusal,
}: BrandedLinkUnavailableOptions): NextResponse {
  const reason = refusal ? "not_ready" : status === 404 ? "not_found" : "expired"
  console.error("[candidate/launch] link unavailable", {
    reason,
    sessionId,
    ...(refusal
      ? { status, errorCode: safeErrorCode(refusal.errorCode), requestId: safeRequestId(refusal.requestId) }
      : {}),
  })
  return new NextResponse(null, {
    status: redirectStatus,
    headers: { Location: `/link-unavailable?reason=${reason}` },
  })
}
