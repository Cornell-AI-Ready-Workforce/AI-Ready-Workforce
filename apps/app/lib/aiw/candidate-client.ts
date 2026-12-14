import type { components } from "@/lib/aiw/api-schema"
import { getCsrfToken } from "@/lib/aiw/csrf"
import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceArtifactListResponse,
  CandidateWorkspaceArtifactRevisionCreateInput,
  CandidateWorkspaceArtifactRevisionCreateResponse,
  CandidateWorkspaceArtifactRevisionListResponse,
  CandidateWorkspaceArtifactRevisionRestoreInput,
  CandidateWorkspaceAssistantTurnCancelResponse,
  CandidateWorkspaceAssistantTurnResponse,
  CandidateWorkspaceConversationResponse,
  CandidateWorkspaceContextItem,
  CandidateWorkspaceContextItemCreateInput,
  CandidateWorkspaceContextItemListResponse,
  CandidateWorkspaceDictationTranscription,
  CandidateWorkspaceDeliverableProgress,
  CandidateWorkspaceMessage,
  CandidateWorkspaceMessageCreateMetadata,
  CandidateWorkspaceMessageListResponse,
  CandidateWorkspaceProgressResponse,
  FeedbackChatState,
  FeedbackChatExchange,
} from "@/lib/aiw/types"

// C7: the candidate client reports whether the served feedback instance rendered.
export type FeedbackDisplayReport =
  | { outcome: "displayed" }
  | { outcome: "failed"; failure_code: string }

// The fields a refused artifact save carries beside its error code: a deck
// refusal (deck_html_invalid) names its rule, element and op; an output
// refusal (output_html_invalid) also the failing attribute or value
// (rule_detail) and the nearest allowed token or tag (hint).
export type CandidateSaveRefusal = {
  errorDetail: string | null
  rule: string | null
  elementId: string | null
  opKind: string | null
  ruleDetail: string | null
  hint: string | null
}

// The trigger the server records on a detail read's open event.
export type CandidateWorkspaceArtifactOpenTrigger = "candidate" | "assistant_update"

// POST .../views body; the endpoint answers 204 with no body.
export type CandidateWorkspaceArtifactViewInput = components["schemas"]["CandidateWorkspaceArtifactViewCreate"]
export type CandidateWorkspaceArtifactViewMode = CandidateWorkspaceArtifactViewInput["view_mode"]

// L607: a turn still running after the POST's wait answers 202 with this body;
// it ends on the server. Declared here because lib/aiw/types.ts is at its size cap.
export type AssistantTurnRunningResponse = components["schemas"]["CandidateWorkspaceAssistantTurnRunningResponse"]

export class CandidateApiError extends Error {
  status: number
  errorCode: string
  currentRevision: CandidateWorkspaceArtifact["latest_revision"]
  errorDetail: string | null
  rule: string | null
  elementId: string | null
  opKind: string | null
  ruleDetail: string | null
  hint: string | null

  constructor(
    message: string,
    status: number,
    errorCode: string,
    currentRevision: CandidateWorkspaceArtifact["latest_revision"] = null,
    refusal: Partial<CandidateSaveRefusal> = {},
  ) {
    super(message)
    this.name = "CandidateApiError"
    this.status = status
    this.errorCode = errorCode
    this.currentRevision = currentRevision
    this.errorDetail = refusal.errorDetail ?? null
    this.rule = refusal.rule ?? null
    this.elementId = refusal.elementId ?? null
    this.opKind = refusal.opKind ?? null
    this.ruleDetail = refusal.ruleDetail ?? null
    this.hint = refusal.hint ?? null
  }
}

function payloadText(value: unknown): string | null {
  return typeof value === "string" ? value : null
}

// WS19 P-2/P-3: past the attempt deadline every candidate mutation 409s with this
// marker. On the JSON-client seams it arrives as a CandidateApiError error_code
// (the candidate proxy preserves it); on the submit server action it arrives as a
// plain detail string — hence both the code constant and the string check.
export const CANDIDATE_SESSION_TIME_EXPIRED_ERROR_CODE = "candidate_session_time_expired"

// A link refused because another deliverable already holds the file.
export const CANDIDATE_DELIVERABLE_ARTIFACT_INELIGIBLE_ERROR_CODE =
  "candidate_workspace_deliverable_artifact_ineligible"

// Card 71: a submit refused because a slot has no linked file, or because two
// slots hold one file. On the submit server action each arrives as a plain
// detail string, like the time-expired marker.
export const CANDIDATE_DELIVERABLE_UNLINKED_ERROR_CODE = "candidate_workspace_deliverable_unlinked"
export const CANDIDATE_DELIVERABLE_DUPLICATE_ERROR_CODE = "candidate_workspace_deliverable_duplicate"

// A submit refused because a file or a link changed while it ran. It arrives as
// a plain detail string on the submit server action; the candidate sees
// CANDIDATE_REQUEST_FAILED_MESSAGE in its place.
export const CANDIDATE_WORKSPACE_CHANGED_DURING_SUBMIT_ERROR_CODE = "workspace_revision_changed_during_submit"

// The candidate proxy's default failure detail.
export const CANDIDATE_REQUEST_FAILED_MESSAGE = "The workspace request could not be completed."

export function isCandidateSessionTimeExpired(error: unknown): boolean {
  return (
    error instanceof CandidateApiError &&
    error.status === 409 &&
    error.errorCode === CANDIDATE_SESSION_TIME_EXPIRED_ERROR_CODE
  )
}

// L743: while the timer is paused the server refuses every candidate write with
// this code, for example a write from a second tab that still shows the
// workspace. The workspace re-reads its state and shows the paused page.
export const CANDIDATE_SESSION_PAUSED_ERROR_CODE = "candidate_session_paused"
// The submit server action returns this detail as a plain string.
export const CANDIDATE_SESSION_SUBMIT_PAUSED_ERROR_CODE = "candidate_session_submit_paused"

export function isCandidateSessionPaused(error: unknown): boolean {
  return (
    error instanceof CandidateApiError &&
    error.status === 409 &&
    error.errorCode === CANDIDATE_SESSION_PAUSED_ERROR_CODE
  )
}

// The clock after a pause or a resume. Declared here because lib/aiw/types.ts
// is at its size cap.
export type SessionTimebox = components["schemas"]["SessionTimeboxResponse"]

// A GET that never answers would stop the workspace poll: each interval tick
// joins the running fetch, so no failure is ever counted. Reads therefore give
// up after this deadline with a TimeoutError, which the poll treats as
// transient. Writes keep only the caller's signal, because an assistant turn or
// a transcription can run longer.
const CANDIDATE_READ_TIMEOUT_MS = 15_000

type CandidateRequestOptions = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE"
  body?: unknown
  signal?: AbortSignal
  idempotencyKey?: boolean
  // The W3C traceparent of the browser action this request belongs to.
  traceParent?: string
}

// The browser floor (Chrome 111, Firefox 111, Safari 16.4) has no
// AbortSignal.any, and Chrome before 124 times out AbortSignal.timeout with an
// AbortError, so the deadline and the caller's signal are linked by hand.
async function withReadDeadline<T>(
  callerSignal: AbortSignal | undefined,
  read: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  const controller = new AbortController()
  const deadline = new DOMException("signal timed out", "TimeoutError")
  const timer = setTimeout(() => controller.abort(deadline), CANDIDATE_READ_TIMEOUT_MS)
  const abortWithCaller = () => controller.abort(callerSignal?.reason)
  if (callerSignal?.aborted) abortWithCaller()
  callerSignal?.addEventListener("abort", abortWithCaller, { once: true })
  try {
    return await read(controller.signal)
  } catch (error) {
    // Rethrow the deadline itself: a fetch may reject an aborted read with a
    // generic AbortError instead of the signal's reason.
    throw controller.signal.reason === deadline ? deadline : error
  } finally {
    clearTimeout(timer)
    callerSignal?.removeEventListener("abort", abortWithCaller)
  }
}

export class CandidateApiClient {
  private sessionId: string

  constructor(sessionId: string) {
    this.sessionId = sessionId
  }

  private baseUrl(path: string): string {
    return `/api/candidate/${this.sessionId}/${path}`
  }

  private request<T>(path: string, options: CandidateRequestOptions = {}): Promise<T> {
    if ((options.method ?? "GET") !== "GET") return this.send<T>(path, options)
    return withReadDeadline(options.signal, (signal) => this.send<T>(path, { ...options, signal }))
  }

  private async send<T>(path: string, options: CandidateRequestOptions): Promise<T> {
    const method = options.method ?? "GET"
    const headers: Record<string, string> = {}
    const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData

    if (method !== "GET") {
      const csrf = getCsrfToken(this.sessionId)
      if (csrf) {
        headers["X-CSRF-Token"] = csrf
      }
    }

    if (!isFormData && options.body !== undefined) {
      headers["Content-Type"] = "application/json"
    }

    if (options.idempotencyKey) {
      headers["Idempotency-Key"] = crypto.randomUUID()
    }

    if (options.traceParent) {
      headers.traceparent = options.traceParent
    }

    const response = await fetch(this.baseUrl(path), {
      method,
      headers,
      signal: options.signal,
      body:
        options.body === undefined
          ? undefined
          : isFormData
            ? (options.body as FormData)
            : JSON.stringify(options.body),
    })

    if (!response.ok) {
      let payload: {
        detail?: string
        error_code?: string
        current_revision?: CandidateWorkspaceArtifact["latest_revision"]
        error_detail?: unknown
        rule?: unknown
        element_id?: unknown
        op_kind?: unknown
        rule_detail?: unknown
        hint?: unknown
      } = {}
      try {
        payload = await response.json()
      } catch {
        // ignore parse errors
      }
      throw new CandidateApiError(
        payload.detail ?? `Request failed (${response.status})`,
        response.status,
        payload.error_code ?? "unknown_error",
        payload.current_revision ?? null,
        {
          errorDetail: payloadText(payload.error_detail),
          rule: payloadText(payload.rule),
          elementId: payloadText(payload.element_id),
          opKind: payloadText(payload.op_kind),
          ruleDetail: payloadText(payload.rule_detail),
          hint: payloadText(payload.hint),
        },
      )
    }

    if (response.status === 204) return undefined as T
    return (await response.json()) as T
  }

  async listWorkspaceArtifacts(signal?: AbortSignal, traceParent?: string): Promise<CandidateWorkspaceArtifactListResponse> {
    return this.request<CandidateWorkspaceArtifactListResponse>("workspace/artifacts", { signal, traceParent })
  }

  // `openTrigger: "assistant_update"` marks an automatic re-read of the open
  // file when a newer revision appears, so the server records that open apart
  // from a candidate click. A click sends "candidate" or no trigger (the
  // server default).
  async getWorkspaceArtifact(
    artifactId: string,
    options: { signal?: AbortSignal; openTrigger?: CandidateWorkspaceArtifactOpenTrigger; traceParent?: string } = {},
  ): Promise<CandidateWorkspaceArtifact> {
    const query = options.openTrigger ? `?open_trigger=${options.openTrigger}` : ""
    return this.request<CandidateWorkspaceArtifact>(
      `workspace/artifacts/${encodeURIComponent(artifactId)}${query}`,
      { signal: options.signal, traceParent: options.traceParent },
    )
  }

  // Records a view mode the candidate switched to and the revision it shows.
  async recordWorkspaceArtifactView(
    artifactId: string,
    input: CandidateWorkspaceArtifactViewInput,
  ): Promise<void> {
    return this.request<void>(
      `workspace/artifacts/${encodeURIComponent(artifactId)}/views`,
      { method: "POST", body: input },
    )
  }

  async listWorkspaceArtifactRevisions(
    artifactId: string,
    signal?: AbortSignal,
    traceParent?: string,
  ): Promise<CandidateWorkspaceArtifactRevisionListResponse> {
    return this.request<CandidateWorkspaceArtifactRevisionListResponse>(
      `workspace/artifacts/${encodeURIComponent(artifactId)}/revisions`,
      { signal, traceParent },
    )
  }

  async saveWorkspaceArtifactRevision(
    artifactId: string,
    input: CandidateWorkspaceArtifactRevisionCreateInput,
    traceParent?: string,
  ): Promise<CandidateWorkspaceArtifactRevisionCreateResponse> {
    return this.request<CandidateWorkspaceArtifactRevisionCreateResponse>(
      `workspace/artifacts/${encodeURIComponent(artifactId)}/revisions`,
      { method: "POST", body: input, traceParent },
    )
  }

  async restoreWorkspaceArtifactRevision(
    artifactId: string,
    revisionId: string,
    input: CandidateWorkspaceArtifactRevisionRestoreInput,
  ): Promise<CandidateWorkspaceArtifactRevisionCreateResponse> {
    return this.request<CandidateWorkspaceArtifactRevisionCreateResponse>(
      `workspace/artifacts/${encodeURIComponent(artifactId)}/revisions/${encodeURIComponent(revisionId)}/restore`,
      { method: "POST", body: input },
    )
  }

  async getWorkspaceConversation(signal?: AbortSignal, traceParent?: string): Promise<CandidateWorkspaceConversationResponse> {
    return this.request<CandidateWorkspaceConversationResponse>("workspace/conversation", { signal, traceParent })
  }

  async listWorkspaceMessages(signal?: AbortSignal): Promise<CandidateWorkspaceMessageListResponse> {
    return this.request<CandidateWorkspaceMessageListResponse>("workspace/messages", { signal })
  }

  async listWorkspaceContext(signal?: AbortSignal): Promise<CandidateWorkspaceContextItemListResponse> {
    return this.request<CandidateWorkspaceContextItemListResponse>("workspace/context", { signal })
  }

  async addWorkspaceContext(
    input: CandidateWorkspaceContextItemCreateInput,
  ): Promise<CandidateWorkspaceContextItem> {
    return this.request<CandidateWorkspaceContextItem>("workspace/context", {
      method: "POST",
      body: input,
    })
  }

  async removeWorkspaceContext(contextItemId: string): Promise<CandidateWorkspaceContextItem> {
    return this.request<CandidateWorkspaceContextItem>(
      `workspace/context/${encodeURIComponent(contextItemId)}`,
      { method: "DELETE" },
    )
  }

  async transcribeWorkspaceDictation(
    audio: Blob,
    durationMs: number,
  ): Promise<CandidateWorkspaceDictationTranscription> {
    const body = new FormData()
    body.append("duration_ms", String(durationMs))
    const extension = audio.type.includes("mp4")
      ? "m4a"
      : audio.type.includes("ogg")
        ? "ogg"
        : "webm"
    body.append("file", audio, `workspace-dictation.${extension}`)
    return this.request<CandidateWorkspaceDictationTranscription>(
      "workspace/dictation/transcribe",
      { method: "POST", body },
    )
  }

  async postWorkspaceMessage(
    body: string,
    metadata?: CandidateWorkspaceMessageCreateMetadata,
    traceParent?: string,
    attachedArtifactIds?: string[],
  ): Promise<CandidateWorkspaceMessage> {
    return this.request<CandidateWorkspaceMessage>("workspace/messages", {
      method: "POST",
      body: {
        body,
        ...(metadata ? { metadata } : {}),
        ...(attachedArtifactIds?.length ? { attached_artifact_ids: attachedArtifactIds } : {}),
      },
      traceParent,
    })
  }

  async assistantTurn(
    requestMessageId: string,
    retryOfAssistantTurnId?: string,
    traceParent?: string,
  ): Promise<CandidateWorkspaceAssistantTurnResponse | AssistantTurnRunningResponse> {
    return this.request<CandidateWorkspaceAssistantTurnResponse | AssistantTurnRunningResponse>("workspace/assistant/turn", {
      method: "POST",
      body: {
        request_message_id: requestMessageId,
        ...(retryOfAssistantTurnId
          ? { retry_of_assistant_turn_id: retryOfAssistantTurnId }
          : {}),
      },
      traceParent,
    })
  }

  async cancelAssistantTurn(
    requestMessageId: string,
    retryOfAssistantTurnId?: string,
  ): Promise<CandidateWorkspaceAssistantTurnCancelResponse> {
    return this.request<CandidateWorkspaceAssistantTurnCancelResponse>(
      "workspace/assistant/turn/cancel",
      {
        method: "POST",
        body: {
          request_message_id: requestMessageId,
          ...(retryOfAssistantTurnId
            ? { retry_of_assistant_turn_id: retryOfAssistantTurnId }
            : {}),
        },
      },
    )
  }

  async getWorkspaceProgress(signal?: AbortSignal, traceParent?: string): Promise<CandidateWorkspaceProgressResponse> {
    return this.request<CandidateWorkspaceProgressResponse>("workspace/progress", { signal, traceParent })
  }

  async selectWorkspaceDeliverable(
    deliverableKey: string,
    artifactId: string | null,
  ): Promise<CandidateWorkspaceDeliverableProgress> {
    return this.request<CandidateWorkspaceDeliverableProgress>(
      `workspace/deliverables/${encodeURIComponent(deliverableKey)}/selection`,
      { method: "PUT", body: { artifact_id: artifactId } },
    )
  }

  async ingestEvents(
    events: Array<{ event_type: string; payload: Record<string, unknown> }>
  ): Promise<{ accepted: number }> {
    return this.request<{ accepted: number }>("events", {
      method: "POST",
      body: { events },
      idempotencyKey: true,
    })
  }

  // L743: the server owns the clock; each answer is the clock after the change.
  async pauseTimebox(): Promise<SessionTimebox> {
    return this.request<SessionTimebox>("timebox/pause", { method: "POST" })
  }

  async resumeTimebox(): Promise<SessionTimebox> {
    return this.request<SessionTimebox>("timebox/resume", { method: "POST" })
  }

  async reportFeedbackDisplay(instanceId: string, report: FeedbackDisplayReport): Promise<void> {
    return this.request<void>(`feedback-instance/${encodeURIComponent(instanceId)}/displayed`, {
      method: "POST",
      body: report,
    })
  }

  async getFeedbackChat(signal?: AbortSignal): Promise<FeedbackChatState> {
    return this.request<FeedbackChatState>("feedback-chat", { signal })
  }

  async sendFeedbackChatMessage(text: string): Promise<FeedbackChatExchange> {
    return this.request<FeedbackChatExchange>("feedback-chat/messages", {
      method: "POST",
      body: { text },
    })
  }
}
