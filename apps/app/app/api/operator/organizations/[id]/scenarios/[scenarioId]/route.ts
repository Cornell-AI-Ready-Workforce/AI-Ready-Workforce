import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function DELETE(request: Request, { params }: { params: Promise<{ id: string; scenarioId: string }> }): Promise<Response> {
  const { id, scenarioId } = await params
  return forwardPortal(request, `/v1/operator/organizations/${encodeURIComponent(id)}/scenarios/${encodeURIComponent(scenarioId)}`, { operator: true })
}
