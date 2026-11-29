import { forwardOperatorResearchExport } from "@/app/api/operator/_lib/proxy"

export async function POST(
  request: Request,
  context: { params: Promise<{ id: string; runId: string; kind: string }> },
): Promise<Response> {
  const { id, runId, kind } = await context.params
  return forwardOperatorResearchExport(request, id, runId, kind)
}
