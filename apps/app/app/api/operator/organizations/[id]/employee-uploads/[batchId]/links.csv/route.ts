import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function GET(request: Request, { params }: { params: Promise<{ id: string; batchId: string }> }): Promise<Response> {
  const { id, batchId } = await params
  return forwardPortal(request, `/v1/operator/organizations/${encodeURIComponent(id)}/employee-uploads/${encodeURIComponent(batchId)}/links.csv`, { operator: true, csv: true })
}
