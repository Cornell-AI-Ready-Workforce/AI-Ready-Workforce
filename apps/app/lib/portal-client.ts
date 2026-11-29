// Browser-side calls to the org-host portal BFF (/api/staff-auth, /api/org-portal).
// The BFF answers errors as { code, detail, request_id } and sets the staff
// session cookie itself; the browser never sees a bearer token.

export class PortalRequestError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, detail: string) {
    super(detail)
    this.name = "PortalRequestError"
    this.status = status
    this.code = code
  }
}

export async function portalRequest<T>(path: string, init: { method?: "GET" | "POST" | "DELETE"; body?: unknown } = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method: init.method ?? "GET",
      headers: init.body === undefined ? undefined : { "Content-Type": "application/json" },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      cache: "no-store",
    })
  } catch {
    throw new PortalRequestError(0, "network_error", "Could not reach the server. Check your connection and try again.")
  }
  if (!response.ok) {
    let payload: { code?: unknown; detail?: unknown } = {}
    try {
      payload = await response.json()
    } catch {
      // A malformed BFF error stays an explicit failure with its status.
    }
    throw new PortalRequestError(
      response.status,
      typeof payload.code === "string" ? payload.code : "request_failed",
      typeof payload.detail === "string" ? payload.detail : `Request failed (${response.status}).`,
    )
  }
  return (response.status === 204 ? undefined : await response.json()) as T
}

/** Message for a failure no field owns: sanitized and actionable. */
export function portalErrorMessage(error: unknown): string {
  if (!(error instanceof PortalRequestError)) return "Something went wrong. Reload the page and try again."
  if (error.status === 0) return error.message
  if (error.status === 429) return "Too many attempts. Wait a few minutes and try again."
  if (error.status === 401) return "Your session has ended. Sign in again."
  // The BFF sends only its own fixed sentence for these allowlisted codes.
  if (error.code === "organization_suspended" || error.code === "organization_archived") return error.message
  if (error.status === 403) return "You don't have access to do this."
  if (error.status >= 500) return "The service is unavailable. Try again in a minute."
  return `Request failed (${error.status}). Try again.`
}
