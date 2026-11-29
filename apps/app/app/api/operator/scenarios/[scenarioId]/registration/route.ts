import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function PUT(request: Request, { params }: { params: Promise<{ scenarioId: string }> }): Promise<Response> {
  const { scenarioId } = await params
  return forwardPortal(request, `/v1/operator/scenarios/${encodeURIComponent(scenarioId)}/registration`, { operator: true })
}
