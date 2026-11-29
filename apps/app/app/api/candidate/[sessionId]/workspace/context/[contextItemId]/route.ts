import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

export const DELETE = createCandidateRouteHandler<{
  sessionId: string
  contextItemId: string
}>(({ contextItemId }) => `workspace/context/${encodeURIComponent(contextItemId)}`)
