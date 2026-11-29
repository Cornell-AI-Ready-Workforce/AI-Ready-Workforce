import { forwardPortal, portalDashboardQuery, portalError } from "@/lib/aiw/portal-bff"

export async function GET(request: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const { id } = await params
  const query = portalDashboardQuery(request)
  if (query === null) return portalError(422)
  return forwardPortal(request, `/v1/operator/organizations/${encodeURIComponent(id)}/portal-view/dashboard?${query}`, { operator: true })
}
