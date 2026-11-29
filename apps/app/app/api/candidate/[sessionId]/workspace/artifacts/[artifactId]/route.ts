import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

export const GET = createCandidateRouteHandler<{ sessionId: string; artifactId: string }>(
  ({ artifactId }) => `workspace/artifacts/${encodeURIComponent(artifactId)}`
)
