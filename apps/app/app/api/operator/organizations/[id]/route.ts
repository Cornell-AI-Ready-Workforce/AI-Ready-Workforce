import { forwardOperatorOrganization } from "@/app/api/operator/_lib/proxy"
import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function GET(
  request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await context.params
  return forwardOperatorOrganization(request, id)
}

export async function PATCH(request: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const { id } = await params
  return forwardPortal(request, `/v1/operator/organizations/${encodeURIComponent(id)}`, { operator: true })
}
