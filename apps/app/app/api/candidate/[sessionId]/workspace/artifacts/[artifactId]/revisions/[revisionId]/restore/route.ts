import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

export const POST = createCandidateRouteHandler<{
  sessionId: string
  artifactId: string
  revisionId: string
}>(({ artifactId, revisionId }) =>
  `workspace/artifacts/${encodeURIComponent(artifactId)}/revisions/${encodeURIComponent(revisionId)}/restore`,
)
