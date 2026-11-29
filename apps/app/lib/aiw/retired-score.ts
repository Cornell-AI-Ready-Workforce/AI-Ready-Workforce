import { AiwApiError } from "@/lib/aiw/types"

// L539, L541-2: a read of a stored score of any protocol other than steps_v1 answers 409 with this
// error_code. The state is final, so candidate surfaces show the message below
// and never poll or retry.
export const SCORING_PROTOCOL_RETIRED = "scoring_protocol_retired"

export const FEEDBACK_RETIRED_MESSAGE = "Feedback for this session is no longer available."

export function isScoringProtocolRetired(error: unknown): boolean {
  return error instanceof AiwApiError && error.status === 409 && error.errorCode === SCORING_PROTOCOL_RETIRED
}
