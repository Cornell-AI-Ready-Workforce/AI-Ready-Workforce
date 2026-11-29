import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

export const POST = createCandidateRouteHandler<{ sessionId: string; instanceId: string }>(
  ({ instanceId }) => `feedback-instance/${encodeURIComponent(instanceId)}/displayed`,
)
