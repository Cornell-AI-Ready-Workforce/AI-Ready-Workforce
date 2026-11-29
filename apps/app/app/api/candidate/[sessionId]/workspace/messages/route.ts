import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"

export const GET = createCandidateRouteHandler("workspace/messages")
export const POST = createCandidateRouteHandler("workspace/messages")
