import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function GET(request: Request): Promise<Response> {
  return forwardPortal(request, `/v1/operator/scenarios`, { operator: true })
}
