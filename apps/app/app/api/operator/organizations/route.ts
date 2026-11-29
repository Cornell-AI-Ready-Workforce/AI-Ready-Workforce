import { forwardPortal } from "@/lib/aiw/portal-bff"
import { forwardOperatorOrganizations } from "@/app/api/operator/_lib/proxy"

export async function GET(request: Request): Promise<Response> {
  return forwardOperatorOrganizations(request)
}

export async function POST(request: Request): Promise<Response> {
  return forwardPortal(request, "/v1/operator/organizations", { operator: true })
}
