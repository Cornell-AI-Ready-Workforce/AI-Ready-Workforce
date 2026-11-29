// The API client's fetch rejected after the request URL parsed: the API could
// not be reached. The score wait retries it (lib/aiw/score-wait-read.ts). A
// malformed base URL or a programming TypeError is not one. The message stays
// the fetch error's, so callers that show it see no change.
export class AiwTransportError extends Error {
  constructor(cause: unknown) {
    super(cause instanceof Error ? cause.message : String(cause), { cause })
    this.name = "AiwTransportError"
  }
}
