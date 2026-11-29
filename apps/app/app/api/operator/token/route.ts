import { forwardOperatorMint } from "@/app/api/operator/_lib/proxy"

export async function POST(request: Request): Promise<Response> {
  return forwardOperatorMint(request)
}
