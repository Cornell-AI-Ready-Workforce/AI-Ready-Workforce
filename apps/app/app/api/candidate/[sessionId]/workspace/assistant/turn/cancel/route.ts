import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

export const POST = createCandidateRouteHandler<{ sessionId: string }>(
  "workspace/assistant/turn/cancel",
)
