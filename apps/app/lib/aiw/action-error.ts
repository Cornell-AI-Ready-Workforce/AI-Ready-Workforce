import { unstable_rethrow } from "next/navigation"

import { AiwApiError } from "@/lib/aiw/types"

export interface ClassifiedActionError {
  errorCode: string | null
  errorDetail: string
  requestId: string | null
}

export function classifyActionError(error: unknown): ClassifiedActionError {
  unstable_rethrow(error)
  if (error instanceof AiwApiError) {
    return {
      errorCode: error.errorCode,
      errorDetail: error.errorDetail,
      requestId: error.requestId,
    }
  }
  if (error instanceof Error) {
    return { errorCode: null, errorDetail: error.message, requestId: null }
  }
  return { errorCode: null, errorDetail: "Unknown error", requestId: null }
}
