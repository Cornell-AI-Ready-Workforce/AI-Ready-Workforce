import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function POST(request: Request, { params }: { params: Promise<{ id: string; membershipId: string }> }): Promise<Response> {
  const { id, membershipId } = await params
  return forwardPortal(request, `/v1/operator/organizations/${encodeURIComponent(id)}/staff/${encodeURIComponent(membershipId)}/setup-link`, { operator: true })
}
