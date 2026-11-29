import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function POST(request: Request): Promise<Response> {
  return forwardPortal(request, `/v1/staff-auth/setup/complete`, { publicAuth: true, establishSession: true })
}
