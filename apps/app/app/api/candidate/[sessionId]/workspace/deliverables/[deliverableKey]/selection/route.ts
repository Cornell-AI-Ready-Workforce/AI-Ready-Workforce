import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

export const PUT = createCandidateRouteHandler<{
  sessionId: string
  deliverableKey: string
}>(
  ({ deliverableKey }) =>
    `workspace/deliverables/${encodeURIComponent(deliverableKey)}/selection`,
)
