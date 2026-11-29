import { forwardOperatorSession } from "@/app/api/operator/_lib/proxy"

export async function GET(request: Request): Promise<Response> {
  return forwardOperatorSession(request)
}
