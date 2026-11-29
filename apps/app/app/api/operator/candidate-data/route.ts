import { forwardOperatorCandidateData } from "@/app/api/operator/_lib/proxy"

export async function GET(request: Request): Promise<Response> {
  return forwardOperatorCandidateData(request)
}
