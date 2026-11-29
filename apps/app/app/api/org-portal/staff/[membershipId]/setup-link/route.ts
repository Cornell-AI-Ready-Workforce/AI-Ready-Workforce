import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function POST(request: Request, { params }: { params: Promise<{ membershipId: string }> }): Promise<Response> {
  const { membershipId } = await params
  return forwardPortal(request, `/v1/org-portal/staff/${encodeURIComponent(membershipId)}/setup-link`, {})
}
