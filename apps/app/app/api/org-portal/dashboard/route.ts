import { forwardPortal, portalDashboardQuery, portalError } from "@/lib/aiw/portal-bff"

export async function GET(request: Request): Promise<Response> {
  const query = portalDashboardQuery(request)
  if (query === null) return portalError(422)
  return forwardPortal(request, `/v1/org-portal/dashboard?${query}`)
}
