import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

export const POST = createCandidateRouteHandler<{ sessionId: string; artifactId: string }>(
  ({ artifactId }) => `workspace/artifacts/${encodeURIComponent(artifactId)}/views`,
)
