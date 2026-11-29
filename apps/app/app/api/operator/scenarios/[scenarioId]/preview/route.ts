import { forwardPortal } from "@/lib/aiw/portal-bff"

export async function POST(request: Request, { params }: { params: Promise<{ scenarioId: string }> }): Promise<Response> {
  const { scenarioId } = await params
  return forwardPortal(request, `/v1/operator/scenario-library/task-families/${encodeURIComponent(scenarioId)}/preview-session`, {
    operator: true,
    assessmentLaunch: true,
  })
}
