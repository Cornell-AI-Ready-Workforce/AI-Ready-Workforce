import { forwardPortal, signOutStaff } from "@/lib/aiw/portal-bff"

export async function GET(request: Request): Promise<Response> {
  return forwardPortal(request, `/v1/auth/session`, {})
}

export function DELETE(request: Request): Response {
  return signOutStaff(request)
}
