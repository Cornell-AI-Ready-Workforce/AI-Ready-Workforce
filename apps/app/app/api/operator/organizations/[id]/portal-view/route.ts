import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const { id } = await params
  return forwardPortal(request, `/v1/operator/organizations/${encodeURIComponent(id)}/portal-view`, { operator: true })
}

export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const { id } = await params
  return forwardPortal(request, `/v1/operator/organizations/${encodeURIComponent(id)}/portal-view`, { operator: true })
}
