import { forwardOperatorAssessmentRuns } from "@/app/api/operator/_lib/proxy"

export async function GET(
  request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await context.params
  return forwardOperatorAssessmentRuns(request, id)
}
