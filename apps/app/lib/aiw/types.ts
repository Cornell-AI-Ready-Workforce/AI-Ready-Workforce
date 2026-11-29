import type { components } from "./api-schema"
import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceDeckTransactionCreateInput,
  CandidateWorkspaceOutputTransactionCreateInput,
} from "./workspace-artifact-types"

type ApiSchemas = components["schemas"]

// Split out at the file size limit.
export * from "./workspace-artifact-types"

export type EmployeeLinkContext = ApiSchemas["EmployeeLinkContext"]

export type AiwRole = "admin" | "hiring_manager" | "hiring_specialist" | "developer" | "candidate"
export type AiwStaffRole = Exclude<AiwRole, "candidate">
export type OrgStaffRole = ApiSchemas["OrgStaffMember"]["role"]
export type StaffSessionRole = AiwRole | OrgStaffRole

export const STAFF_ROLE_LABELS: Readonly<Record<AiwStaffRole | OrgStaffRole, string>> = {
  admin: "Org admin",
  org_admin: "Org admin",
  org_staff: "Staff",
  developer: "Developer",
  hiring_manager: "Hiring manager",
  hiring_specialist: "Hiring specialist",
}

export const ADMIN_ROLE: AiwStaffRole = "admin"
export const STAFF_READ_ROLES: AiwStaffRole[] = ["admin", "hiring_manager", "hiring_specialist", "developer"]
export const HIRING_ROLES: AiwStaffRole[] = ["admin", "hiring_manager", "hiring_specialist"]

export type SessionMode = "practice" | "assessment" | "assessment_no_ai" | "assessment_ai_assisted"

// Derived from the OpenAPI schema; shape verified interchangeable with the
// former hand-written interface. Regenerate via `npm run generate:api-types`.
export type AuthTokenResponse = ApiSchemas["AuthTokenResponse"]

// Derived from the OpenAPI schema; shape verified interchangeable with the
// former hand-written interface. Regenerate via `npm run generate:api-types`.
export type JobStatus = ApiSchemas["JobStatus"]

export interface CandidateScoringPreflightResponse {
  status: "ready"
  detail: string
  event_coverage?: number | null
  missing_event_groups: string[]
  expected_event_groups: string[]
}

export interface SloProbeResult {
  status: string
  latency_ms: number
  detail: Record<string, unknown>
}

// ── Platform-operator read surface (WS17 R7b) ────────────────────────────────
// Mirrors the backend contracts exactly (apps/api/app/schemas/operator.py:
// OperatorTenantUsage / OperatorTenantReadError / OperatorTenantRead /
// OperatorTenantFanoutResponse) and the /v1/operator/session shape. Literal
// types stay literal.
export interface OperatorSession {
  subject: string
  actor_type: string
}

export type OperatorTenantIsolationTier = "shared" | "isolated_data" | "dedicated"
export type OperatorTenantStatus = "available" | "unavailable" | "error"

export interface OperatorTenantUsage {
  window_days: 30
  sessions: number
  emails_sent: number
  reports_available: number
}

export interface OperatorTenantReadError {
  code: string
  detail: string
}

export interface OperatorTenantRead {
  assigned_scenario_count?: number
  assigned_scenarios?: AssignedScenario[]
  allowed_email_domain?: string | null
  created_at?: string | null
  /** The organization's lifecycle; `status` is the read's own outcome. */
  organization_status?: "active" | "suspended" | "archived" | null
  staff_count?: number | null
  entered_count?: number | null
  completed_count?: number | null
  last_activity_at?: string | null
  portal_activity_error?: OperatorTenantReadError | null
  organization_id: string
  slug: string
  name: string
  kind: string
  isolation_tier: OperatorTenantIsolationTier | null
  status: OperatorTenantStatus
  health: SloProbeResult | null
  usage: OperatorTenantUsage | null
  error: OperatorTenantReadError | null
}

export interface OperatorTenantFanoutResponse {
  items: OperatorTenantRead[]
  total: number
  offset: number
  limit: number
}

// L541: a list row whose stored score is of a protocol other than steps_v1 has no score.
export type ScoreStatus = "scoring_protocol_retired"

export interface OperatorOrganizationRecentSession {
  id: string
  status: string
  review_status: "awaiting_review" | "in_review" | "review_complete"
  last_scored_at: string | null
  created_at: string
  score_status: ScoreStatus | null
}

export interface OperatorOrganizationActivity {
  active_cases: number
  awaiting_review: number
  in_flight_jobs: number
  scored_session_count: number
  recent_sessions: OperatorOrganizationRecentSession[]
}

export interface OperatorOrganizationActivityRead {
  organization_id: string
  status: OperatorTenantStatus
  activity: OperatorOrganizationActivity | null
  error: OperatorTenantReadError | null
}

export type OperatorSpendMetric = ApiSchemas["OperatorSpendMetric"]
export type OperatorSpendTotal = ApiSchemas["OperatorSpendTotal"]
export type OperatorSpendByCategory = ApiSchemas["OperatorSpendByCategory"]
export type OperatorSpendByModel = ApiSchemas["OperatorSpendByModel"]
export type OperatorSpendDaily = ApiSchemas["OperatorSpendDaily"]
export type OperatorSpendPeriod = ApiSchemas["OperatorSpendPeriod"]
export type OperatorSpendDays = OperatorSpendPeriod["days"]

// The wire contract requires both nullable fields and pairs them with status.
export type OperatorSpendByOrganization = Omit<
  ApiSchemas["OperatorSpendByOrganization"], "status" | "metric" | "error"
> & (
  | { status: "available"; metric: OperatorSpendMetric; error: null }
  | { status: "error"; metric: null; error: ApiSchemas["OperatorTenantReadError"] }
)

export type OperatorSpendResponse = Omit<ApiSchemas["OperatorSpendResponse"], "by_organization"> & {
  by_organization: OperatorSpendByOrganization[]
}

export type AssessmentFormat = "analysis_simulation" | "case_study" | "sql_proficiency" | "facilitator_feedback"

export interface CaseBlueprintSummary {
  workspace_modes: string[]
  deliverable_types: string[]
  rubric_dimension_keys: string[]
  dataset_names: string[]
  part_titles: string[]
}

export interface CaseBlueprintValidation {
  status: "draft" | "validated"
  errors: string[]
  warnings: string[]
  validated_at?: string | null
}

// Derived from the OpenAPI schema; regenerate via `npm run generate:api-types`.
export type MetricSpec = ApiSchemas["MetricSpec"]

export interface CaseSpec {
  id: string
  organization_id: string
  context_pack_id?: string | null
  source_pack_id?: string | null
  title: string
  scenario: string
  artifacts?: Array<Record<string, unknown>>
  metrics?: MetricSpec[]
  allowed_tools?: string[]
  simulator_block_ids?: string[]
  simulator_tool_ids?: string[]
  simulator_template_id?: string | null
  status: string
  version: string
  assessment_format?: AssessmentFormat
  datasets?: CaseDataset[]
  parts?: CasePart[]
  blueprint_summary?: CaseBlueprintSummary
  blueprint_validation?: CaseBlueprintValidation
  created_at?: string
  updated_at?: string
}

export interface CasePart {
  id: string
  title: string
  description: string
  part_type: string
  time_limit_minutes?: number | null
  deliverable_type?: string | null
}

export interface MaterialHint {
  name: string
  hint: string
}

export type FieldProvenance =
  | {
      source: "operator_message" | "operator_edit"
      conversation_id: string
      turn_id: string
      excerpt: string
      recorded_at: string
    }
  | {
      source: "default_applied"
      conversation_id: string
      turn_id: string
      option_id: string
      recorded_at: string
    }
  | {
      source: "derived_from_slot"
      conversation_id: string
      turn_id: string
      source_path: GeneratorConversationSlotKey
      excerpt: string
      recorded_at: string
    }

export type GeneratorConversationSlotKey = "role_focus" | "core_task_description"
export type GeneratorConversationStatus = "collecting" | "summarized" | "sketching" | "generating" | "closed"

export interface PastedDocumentProvenance {
  source: "pasted_document"
  conversation_id: string
  turn_id: string
  recorded_at: string
}

export interface PastedDocument {
  id: string
  raw_text: string
  provenance: PastedDocumentProvenance
}

export interface GeneratorConversationTurn {
  id: string
  content: string
  slot_key: GeneratorConversationSlotKey | null
  option_id: string | null
  used_default: boolean
  pasted_documents: PastedDocument[]
  created_at: string
}

export interface GeneratorSlotState {
  value: string | null
  status: "empty" | "confirmed"
  provenance: Exclude<FieldProvenance, { source: "derived_from_slot" }> | null
}

export interface GeneratorQuestionOption {
  option_id: string
  label: string
  value: string
}

export interface GeneratorNextQuestion {
  slot_key: GeneratorConversationSlotKey
  question_id: string
  prompt: string
  options: GeneratorQuestionOption[]
  allow_free_text: boolean
  free_text_label: string
  free_text_placeholder: string
  default_option_id: string
  default_label: string
}

export interface GeneratorConversation {
  id: string
  organization_id: string
  created_by: string
  business_context_pack_id: string | null
  status: GeneratorConversationStatus
  turns: GeneratorConversationTurn[]
  slots: Record<GeneratorConversationSlotKey, GeneratorSlotState>
  next_question: GeneratorNextQuestion | null
  created_at: string
  updated_at: string
}

export interface GeneratorConversationListResponse {
  items: GeneratorConversation[]
}

export interface GeneratorConversationTurnCreatePayload extends Record<string, unknown> {
  content?: string
  slot_key?: GeneratorConversationSlotKey | null
  option_id?: string | null
  use_default?: boolean
  pasted_documents?: Array<{ raw_text: string }>
}

// WS6 employer intake (business-context pack). Mirrors
// apps/api/app/schemas/intake.py::BusinessContextPack. role_context and
// constraints are open dicts on the backend; read known keys defensively.
export interface BusinessContextPack {
  id: string
  organization_id: string
  name: string
  role_focus: string
  role_context: Record<string, unknown>
  job_description: string
  core_task_description: string
  materials_hints: MaterialHint[]
  examples: string[]
  constraints: Record<string, unknown>
  field_provenance: Record<string, FieldProvenance>
  status: string
  created_at: string
  updated_at: string
}

export interface SessionRecord {
  id: string
  organization_id: string
  task_family_id: string
  candidate_id: string
  status: string
  timebox_state?: "running" | "expired"
  policy: Record<string, unknown> & {
    pilot_type?: string
    pilot_run_id?: string
    pilot_participant_id?: string
    assessment_mode?: string
    assessment_type?: string
    assessment_run_id?: string
    assessment_participant_id?: string
    participant_email?: string
    attempt_mode?: AssessmentAttemptMode
    attempt_group_id?: string
    attempt_index?: number
    attempt_role?: AssessmentAttemptRole
    source_pack_variant?: string
    evidence_only_submission?: boolean
    final_memo_required?: boolean
    score_mode?: string
    core_task_minutes?: number
    assessment_window_minutes?: number
    learning_first?: boolean
    case_stage?: string
    source_session_id?: string
    defense_session_id?: string
    primary_deliverable_id?: string
    primary_deliverable_type?: DeliverableType
    preflight_acknowledged?: boolean
  }
  final_response?: string | null
  created_at?: string
  updated_at?: string
}

// Derived from the OpenAPI schema; regenerate via `npm run generate:api-types`.
export type LLMUsageDiagnostics = ApiSchemas["LLMUsageDiagnostics"]

export interface ReportSummary {
  session_id: string
  session_status: string
  report_available: boolean
  overall_score: number | null
  dimensions: ReportSummaryDimension[]
  needs_human_review: boolean | null
  trigger_codes: string[]
  trigger_count: number
  last_scored_at: string | null
  has_human_review: boolean
  final_score_source: "model" | "human_override" | null
  scoring_version_lock: {
    scorer_version: string
    rubric_version: string
    task_family_version: string
    model_id: string
  } | null
  human_review_status?: "clear" | "required" | HumanReviewStatus | null
  score_diagnostics?: ReportDiagnostic[]
  llm_usage?: LLMUsageDiagnostics
}

export interface ReportSummaryDimension {
  key: string
  score: number
}

export interface ReportDiagnostic {
  event_type: string
  severity: string
  dimension_key: string | null
  message: string
  expected_evidence_event_types: string[]
  source: string
}

export type HumanReviewStatus = "pending" | "approved" | "challenged" | "overridden"

export interface ApiErrorShape {
  detail?: string
  error_code?: string
  error_detail?: string
  request_id?: string
}

export class AiwApiError extends Error {
  status: number
  errorCode: string
  errorDetail: string
  requestId: string | null

  constructor(message: string, options: { status: number; errorCode: string; errorDetail: string; requestId?: string | null }) {
    super(message)
    this.name = "AiwApiError"
    this.status = options.status
    this.errorCode = options.errorCode
    this.errorDetail = options.errorDetail
    this.requestId = options.requestId ?? null
  }
}

export interface CandidateSession {
  next_attempt_session_id?: string | null
  id: string
  organization_id: string
  task_family_id: string
  candidate_id: string
  status: string
  policy: {
    raw_content_opt_in: boolean
    retention_ttl_days: number
    time_limit_minutes: number | null
    assistant_mode?: SessionMode
    candidate_feedback_visibility?: string
    candidate_feedback_visibility_detail?: string
    pilot_type?: string
    pilot_run_id?: string
    pilot_participant_id?: string
    assessment_mode?: string
    assessment_type?: string
    assessment_run_id?: string
    assessment_participant_id?: string
    participant_email?: string
    attempt_mode?: AssessmentAttemptMode
    attempt_group_id?: string
    attempt_index?: number
    attempt_role?: AssessmentAttemptRole
    source_pack_variant?: string
    evidence_only_submission?: boolean
    final_memo_required?: boolean
    score_mode?: string
    core_task_minutes?: number
    assessment_window_minutes?: number
    learning_first?: boolean
    oral_defense_required?: boolean
    oral_required_clip_types?: string[]
    oral_weight?: number
    case_stage?: string
    source_session_id?: string
    defense_session_id?: string
    primary_deliverable_id?: string
    primary_deliverable_type?: DeliverableType
    preflight_acknowledged?: boolean
    /** Frozen RCT arm; absent on sessions minted before the RCT. */
    feedback_condition?: FeedbackCondition
    direct_edit_capability_version?: string
    dictation_mode?: WorkspaceDictationMode
  }
  final_response: string | null
  created_at: string
  updated_at: string
  task_prompt: string
  workspace_modes: string[]
  timebox_deadline_at?: string | null
}

export type AssessmentAttemptMode = "single_attempt" | "survey_two_attempt_v1"
export type AssessmentAttemptRole = "single" | "baseline_evidence" | "final_memo"

export interface OperatorAssessmentRun {
  id: string
  title: string
  status: "draft" | "active" | "closed"
  created_at: string
  updated_at: string
}

export interface OperatorAssessmentRunList {
  items: OperatorAssessmentRun[]
}

export type ResearchExportKind = "raw" | "derived"

/** 202 body of the research-export start route. */
export type ResearchExportJobStart = ApiSchemas["ResearchExportAccepted"]

export type ResearchExportJob = ApiSchemas["ResearchExportJobStatus"]

export type EmailDeliveryKind = "assessment_invite" | "org_invite"

/** WS13 R-2 delivery lifecycle. Terminal: bounced, failed, suppressed, complained. */
export type EmailDeliveryStatus =
  | "queued"
  | "sent"
  | "delivered"
  | "delivery_delayed"
  | "bounced"
  | "failed"
  | "suppressed"
  | "opened"
  | "complained"

export interface EmailDelivery {
  id: string
  organization_id: string
  kind: EmailDeliveryKind
  assessment_participant_id: string | null
  org_invite_id: string | null
  recipient_email: string
  status: EmailDeliveryStatus
  provider_message_id: string | null
  attempts: number
  job_id: string | null
  last_error_class: string | null
  last_error_detail: string | null
  queued_at: string
  sent_at: string | null
  delivered_at: string | null
  created_at: string
  updated_at: string
}

export interface AssessmentParticipant {
  id: string
  organization_id: string
  run_id: string | null
  task_family_id: string
  is_preview: boolean
  session_id: string | null
  attempt_group_id: string | null
  attempt_index: number | null
  attempt_role: AssessmentAttemptRole
  source_session_id: string | null
  source_pack_variant: string | null
  participant_label: string
  participant_email: string
  status: string
  launch_status: string
  launch_error_code: string | null
  launch_error_detail: string | null
  start_url: string | null
  internal_report_path: string | null
  private_debrief_path: string | null
  score_job_id: string | null
  launch_metadata: Record<string, unknown>
  launch_expires_at: string | null
  launched_at: string | null
  preflight_acknowledged_at: string | null
  submitted_at: string | null
  scored_at: string | null
  debrief_viewed_at: string | null
  /** 0–1 model scale from the latest scored report; null until scored. */
  overall_score: number | null
  score_status: ScoreStatus | null
  needs_human_review: boolean | null
  event_coverage: number | null
  missing_event_groups: string[]
  last_error_code: string | null
  last_error_detail: string | null
  /**
   * Newest-first invite deliveries for this participant. Populated on the run
   * dashboard read only — the revoke and regenerate-link responses always
   * return this as `[]` (backend projection gap), so never render delivery
   * history from those two responses; refetch the dashboard instead.
   */
  email_deliveries: EmailDelivery[]
  /** Pilot RCT arm for this participant's run; null on runs that carry no arm. */
  feedback_condition: FeedbackCondition | null
  created_at: string
  updated_at: string
}

export type DeliverableQualityBandCounts = ApiSchemas["DeliverableQualityBandCounts"]

export interface AssessmentLaunchResponse {
  session_id: string
  candidate_id: string
  organization_id: string
  participant_id: string
  run_id: string | null
  is_preview: boolean
  session_start_url: string
  session_bootstrap: {
    session_id: string
    candidate_id: string
    organization_id: string
    task_family_id: string
    runtime: "candidate_workspace"
  }
}

export interface AuthenticatedAssessmentLaunchResponse
  extends AssessmentLaunchResponse,
    AuthTokenResponse {
  organization_slug: string | null
}

export type AIReadinessPracticeKey = "plan" | "prompt" | "probe" | "produce" | "present" | "partner"
export type AIReadinessPracticeStatus = "observed" | "partial" | "not_observed"

export interface AIReadinessPracticeEvidence {
  practice: AIReadinessPracticeKey
  label: string
  status: AIReadinessPracticeStatus
  evidence: string
  next_step: string
}

export interface FluencyDimensionSection {
  key: string
  label: string
  // Full dimension definition surfaced as the heading hover/focus gloss
  // (WS16 R-1 / OD2 carve-out).
  definition: string
  subtitle: string
  score: number | null
  // Prior-attempt normalized sub-score (0–1) for the dual-attempt comparison
  // chart. Backend omits it when there is no prior attempt/score, so it is
  // optional (never serialized as null).
  prior_attempt_score?: number
  // Backend-authoritative whole-number rendering (0–5); null when the sub-score
  // is not yet observed (adaptive flexibility on a first attempt).
  score_out_of_5: number | null
  // The card lines (spec §5 FeedbackLine).
  did_well: FeedbackLine[]
  improve: FeedbackLine[]
}

// WS22 spec §5. One card line written by the Feedback assistant. `quote` is the candidate's
// exact words (no timestamp); `try_message` is the example message on improve lines, null
// on an action tip (L113). `line_id` is the row identity.
export type FeedbackLine = ApiSchemas["FeedbackLine"]

export interface AssessmentDebrief {
  session_id: string
  feedback_instance_id?: string | null
  /** Pilot RCT arm this sitting was assigned to. */
  feedback_condition: FeedbackCondition
  improvement_bonus: boolean
  self_reflection_recorded: boolean
  self_reflection_dimensions: SelfReflectionDimension[]
  self_reflection: SelfReflectionAnswers | null
  // Raw weighted overall score (0–1), WS16 R-1 / OD1a. Rendered as a whole
  // number out of 5 on the candidate surface when every required dimension is
  // observed; never an employer override.
  overall_score: number | null
  run_id: string | null
  attempt_group_id: string | null
  attempt_index: number | null
  attempt_role: AssessmentAttemptRole
  source_session_id: string | null
  source_pack_variant: string | null
  participant_id: string
  participant_email: string
  fluency_sections: FluencyDimensionSection[]
  internal_report_path: string | null
  next_attempt_start_url: string | null
  next_attempt_label: string | null
  next_attempt_session_id?: string | null
  // Paid-panel (Prolific etc.) completion code — present only for panel-study
  // runs, and only once the session is scored. Null for standard runs.
  completion_code?: string | null
  // Paid-panel return link back to the recruitment platform (e.g. CloudResearch
  // Connect) — present only for panel-study runs that carry one. Null otherwise;
  // when present the candidate surface offers it as the primary return action and
  // keeps the completion code as the fallback beneath it.
  completion_redirect_url?: string | null
  // WS19 P-3 (D88): true once the candidate has answered the one-flat reaction
  // step, so a revisited debrief collapses the step instead of re-showing it.
  // Omitted on pre-P-3 payloads → treated as not-yet-recorded.
  feedback_reaction_recorded?: boolean
  /** Null when the run pays no improvement bonus. */
  bonus_reminder_variant?: BonusReminderVariant | null
  /** Arm 3, Task 1, Task 2 not launched. */
  feedback_chat?: FeedbackChatAvailability | null
  /** Task 2 only. */
  adaptive_flexibility_v3?: AdaptiveFlexibilityV3 | null
  top_tip?: DebriefTopTip | null
  // WS22 spec §6a.
  card_check?: DebriefCardCheck | null
  /** The shown overall (whole number); `overall_score` stays the exact value ÷ 5. */
  overall_score_out_of_5?: number | null
}

// WS22 debrief parts, from the generated OpenAPI schema. `failure_code` is sanitized.
export type AdaptiveFlexibilityV3 = ApiSchemas["AdaptiveFlexibilityV3"]
export type DebriefTopTip = ApiSchemas["DebriefTopTip"]
export type DebriefCardCheck = ApiSchemas["DebriefCardCheck"]
export type FeedbackChatAvailability = ApiSchemas["FeedbackChatAvailability"]
export type BonusReminderVariant = NonNullable<ApiSchemas["AssessmentDebrief"]["bonus_reminder_variant"]>

// ADR 0026 D103 — the one required usefulness question both arms ask after the
// reflection. Never scored; lands only in the derived export.
export interface FeedbackReactionRequest {
  usefulness: FeedbackUsefulness
}

/** The five-point usefulness scale, in the order the question shows it. */
export type FeedbackUsefulness =
  | "not_at_all"
  | "slightly"
  | "moderately"
  | "very"
  | "extremely"

export interface FeedbackReactionResponse {
  recorded: boolean
}

// WS22 arm 3 feedback chat (spec §6a), from the generated OpenAPI schema.
export type FeedbackChatMessage = ApiSchemas["FeedbackChatMessage"]

/** GET …/feedback-chat. The drawer builds its own chips; `suggestion_chips` is unused. */
export type FeedbackChatState = ApiSchemas["FeedbackChatState"]

/** POST …/feedback-chat/messages → 202: the stored question and the reply as a pending row (L139), which GET polls until it is delivered or failed. */
export type FeedbackChatExchange = ApiSchemas["FeedbackChatExchange"]

/** The 409 `error_code` values for a closed or ineligible chat. */
export type FeedbackChatClosedErrorCode =
  | "feedback_chat_closed"
  | "feedback_chat_not_in_arm"
  | "feedback_chat_not_task_1"
  | "feedback_chat_feedback_not_served"
  | "feedback_chat_session_record_unavailable"
  | "scoring_protocol_retired"

// Pilot RCT arm. `ai_feedback` is the treatment (Task 1 → AI feedback →
// reaction → Task 2); `self_reflection` is the control, where Task 1 feedback is
// WITHHELD and the candidate writes their own reflection before Task 2;
// `ai_feedback_chat` (WS22) is the treatment plus the feedback chat drawer.
export type FeedbackCondition = "self_reflection" | "ai_feedback" | "ai_feedback_chat"

// How a run picks each participant's arm: `randomized` assigns per participant
// and ignores the run's `feedback_condition`; `fixed` puts everyone on it.
export type ConditionAssignment = "fixed" | "randomized"

export type ReflectionDimensionKey = "delegation" | "description" | "discernment" | "diligence"

/** The two free-text boxes the candidate writes between the tasks. */
export interface SelfReflectionAnswers {
  did_well: string
  improve_next: string
}

export type SelfReflectionRequest = SelfReflectionAnswers

export interface SelfAssessmentRequest {
  rating: number
  comment?: string | null
}

export interface SelfAssessmentRecord {
  rating: number
  comment: string | null
  recorded_at: string
}

export interface SelfAssessmentStatus {
  session_id: string
  attempt_index: number
  required: boolean
  recorded: SelfAssessmentRecord | null
}

export interface SelfReflectionDimension {
  key: ReflectionDimensionKey
  label: string
  subtitle: string
  definition: string
}

export interface SelfReflectionStatus {
  self_assessment: SelfAssessmentStatus
  session_id: string
  attempt_index: number
  feedback_condition: FeedbackCondition
  improvement_bonus: boolean
  overall_score_out_of_5: number | null
  score_state: "pending" | "ready" | "failed"
  /** The score job's stage while pending; null once ready or failed. */
  score_stage: "evaluating" | "summarizing" | "reviewing" | null
  score_error_detail: string | null
  recorded: boolean
  recorded_at: string | null
  /** The canonical answers once recorded; null until then. */
  reflection: SelfReflectionAnswers | null
  /** True once the usefulness question has been answered for this session. */
  feedback_reaction_recorded: boolean
  /** The four dimensions in canonical order. */
  dimensions: SelfReflectionDimension[]
  /** Same semantics as AssessmentDebrief.next_attempt_start_url. */
  next_attempt_start_url: string | null
  next_attempt_label: string | null
  next_attempt_session_id?: string | null
  /** Null when the run pays no improvement bonus. */
  bonus_reminder_variant?: BonusReminderVariant | null
}

/** POST /v1/assessment-study-entry — external panel front-door launch. */
export interface StudyEntryResponse {
  start_url: string
}

export interface TeamMember {
  membership_id: string
  organization_id: string
  org_slug: string
  user_id: string
  email: string
  display_name: string
  role: AiwRole
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface PendingInvite {
  invite_id: string
  organization_id: string
  org_slug: string
  email: string
  role: Exclude<AiwRole, "candidate">
  status: string
  expires_at: string
  invited_by_user_id: string | null
  accepted_by_user_id: string | null
  created_at: string
  updated_at: string
  accepted_at: string | null
  revoked_at: string | null
}

export interface CurrentUserSession {
  user_id: string
  email: string
  display_name: string
  organization_id: string
  org_slug: string
  organization_name: string
  role: StaffSessionRole
  session_mode: string
  portal_features?: string[]
  permissions?: string[]
}

export type ReviewLifecycleStatus = "awaiting_review" | "in_review" | "review_complete"

export interface SessionEvent {
  event_type: string
  payload: Record<string, unknown>
  timestamp: string
}

export interface SessionEventsListResponse {
  items: SessionEvent[]
  next_cursor: number | null
  limit: number
  total: number
}

export interface DatasetColumn {
  name: string
  dtype: string
  description: string
  sample_values: string[]
}

export interface CaseDataset {
  id: string
  name: string
  description: string
  row_count: number
  schema?: { columns: DatasetColumn[] }
  columns?: DatasetColumn[]
  preview_rows?: Record<string, unknown>[]
}

export type DeliverableType = "report" | "slides" | "slides_file" | "oral_packet"

export interface CandidateWorkspaceDocumentMark {
  type: "bold" | "italic"
  start_utf16: number
  end_utf16: number
}

export type CandidateWorkspaceDocumentBlock =
  | {
      block_id: string
      block_type: "heading"
      text: string
      attributes: { level: number }
      marks: CandidateWorkspaceDocumentMark[]
    }
  | {
      block_id: string
      block_type: "paragraph"
      text: string
      attributes: Record<string, never>
      marks: CandidateWorkspaceDocumentMark[]
    }
  | {
      block_id: string
      block_type: "list_item"
      text: string
      attributes: { list_type: "bullet" | "ordered"; level: number }
      marks: CandidateWorkspaceDocumentMark[]
    }
  | {
      block_id: string
      block_type: "email_header"
      text: string
      attributes: { field: "from" | "to" | "cc" | "bcc" | "subject" | "date" }
      marks: CandidateWorkspaceDocumentMark[]
    }
  | {
      block_id: string
      block_type: "divider"
      text: ""
      attributes: Record<string, never>
      marks: []
    }

export interface CandidateWorkspaceDocumentV1 {
  schema_version: "document_v1"
  // The app renders these two; workspaceDocument refuses thread and table.
  presentation_type: "document" | "email"
  presentation: Record<string, never>
  blocks: CandidateWorkspaceDocumentBlock[]
}

export type CandidateWorkspaceArtifactRevisionCreateInput = {
  base_revision_id: string
  base_content_hash: string
  client_save_id: string
  content: string
} | CandidateWorkspaceDeckTransactionCreateInput | CandidateWorkspaceOutputTransactionCreateInput

// Restore appends a new revision with an older revision's content.
export interface CandidateWorkspaceArtifactRevisionRestoreInput {
  base_revision_id: string
  base_content_hash: string
  client_save_id: string
}

export interface CandidateWorkspaceArtifactRevisionCreateResponse {
  artifact: CandidateWorkspaceArtifact
}

export type CandidateWorkspaceMessage = Omit<ApiSchemas["CandidateWorkspaceMessage"], "metadata" | "attached_artifact_ids"> & {
  metadata: Record<string, unknown>
  attached_artifact_ids?: string[]
}

export interface CandidateWorkspaceMessageListResponse {
  items: CandidateWorkspaceMessage[]
}

export type WorkspaceDictationMode = "off" | "internal_test" | "participant"

export interface CandidateWorkspaceDictationTranscription {
  transcript: string
  receipt_id: string
  provider: string
  model: string
  retention_state: "raw_audio_retained" | "raw_audio_not_retained"
}

export type CandidateWorkspaceMessageInteractionType =
  | "ask"
  | "question"
  | "question_answer"
  | "starting_suggestion"

export interface CandidateWorkspaceQuestionAnswerMetadata {
  interaction_type: "question_answer"
  question_message_id: string
  selected_option_id: string | null
  free_text: string | null
}

// The workspace's own starting prompt, sent from its Try it action.
export interface CandidateWorkspaceStartingSuggestionMetadata {
  interaction_type: "starting_suggestion"
}

export type CandidateWorkspaceMessageCreateMetadata =
  | { open_artifact_path: string }
  | { context_item_ids: string[]; open_artifact_path?: string }
  | (CandidateWorkspaceQuestionAnswerMetadata & { open_artifact_path?: string })
  | (CandidateWorkspaceStartingSuggestionMetadata & { open_artifact_path?: string })

export type CandidateWorkspaceConversationChangeSetState =
  | "awaiting_approval"
  | "discussion_open"
  | "applying"
  | "applied"
  | "not_applied"
  | "replaced"
  | "apply_failed"
  | "stale"

export interface CandidateWorkspaceConversationMessageItem {
  kind: "message"
  stream_position: number
  occurred_at: string
  message: CandidateWorkspaceMessage
}

// A file the Change Set wrote, built from the revisions it created.
export interface CandidateWorkspaceChangedArtifact {
  artifact_id: string
  path: string
  created: boolean
}

export interface CandidateWorkspaceConversationChangeSetItem {
  kind: "change_set"
  stream_position: number
  occurred_at: string
  request_message_id: string
  note?: string
  display_state: CandidateWorkspaceConversationChangeSetState
  chat_opened_at: string | null
  changeset: CandidateWorkspaceChangeSet
  changed_artifacts: CandidateWorkspaceChangedArtifact[]
}

export type CandidateWorkspaceConversationAssistantFailureItem =
  ApiSchemas["CandidateWorkspaceConversationAssistantFailureItem"]

export type CandidateWorkspaceConversationItem =
  | CandidateWorkspaceConversationMessageItem
  | CandidateWorkspaceConversationChangeSetItem
  | CandidateWorkspaceConversationAssistantFailureItem
  | ApiSchemas["CandidateWorkspaceConversationAssistantTurnItem"]

export type CandidateWorkspaceConversationActiveTurn =
  ApiSchemas["CandidateWorkspaceConversationActiveTurn"]

export interface CandidateWorkspaceConversationResponse {
  items: CandidateWorkspaceConversationItem[]
  active_turn: CandidateWorkspaceConversationActiveTurn | null
}

export type CandidateWorkspaceAssistantMessageTurnResponse =
  ApiSchemas["CandidateWorkspaceAssistantMessageTurnResponse"]

export type CandidateWorkspaceChangeSetTurnResponse =
  ApiSchemas["CandidateWorkspaceAssistantChangeSetTurnResponse"]

// A stopped turn returns its own variant: no reply message and no Change Set.
export type CandidateWorkspaceCancelledTurnResponse =
  ApiSchemas["CandidateWorkspaceAssistantCancelledTurnResponse"]

export type CandidateWorkspaceAssistantTurnResponse =
  | CandidateWorkspaceAssistantMessageTurnResponse
  | CandidateWorkspaceChangeSetTurnResponse
  | CandidateWorkspaceCancelledTurnResponse

export type CandidateWorkspaceAssistantTurnOutcome =
  CandidateWorkspaceAssistantTurnResponse["outcome"]

export type CandidateWorkspaceAssistantTurnCancelResponse =
  ApiSchemas["CandidateWorkspaceAssistantTurnCancelResponse"]

export interface CandidateWorkspaceProgressStep {
  key: string
  label: string
  state: string
  detail?: string | null
}

export interface CandidateWorkspaceDeliverableProgress {
  key: string
  label: string
  selected_artifact_id: string | null
  selected_artifact_title: string | null
  eligible_artifact_ids: string[]
  // Outputs that meet this slot's material rule but another slot holds.
  linked_elsewhere: Array<{ artifact_id: string; deliverable_key: string }>
}

export interface CandidateWorkspaceProgressResponse {
  steps: CandidateWorkspaceProgressStep[]
  time_remaining_minutes: number | null
  timebox_deadline_at: string | null
  deliverables: CandidateWorkspaceDeliverableProgress[]
}

export interface CandidateWorkspaceChangeSetOperation {
  operation_type: string
  target_artifact_id: string | null
  target_artifact_type: string | null
  base_revision_id: string | null
  operation_payload: Record<string, unknown>
  before_preview: string
  after_preview: string
  summary: string
}

export interface CandidateWorkspaceChangeSet {
  changeset_id: string
  tenant_id: string
  session_id: string
  status: string
  summary: string
  rationale: string
  operations: CandidateWorkspaceChangeSetOperation[]
  created_by_actor: string
  supersedes_changeset_id: string | null
  apply_error_code: string | null
  created_at: string
  decided_at: string | null
  applied_at: string | null
}

// ── OpenAPI contract drift guards ────────────────────────────────────────────
// Bind selected high-traffic response types to the generated OpenAPI schema
// (./api-schema.d.ts, regenerated with `npm run generate:api-types`). Each guard
// fails to compile if the backend renames a field, changes its type
// incompatibly, or adds a required field — turning silent contract drift into
// a `tsc` error. The
// hand-written shapes above remain the public contract: the schema marks
// default-valued fields optional even though responses always include them, so
// aliasing outright would loosen types consumers rely on. These are one-way
// assignability checks (hand-written ⊆ schema), the direction that catches drift.
type _AssignableTo<Hand, Schema> = [Hand] extends [Schema] ? true : false
type _ExpectTrue<T extends true> = T

// Each element fails to compile if that hand-written type stops being
// assignable to its schema counterpart. Exported so the checks are retained.
export type ApiContractDriftGuards = [
  _ExpectTrue<_AssignableTo<ReportSummary, ApiSchemas["ReportSummary"]>>,
  _ExpectTrue<_AssignableTo<BusinessContextPack, ApiSchemas["BusinessContextPack"]>>,
  _ExpectTrue<_AssignableTo<AssessmentParticipant, ApiSchemas["AssessmentParticipant"]>>,
  _ExpectTrue<_AssignableTo<TeamMember, ApiSchemas["TeamMember"]>>,
  _ExpectTrue<_AssignableTo<CurrentUserSession, ApiSchemas["CurrentUserSession"]>>,
  _ExpectTrue<_AssignableTo<PendingInvite, ApiSchemas["PendingInvite"]>>,
  // Targeted: CaseSpec.assessment_format is a deliberate FE divergence (optional
  // vs. the schema's required default), so only the schema-derived fields are
  // guarded here.
  _ExpectTrue<
    _AssignableTo<
      Pick<CaseSpec, "metrics" | "simulator_block_ids" | "simulator_tool_ids" | "simulator_template_id">,
      Pick<ApiSchemas["CaseSpec"], "metrics" | "simulator_block_ids" | "simulator_tool_ids" | "simulator_template_id">
    >
  >,
]

export type OrgCreateRequest = ApiSchemas["OrgCreateRequest"]

export type OrgCreateResponse = ApiSchemas["OrgCreateResponse"]

export type OrgUpdateRequest = ApiSchemas["OrgUpdateRequest"]

export type OrgUpdateResponse = ApiSchemas["OrgUpdateResponse"]

export type OrganizationStatus = OrgUpdateResponse["status"]

export type OrgEntryConfig = ApiSchemas["OrgEntryConfig"]

export type OrgPublicResponse = ApiSchemas["OrgPublicResponse"]

export type OrgStaffMember = ApiSchemas["OrgStaffMember"]

export type OrgStaffListResponse = ApiSchemas["OrgStaffListResponse"]

export type OrgStaffCreateRequest = ApiSchemas["OrgStaffCreateRequest"]

export type OrgStaffCreateResponse = ApiSchemas["OrgStaffCreateResponse"]

export type StaffSetupLinkResponse = ApiSchemas["StaffSetupLinkResponse"]

export type StaffSetupContext = ApiSchemas["StaffSetupContext"]

export type StaffSetupInspectRequest = ApiSchemas["StaffSetupInspectRequest"]

export type StaffSetupCompleteRequest = ApiSchemas["StaffSetupCompleteRequest"]

export type StaffSignInRequest = ApiSchemas["StaffSignInRequest"]

export type StaffAuthResponse = ApiSchemas["StaffAuthResponse"]

export type OperatorOrgView = ApiSchemas["OperatorOrgView"]

export type OrgDashboardResponse = ApiSchemas["OrgDashboardResponse"]

export type OrgDashboardTaskStatistic = ApiSchemas["OrgDashboardTaskStatistic"]

export type OrgDashboardChangeStatistic = ApiSchemas["OrgDashboardChangeStatistic"]


export type OrgDashboardScore = ApiSchemas["OrgDashboardScore"]

export type OrgDashboardDimension = ApiSchemas["OrgDashboardDimension"]

export type OrgDashboardTime = ApiSchemas["OrgDashboardTime"]

export type OrgDashboardWeek = ApiSchemas["OrgDashboardWeek"]

export type OrgDashboardBandStatistic = ApiSchemas["OrgDashboardBandStatistic"]

export type ScenarioRead = components["schemas"]["ScenarioRead"]
export type ScenarioListResponse = components["schemas"]["ScenarioListResponse"]
export type ScenarioRegistrationRequest = components["schemas"]["ScenarioRegistrationRequest"]
export type AssignedScenario = components["schemas"]["AssignedScenario"]
export type AssignedScenarioListResponse = components["schemas"]["AssignedScenarioListResponse"]
export type EmployeeUploadBatch = components["schemas"]["EmployeeUploadBatch"]
export type EmployeeUploadListResponse = components["schemas"]["EmployeeUploadListResponse"]
