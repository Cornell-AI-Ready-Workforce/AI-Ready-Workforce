import { forwardOperatorResearchExportJob } from "@/app/api/operator/_lib/proxy"

export async function GET(
  request: Request,
  context: { params: Promise<{ id: string; runId: string; jobId: string }> },
): Promise<Response> {
  const { id, runId, jobId } = await context.params
  return forwardOperatorResearchExportJob(request, id, runId, jobId, true)
}
