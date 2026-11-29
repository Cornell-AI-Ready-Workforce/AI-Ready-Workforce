import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function GET(request: Request): Promise<Response> {
  return forwardPortal(request, `/v1/org-portal/staff`, {})
}

export async function POST(request: Request): Promise<Response> {
  return forwardPortal(request, `/v1/org-portal/staff`, {})
}
