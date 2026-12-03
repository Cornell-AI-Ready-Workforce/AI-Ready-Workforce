import type { EmployeeLinkContext, OrgPublicResponse, OrgStaffListResponse, OrgDashboardResponse, StaffSetupContext } from "./types"
import "server-only"

import type { components } from "@/lib/aiw/api-schema"
import {
  type ApiErrorShape,
  type AuthTokenResponse,
  type CandidateScoringPreflightResponse,
  type CurrentUserSession,
  type FeedbackReactionRequest,
  type FeedbackReactionResponse,
  type AssessmentDebrief,
  type AuthenticatedAssessmentLaunchResponse,
  type JobStatus,
  AiwApiError,
  type AiwRole,
  type SelfAssessmentRequest,
  type SelfAssessmentStatus,
  type SelfReflectionRequest,
  type SelfReflectionStatus,
  type SessionRecord,
  type StudyEntryResponse,
  type SessionEventsListResponse,
} from "@/lib/aiw/types"
import { AiwTransportError } from "@/lib/aiw/transport-error"

type SessionDetail = SessionRecord & Pick<components["schemas"]["SessionDetail"], "scenario_slug" | "task_prompt">

function requiredEnv(name: string): string {
  const value = process.env[name]
  if (!value || !value.trim()) {
    throw new Error(`Missing required environment variable: ${name}`)
  }
  return value.trim()
}

function normalizeBaseUrl(value: string): string {
  return value.endsWith("/") ? value.slice(0, -1) : value
}

export interface AiwClientConfig {
  baseUrl: string
  bootstrapToken: string
  organizationId: string
  adminUserId: string
  candidateUserId: string
}

export class AiwApiClient {
  readonly config: AiwClientConfig

  constructor(config: AiwClientConfig) {
    this.config = config
  }

  async getOrgPublic(slug: string): Promise<OrgPublicResponse> {
    return this.request(`/v1/org-portal/public?${new URLSearchParams({ slug })}`, { timeoutMs: 10000 })
  }

  async inspectEmployeeLink(token: string, orgSlug: string, forwardedFor?: string): Promise<EmployeeLinkContext> {
    return this.request("/v1/employee-links/inspect", { method: "POST", body: { token }, headers: { "x-aiw-org-slug": orgSlug }, forwardedFor, timeoutMs: 10000 })
  }

  async inspectStaffSetup(token: string, orgSlug: string, forwardedFor?: string): Promise<StaffSetupContext> {
    return this.request("/v1/staff-auth/setup/inspect", { method: "POST", body: { token }, headers: { "x-aiw-org-slug": orgSlug }, forwardedFor, timeoutMs: 10000 })
  }

  async getOrgPortalStaff(token: string, orgSlug: string): Promise<OrgStaffListResponse> {
    return this.request("/v1/org-portal/staff", { token, headers: { "x-aiw-org-slug": orgSlug }, timeoutMs: 10000 })
  }

  async getOrgPortalDashboard(token: string, orgSlug: string, range: 7 | 30 | 90, group?: string): Promise<OrgDashboardResponse> {
    return this.request(`/v1/org-portal/dashboard?${new URLSearchParams({ range: String(range), ...(group ? { group } : {}) })}`, { token, headers: { "x-aiw-org-slug": orgSlug }, timeoutMs: 10000 })
  }

  private async request<T>(
    path: string,
    options: {
      method?: "GET" | "POST" | "PATCH" | "PUT"
      token?: string
      body?: Record<string, unknown>
      headers?: Record<string, string>
      forwardedFor?: string
      timeoutMs?: number
    } = {},
  ): Promise<T> {
    const method = options.method ?? "GET"
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      ...(options.headers ?? {}),
    }
    if (options.token) {
      headers.Authorization = `Bearer ${options.token}`
    }
    if (options.forwardedFor) {
      headers["X-Forwarded-For"] = options.forwardedFor
    }

    // Built outside the fetch catch: a body that cannot be serialized is not a lost connection.
    const url = `${this.config.baseUrl}${path}`
    const init: RequestInit = {
      method,
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
      signal: options.timeoutMs ? AbortSignal.timeout(options.timeoutMs) : undefined,
    }
    let response: Response
    try {
      response = await fetch(url, init)
    } catch (error) {
      // A base URL with no http(s) scheme, or one that does not parse, is a
      // configuration error, not a lost connection.
      throw /^https?:\/\//i.test(url) && URL.canParse(url) ? new AiwTransportError(error) : error
    }

    if (!response.ok) {
      let payload: ApiErrorShape = {}
      try {
        payload = (await response.json()) as ApiErrorShape
      } catch {
        payload = {}
      }
      const detail = payload.error_detail ?? payload.detail ?? `Request failed (${response.status})`
      const errorCode = payload.error_code ?? "unknown_error"
      const requestId = payload.request_id ?? response.headers.get("x-request-id")
      throw new AiwApiError(`${errorCode}: ${detail}`, {
        status: response.status,
        errorCode,
        errorDetail: detail,
        requestId,
      })
    }

    return (await response.json()) as T
  }

  async issueToken(
    role: AiwRole,
    userId: string,
    options?: {
      organizationId?: string
      expiresInSeconds?: number
    },
  ): Promise<AuthTokenResponse> {
    return this.request<AuthTokenResponse>("/v1/auth/token", {
      method: "POST",
      headers: { "X-Bootstrap-Token": this.config.bootstrapToken },
      body: {
        role,
        user_id: userId,
        organization_id: options?.organizationId ?? this.config.organizationId,
        expires_in_seconds: options?.expiresInSeconds ?? 3600,
      },
    })
  }

  // Unauthenticated external-panel front door: a Qualtrics/CloudResearch
  // participant lands on `/` with three pseudonymous ids, which we exchange for a
  // resumable launch (201 new / 200 resume). Rate limiting is by client IP, so we
  // forward it when the caller supplies one, mirroring launchAssessment.
  async studyEntry(
    payload: {
      participantId: string
      assignmentId: string
      projectId: string
      orgSlug?: string
    },
    forwardedFor?: string,
  ): Promise<StudyEntryResponse> {
    return this.request<StudyEntryResponse>("/v1/assessment-study-entry", {
      method: "POST",
      forwardedFor,
      body: {
        participant_id: payload.participantId,
        assignment_id: payload.assignmentId,
        project_id: payload.projectId,
        ...(payload.orgSlug ? { org_slug: payload.orgSlug } : {}),
      },
    })
  }

  async openEntry(
    payload: { visitorId: string; orgSlug?: string; viewVersion?: string },
    forwardedFor?: string,
  ): Promise<StudyEntryResponse> {
    return this.request<StudyEntryResponse>("/v1/assessment-open-entry", {
      method: "POST",
      forwardedFor,
      body: {
        visitor_id: payload.visitorId,
        ...(payload.orgSlug ? { org_slug: payload.orgSlug } : {}),
        ...(payload.viewVersion ? { view_version: payload.viewVersion } : {}),
      },
    })
  }

  async getOpenEntryView(
    { visitorId, orgSlug }: { visitorId: string | null; orgSlug: string | null },
    forwardedFor?: string,
  ): Promise<components["schemas"]["OpenEntryView"]> {
    return this.request("/v1/assessment-open-entry", {
      forwardedFor,
      headers: {
        ...(visitorId ? { "x-aiw-open-visitor": visitorId } : {}),
        ...(orgSlug ? { "x-aiw-org-slug": orgSlug } : {}),
      },
    })
  }

  async getCurrentStaffSession(token: string, orgSlug: string): Promise<CurrentUserSession> {
    return this.request<CurrentUserSession>("/v1/auth/session", {
      token,
      headers: { "X-AIW-Org-Slug": orgSlug },
    })
  }

  async launchAssessment(
    token: string,
    forwardedFor?: string,
    orgSlug?: string,
  ): Promise<AuthenticatedAssessmentLaunchResponse> {
    return this.request<AuthenticatedAssessmentLaunchResponse>("/v1/assessment-launch", {
      method: "POST",
      forwardedFor,
      headers: orgSlug ? { "x-aiw-org-slug": orgSlug } : undefined,
      timeoutMs: 10000,
      body: { token },
    })
  }

  async getAssessmentDebrief(token: string, sessionId: string): Promise<AssessmentDebrief> {
    return this.request<AssessmentDebrief>(`/v1/assessment-sessions/${sessionId}/debrief`, { token })
  }

  // ADR 0026 D103: the candidate's answer to the usefulness question, in both
  // arms. 201 on success; a 409 "feedback_reaction_already_recorded" means it is
  // already captured (the caller treats that as done).
  async submitFeedbackReaction(
    token: string,
    sessionId: string,
    payload: FeedbackReactionRequest,
  ): Promise<FeedbackReactionResponse> {
    return this.request<FeedbackReactionResponse>(
      `/v1/assessment-sessions/${sessionId}/feedback-reaction`,
      {
        method: "POST",
        token,
        body: { usefulness: payload.usefulness },
      },
    )
  }

  async getSelfAssessment(token: string, sessionId: string): Promise<SelfAssessmentStatus> {
    return this.request<SelfAssessmentStatus>(`/v1/assessment-sessions/${sessionId}/self-assessment`, { token })
  }

  async submitSelfAssessment(
    token: string,
    sessionId: string,
    payload: SelfAssessmentRequest,
  ): Promise<SelfAssessmentStatus> {
    return this.request<SelfAssessmentStatus>(`/v1/assessment-sessions/${sessionId}/self-assessment`, {
      method: "POST",
      token,
      body: { rating: payload.rating, comment: payload.comment ?? null },
    })
  }

  // Between-task self-reflection (pilot RCT). Same candidate-gated JWT as the
  // debrief read: GET returns the four dimensions plus whatever is already
  // recorded; POST records the two answers once.
  async getSelfReflection(token: string, sessionId: string): Promise<SelfReflectionStatus> {
    return this.request<SelfReflectionStatus>(`/v1/assessment-sessions/${sessionId}/self-reflection`, {
      token,
    })
  }

  async submitSelfReflection(
    token: string,
    sessionId: string,
    payload: SelfReflectionRequest,
  ): Promise<SelfReflectionStatus> {
    return this.request<SelfReflectionStatus>(`/v1/assessment-sessions/${sessionId}/self-reflection`, {
      method: "POST",
      token,
      body: { did_well: payload.did_well, improve_next: payload.improve_next },
    })
  }

  async getSession(token: string, sessionId: string): Promise<SessionDetail> {
    return this.request<SessionDetail>(`/v1/sessions/${sessionId}`, { token })
  }

  async ingestEvents(token: string, sessionId: string, events: Array<{ event_type: string; payload: Record<string, unknown> }>): Promise<void> {
    await this.request(`/v1/sessions/${sessionId}/events`, {
      method: "POST",
      token,
      body: { events },
    })
  }

  async listSessionEvents(
    token: string,
    sessionId: string,
    options?: {
      limit?: number
      cursor?: number
      eventType?: string
    },
  ): Promise<SessionEventsListResponse> {
    const params = new URLSearchParams()
    if (typeof options?.limit === "number") {
      params.set("limit", String(options.limit))
    }
    if (typeof options?.cursor === "number") {
      params.set("cursor", String(options.cursor))
    }
    if (options?.eventType) {
      params.set("event_type", options.eventType)
    }
    const query = params.toString()
    const path = query ? `/v1/sessions/${sessionId}/events?${query}` : `/v1/sessions/${sessionId}/events`
    return this.request<SessionEventsListResponse>(path, { token })
  }

  async preflightCandidateScoring(token: string, sessionId: string): Promise<CandidateScoringPreflightResponse> {
    return this.request<CandidateScoringPreflightResponse>(`/v1/sessions/${sessionId}/score-preflight`, { token })
  }

  async getJobStatus(token: string, jobId: string): Promise<JobStatus> {
    return this.request<JobStatus>(`/v1/jobs/${jobId}`, { token })
  }

  // Resolve a session's latest scoring job by session id (not job id) so the
  // candidate debrief can recover the scoring state when the score_job_id query
  // param was dropped. Throws AiwApiError 404 when the session has no score job.
  async getSessionScoringJob(token: string, sessionId: string): Promise<JobStatus> {
    return this.request<JobStatus>(`/v1/sessions/${sessionId}/scoring-job`, { token })
  }
}

export function createAiwClientFromEnv(): AiwApiClient {
  const config: AiwClientConfig = {
    baseUrl: normalizeBaseUrl(requiredEnv("AIW_API_BASE_URL")),
    get bootstrapToken() {
      return requiredEnv("AIW_BOOTSTRAP_TOKEN")
    },
    get organizationId() {
      return requiredEnv("AIW_DEV_ORGANIZATION_ID")
    },
    get adminUserId() {
      return requiredEnv("AIW_DEV_ADMIN_USER_ID")
    },
    get candidateUserId() {
      return requiredEnv("AIW_DEV_CANDIDATE_USER_ID")
    },
  }
  return new AiwApiClient(config)
}
