import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

const handler = createCandidateRouteHandler<{ sessionId: string; artifactId: string }>(
  ({ artifactId }) => `workspace/artifacts/${encodeURIComponent(artifactId)}/revisions`,
)

export const GET = handler
export const POST = handler
