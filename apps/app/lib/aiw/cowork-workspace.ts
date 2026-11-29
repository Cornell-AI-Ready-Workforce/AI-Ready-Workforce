import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceArtifactListResponse,
  CandidateWorkspaceConversationChangeSetState,
  CandidateWorkspaceConversationResponse,
  CandidateWorkspaceMessage,
  CandidateWorkspaceProgressResponse,
  CandidateWorkspaceProgressStep,
} from "@/lib/aiw/types"
import { activeTurnProblem, assistantTurnItemProblem } from "@/lib/aiw/conversation-turn-guard"

export const ASSISTANT_NAME = "AI Assistant" as const

// The revision metadata marker of an HTML deck. The artifact type stays html.
export const DECK_CONTENT_MODE = "deck_html_v1" as const

/**
 * File identity shown on candidate surfaces: the basename only. Source titles
 * arrive as folder paths ("01_intake_form/pro_intake_form.csv"); the section and
 * folder rows already convey location, so cards and the viewer show just the leaf.
 */
export function artifactBasename(name: string): string {
  const leaf = name.split("/").filter(Boolean).at(-1)
  return leaf && leaf.trim() ? leaf : name
}

// The file type a candidate sees for a file extension, as the Files icons show it.
// A deck (CoworkArtifact.deck) reads Deck whatever its extension.
export function fileTypeLabel(ext: string, deck = false): "Spreadsheet" | "Email" | "Document" | "Deck" {
  if (deck) return "Deck"
  return /^(xlsx?|csv|tsv|table)$/i.test(ext) ? "Spreadsheet" : /^(email|emai|eml|mail)$/i.test(ext) ? "Email" : "Document"
}

export function stripWorkspaceFolderPrefix(text: string): string {
  // Strip workspace folders at prose boundaries, preserving URLs and other words.
  return text.replace(/(^|[\s(*_`"'\[])(?:sources|outputs)\//g, "$1")
}

export type CoworkTaskStatus = "in_progress" | "in_review" | "complete"

export interface CoworkDeliverable {
  key: string
  label: string
  selectedArtifactId: string | null
  selectedArtifactTitle: string | null
  eligibleArtifactIds: string[]
  // Outputs that fit this slot but another slot holds; listed, not selectable.
  linkedElsewhere: Array<{ artifactId: string; deliverableLabel: string }>
}

export interface CoworkTask {
  id: string
  project: string
  title: string
  objective: string
  primarySource?: { materialId: string; label: string }
  status: CoworkTaskStatus
  timeRemainingMinutes?: number | null
  timeboxDeadlineAt?: string | null
  deliverables: CoworkDeliverable[]
}

export type CoworkMessageRole = "user" | "assistant"

export interface CoworkMessage {
  id: string
  role: CoworkMessageRole
  body: string
  createdAt: string
  model?: string
  interactionType?: "ask"
  assistantQuestion?: CoworkAssistantQuestion
  questionAnswer?: CoworkQuestionAnswer
}

export interface CoworkQuestionOption {
  id: string
  label: string
  description?: string
}

export interface CoworkAssistantQuestion {
  options: CoworkQuestionOption[]
  allowFreeText: boolean
}

export interface CoworkQuestionAnswer {
  questionMessageId: string
  selectedOptionId: string | null
  freeText: string | null
}

export type CoworkProgressState = "done" | "active" | "todo"

export interface CoworkProgressStep {
  id: string
  label: string
  state: CoworkProgressState
  detail?: string
  messageId?: string
}

export interface CoworkProgress {
  steps: CoworkProgressStep[]
}

export interface CoworkArtifact {
  name: string
  ext: string
  updatedAt: string
  href: string
  artifactId?: string
  materialId?: string
  status?: string
  path?: string
  revisionNumber?: number
  revisionCreatedAt?: string
  createdFromChangeSetId?: string
  createdByActor?: string
  // The latest revision is an HTML deck (DECK_CONTENT_MODE).
  deck?: boolean
}

/** Why a live session's frozen brief snapshot cannot render (WS10 B1 / D26). */
export type CoworkBriefErrorReason = "missing" | "malformed"

export interface CoworkWorkspaceSnapshot {
  task: CoworkTask
  messages: CoworkMessage[]
  progress: CoworkProgress
  artifacts: CoworkArtifact[]
  /**
   * Set when a live cowork session's `policy.cowork_brief` snapshot is absent or
   * malformed. The surface renders a blocking error instead of a fabricated
   * neutral brief. Absent on the dev-preview fixture path (its brief is real).
   */
  briefError?: { reason: CoworkBriefErrorReason }
}

export interface CoworkWorkspaceBackendState {
  artifacts: CandidateWorkspaceArtifactListResponse
  conversation: CandidateWorkspaceConversationResponse
  progress: CandidateWorkspaceProgressResponse
}

/**
 * A workspace backend response was missing or malformed for a field the surface
 * renders. The candidate client only casts JSON, so a partial/malformed 200 (a
 * body without `items`/`steps`, or a container missing the rendered rows) must
 * be caught at load time and surfaced as a blocking error — never rendered as an
 * empty workspace (WS10 B3 review, rule 6).
 */
export class CoworkWorkspaceStateError extends Error {
  constructor(message: string) {
    super(message)
    this.name = "CoworkWorkspaceStateError"
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function requireStrings(record: Record<string, unknown>, keys: string[], context: string): void {
  for (const key of keys) {
    if (typeof record[key] !== "string") {
      throw new CoworkWorkspaceStateError(`Malformed workspace ${context}: missing "${key}"`)
    }
  }
}

function requireOptionalStrings(record: Record<string, unknown>, keys: string[], context: string): void {
  for (const key of keys) {
    const value = record[key]
    if (value !== undefined && value !== null && typeof value !== "string") {
      throw new CoworkWorkspaceStateError(`Malformed workspace ${context}: "${key}" must be a string when present`)
    }
  }
}

function parseListResponse(
  raw: unknown,
  context: string,
  itemFields: string[],
): { items: unknown[] } {
  if (!isRecord(raw) || !Array.isArray(raw.items)) {
    throw new CoworkWorkspaceStateError(`Malformed workspace ${context} response: expected items[]`)
  }
  for (const item of raw.items) {
    if (!isRecord(item)) {
      throw new CoworkWorkspaceStateError(`Malformed workspace ${context}: expected an object`)
    }
    requireStrings(item, itemFields, context)
  }
  return raw as { items: unknown[] }
}

function parseProgressResponse(raw: unknown): void {
  if (!isRecord(raw) || !Array.isArray(raw.steps) || !Array.isArray(raw.deliverables)) {
    throw new CoworkWorkspaceStateError(
      "Malformed workspace progress response: expected steps[] and deliverables[]",
    )
  }
  const remainingMinutes = raw.time_remaining_minutes
  if (
    remainingMinutes !== null &&
    (!Number.isSafeInteger(remainingMinutes) || (remainingMinutes as number) < 0)
  ) {
    throw new CoworkWorkspaceStateError(
      'Malformed workspace progress response: "time_remaining_minutes" must be a non-negative integer or null',
    )
  }
  for (const step of raw.steps) {
    if (!isRecord(step)) {
      throw new CoworkWorkspaceStateError("Malformed workspace progress step: expected an object")
    }
    requireStrings(step, ["key", "label", "state"], "progress step")
    requireOptionalStrings(step, ["detail"], "progress step")
    if (!new Set(["done", "active", "todo"]).has(step.state as string)) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace progress step: unknown "state"',
      )
    }
  }
  const deliverableKeys = new Set<string>()
  for (const deliverable of raw.deliverables) {
    if (!isRecord(deliverable)) {
      throw new CoworkWorkspaceStateError("Malformed workspace deliverable progress: expected an object")
    }
    requireStrings(deliverable, ["key", "label"], "deliverable progress")
    const deliverableKey = deliverable.key as string
    if (!deliverableKey.trim() || deliverableKeys.has(deliverableKey)) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace deliverable progress: duplicate or blank "key"',
      )
    }
    deliverableKeys.add(deliverableKey)
    for (const key of ["selected_artifact_id", "selected_artifact_title"] as const) {
      if (!(key in deliverable) || (deliverable[key] !== null && typeof deliverable[key] !== "string")) {
        throw new CoworkWorkspaceStateError(
          `Malformed workspace deliverable progress: "${key}" must be a string or null`,
        )
      }
    }
    if (
      !Array.isArray(deliverable.eligible_artifact_ids) ||
      deliverable.eligible_artifact_ids.some((artifactId) => typeof artifactId !== "string")
    ) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace deliverable progress: "eligible_artifact_ids" must be a string array',
      )
    }
    const eligibleArtifactIds = deliverable.eligible_artifact_ids as string[]
    if (new Set(eligibleArtifactIds).size !== eligibleArtifactIds.length) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace deliverable progress: duplicate eligible artifact id',
      )
    }
    if (
      !Array.isArray(deliverable.linked_elsewhere) ||
      deliverable.linked_elsewhere.some(
        (held) =>
          !isRecord(held) ||
          typeof held.artifact_id !== "string" ||
          typeof held.deliverable_key !== "string",
      )
    ) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace deliverable progress: "linked_elsewhere" must list artifact and deliverable ids',
      )
    }
    const selectedArtifactId = deliverable.selected_artifact_id as string | null
    const selectedArtifactTitle = deliverable.selected_artifact_title as string | null
    if ((selectedArtifactId === null) !== (selectedArtifactTitle === null)) {
      throw new CoworkWorkspaceStateError(
        "Malformed workspace deliverable progress: selected artifact metadata is incomplete",
      )
    }
    if (
      selectedArtifactId !== null &&
      (!selectedArtifactId.trim() ||
        !selectedArtifactTitle?.trim() ||
        !eligibleArtifactIds.includes(selectedArtifactId))
    ) {
      throw new CoworkWorkspaceStateError(
        "Malformed workspace deliverable progress: selected artifact is missing or ineligible",
      )
    }
  }
  // A held file names the slot that holds it, so that slot must be another row.
  for (const deliverable of raw.deliverables as Array<Record<string, unknown>>) {
    for (const held of deliverable.linked_elsewhere as Array<Record<string, unknown>>) {
      if (held.deliverable_key === deliverable.key || !deliverableKeys.has(held.deliverable_key as string)) {
        throw new CoworkWorkspaceStateError(
          "Malformed workspace deliverable progress: a held file names an unknown deliverable",
        )
      }
    }
  }
  // The timebox anchor drives the candidate-visible timer and the onboarding
  // tour gate, so a missing or unparseable value must block the surface rather
  // than silently degrade to the static full-allocation mode.
  if (
    !Object.hasOwn(raw, "timebox_deadline_at") ||
    (raw.timebox_deadline_at !== null &&
      (typeof raw.timebox_deadline_at !== "string" ||
        !Number.isFinite(Date.parse(raw.timebox_deadline_at))))
  ) {
    throw new CoworkWorkspaceStateError(
      'Malformed workspace progress response: "timebox_deadline_at" must be null or an ISO date-time string',
    )
  }
}

function parseArtifactsResponse(raw: unknown): void {
  const response = parseListResponse(raw, "artifacts", [
    "artifact_id",
    "title",
    "artifact_type",
    "updated_at",
    "status",
  ])
  for (const item of response.items) {
    if (!isRecord(item) || !("latest_revision" in item)) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace artifact: expected "latest_revision"',
      )
    }
    const revision = item.latest_revision
    if (revision === null) continue
    if (!isRecord(revision)) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace artifact: "latest_revision" must be an object or null',
      )
    }
    requireStrings(
      revision,
      ["revision_id", "created_at", "created_by_actor"],
      "artifact revision",
    )
    if (!Number.isSafeInteger(revision.revision_number)) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace artifact revision: "revision_number" must be an integer',
      )
    }
    if (!isRecord(revision.metadata)) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace artifact revision: "metadata" must be an object',
      )
    }
    const createdFromChangeSetId = revision.created_from_changeset_id
    if (createdFromChangeSetId !== undefined && createdFromChangeSetId !== null && typeof createdFromChangeSetId !== "string") {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace artifact revision: "created_from_changeset_id" must be a string or null',
      )
    }
  }
}

const CONVERSATION_CHANGE_SET_STATES = new Set<CandidateWorkspaceConversationChangeSetState>([
  "awaiting_approval",
  "discussion_open",
  "applying",
  "applied",
  "not_applied",
  "replaced",
  "apply_failed",
  "stale",
])

function validateChangeSet(changeset: Record<string, unknown>): void {
  requireStrings(changeset, ["changeset_id", "status", "summary"], "change-set")
}

function validateChangedArtifacts(changedArtifacts: unknown): void {
  if (!Array.isArray(changedArtifacts)) {
    throw new CoworkWorkspaceStateError(
      "Malformed workspace conversation change-set: expected changed_artifacts[]",
    )
  }
  for (const changed of changedArtifacts) {
    if (!isRecord(changed) || typeof changed.created !== "boolean") {
      throw new CoworkWorkspaceStateError(
        "Malformed workspace conversation change-set: malformed changed artifact",
      )
    }
    requireStrings(changed, ["artifact_id", "path"], "conversation changed artifact")
  }
}

function parseConversationResponse(raw: unknown): void {
  const response = parseListResponse(raw, "conversation", [])
  if (!("active_turn" in response)) {
    throw new CoworkWorkspaceStateError(
      'Malformed workspace conversation: missing "active_turn"',
    )
  }
  const activeTurnError = response.active_turn === null ? null : activeTurnProblem(response.active_turn)
  if (activeTurnError) throw new CoworkWorkspaceStateError(activeTurnError)
  let previousPosition = -1
  for (const item of response.items) {
    if (!isRecord(item)) {
      throw new CoworkWorkspaceStateError("Malformed workspace conversation item: expected an object")
    }
    if (
      typeof item.stream_position !== "number" ||
      !Number.isSafeInteger(item.stream_position) ||
      item.stream_position < 1 ||
      item.stream_position <= previousPosition
    ) {
      throw new CoworkWorkspaceStateError(
        'Malformed workspace conversation item: "stream_position" must be strictly increasing',
      )
    }
    previousPosition = item.stream_position
    // An ended turn's item carries started_at and ended_at, not occurred_at.
    if (item.kind === "assistant_turn") {
      const problem = assistantTurnItemProblem(item)
      if (problem) throw new CoworkWorkspaceStateError(problem)
      continue
    }
    requireStrings(item, ["kind", "occurred_at"], "conversation item")

    if (item.kind === "message") {
      if (!isRecord(item.message)) {
        throw new CoworkWorkspaceStateError("Malformed workspace conversation message: expected message")
      }
      requireStrings(item.message, ["message_id", "role", "body", "created_at"], "conversation message")
      const role = item.message.role
      if (role !== "candidate" && role !== "assistant") {
        throw new CoworkWorkspaceStateError(
          `Malformed workspace conversation message: unknown role "${String(role)}"`,
        )
      }
      if (!isRecord(item.message.metadata)) {
        throw new CoworkWorkspaceStateError(
          'Malformed workspace conversation message: "metadata" must be an object',
        )
      }
      continue
    }
    if (item.kind === "change_set") {
      requireStrings(item, ["request_message_id", "display_state"], "conversation change-set")
      if (!CONVERSATION_CHANGE_SET_STATES.has(item.display_state as CandidateWorkspaceConversationChangeSetState)) {
        throw new CoworkWorkspaceStateError(
          `Malformed workspace conversation change-set: unknown display_state "${String(item.display_state)}"`,
        )
      }
      if (!("chat_opened_at" in item) || (item.chat_opened_at !== null && typeof item.chat_opened_at !== "string")) {
        throw new CoworkWorkspaceStateError(
          'Malformed workspace conversation change-set: "chat_opened_at" must be a string or null',
        )
      }
      if (!isRecord(item.changeset)) {
        throw new CoworkWorkspaceStateError("Malformed workspace conversation change-set: expected changeset")
      }
      validateChangeSet(item.changeset)
      validateChangedArtifacts(item.changed_artifacts)
      continue
    }
    if (item.kind === "assistant_failure") {
      requireStrings(
        item,
        ["request_message_id", "assistant_turn_id", "error_code"],
        "conversation assistant failure",
      )
      if (typeof item.can_retry !== "boolean") {
        throw new CoworkWorkspaceStateError(
          'Malformed workspace conversation assistant failure: "can_retry" must be a boolean',
        )
      }
      continue
    }
    throw new CoworkWorkspaceStateError(
      `Malformed workspace conversation item: unknown kind "${String(item.kind)}"`,
    )
  }
}

/**
 * Validate the three workspace reads into a complete backend state, throwing
 * {@link CoworkWorkspaceStateError} on any missing/malformed response so the
 * surface blocks (rule 6). Every field is required on the returned state — the
 * merge no longer papers over gaps with empty arrays.
 */
export function parseCoworkWorkspaceBackendState(raw: {
  artifacts: unknown
  conversation: unknown
  progress: unknown
}): CoworkWorkspaceBackendState {
  parseArtifactsResponse(raw.artifacts)
  parseConversationResponse(raw.conversation)
  parseProgressResponse(raw.progress)
  return {
    artifacts: raw.artifacts as CandidateWorkspaceArtifactListResponse,
    conversation: raw.conversation as CandidateWorkspaceConversationResponse,
    progress: raw.progress as CandidateWorkspaceProgressResponse,
  }
}

function extensionFromTitle(title: string, artifactType: string): string {
  const match = /\.([a-z0-9]{1,8})$/iu.exec(title.trim())
  if (match) {
    return match[1].toLowerCase()
  }
  const normalizedType = artifactType.trim().replace(/[^a-z0-9]/giu, "").toLowerCase()
  return normalizedType.slice(0, 4) || "file"
}

// The viewer's local time, as in the file History. No server render can show
// one of these times: they come only from the workspace queries, which run in
// the browser, and the seed snapshot carries no messages or files. So the
// server and the browser cannot disagree on them during hydration.
const ARTIFACT_TIME_FORMATTER = new Intl.DateTimeFormat("en-US", {
  hour: "numeric",
  minute: "2-digit",
})

export function formatArtifactTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return "unknown"
  }
  return ARTIFACT_TIME_FORMATTER.format(date)
}

function mapBackendArtifact(artifact: CandidateWorkspaceArtifact): CoworkArtifact {
  const latestRevision = artifact.latest_revision
  const pathMetadata = latestRevision?.metadata.path
  const path = typeof pathMetadata === "string" && pathMetadata.trim() ? pathMetadata : artifact.title
  const materialIdMetadata = latestRevision?.metadata.material_id
  return {
    name: artifact.title,
    ext: extensionFromTitle(artifact.title, artifact.artifact_type),
    updatedAt: formatArtifactTime(latestRevision?.created_at ?? artifact.updated_at),
    href: `#workspace-artifact-${artifact.artifact_id}`,
    artifactId: artifact.artifact_id,
    ...(typeof materialIdMetadata === "string" && materialIdMetadata.trim()
      ? { materialId: materialIdMetadata }
      : {}),
    status: artifact.status,
    path,
    ...(latestRevision?.metadata.content_mode === DECK_CONTENT_MODE ? { deck: true } : {}),
    ...(latestRevision
      ? {
          revisionNumber: latestRevision.revision_number,
          revisionCreatedAt: latestRevision.created_at,
          createdByActor: latestRevision.created_by_actor,
          ...(latestRevision.created_from_changeset_id
            ? { createdFromChangeSetId: latestRevision.created_from_changeset_id }
            : {}),
        }
      : {}),
  }
}

export function mapCandidateWorkspaceMessage(message: CandidateWorkspaceMessage): CoworkMessage {
  const interactionType = message.metadata.interaction_type
  let assistantQuestion: CoworkAssistantQuestion | undefined
  let questionAnswer: CoworkQuestionAnswer | undefined

  if (interactionType === "question") {
    const rawQuestion = message.metadata.question
    if (message.role !== "assistant" || !isRecord(rawQuestion)) {
      throw new CoworkWorkspaceStateError("Malformed workspace assistant question metadata")
    }
    const prompt = rawQuestion.prompt
    const options = rawQuestion.options
    const allowFreeText = rawQuestion.allow_free_text
    if (
      typeof prompt !== "string" ||
      prompt !== message.body ||
      !Array.isArray(options) ||
      options.length < 2 ||
      options.length > 3 ||
      typeof allowFreeText !== "boolean"
    ) {
      throw new CoworkWorkspaceStateError("Malformed workspace assistant question metadata")
    }
    const optionIds = new Set<string>()
    const normalizedOptions = options.map((option) => {
      if (!isRecord(option)) {
        throw new CoworkWorkspaceStateError("Malformed workspace assistant question option")
      }
      const id = option.id
      const label = option.label
      const description = option.description
      if (
        typeof id !== "string" ||
        !id.trim() ||
        optionIds.has(id) ||
        typeof label !== "string" ||
        !label.trim() ||
        (description !== undefined && typeof description !== "string")
      ) {
        throw new CoworkWorkspaceStateError("Malformed workspace assistant question option")
      }
      optionIds.add(id)
      return {
        id,
        label,
        ...(description ? { description } : {}),
      }
    })
    assistantQuestion = { options: normalizedOptions, allowFreeText }
  }

  if (interactionType === "question_answer") {
    const questionMessageId = message.metadata.question_message_id
    const selectedOptionId = message.metadata.selected_option_id
    const freeText = message.metadata.free_text
    const hasSelectedOption = typeof selectedOptionId === "string" && Boolean(selectedOptionId.trim())
    const hasFreeText = typeof freeText === "string" && Boolean(freeText.trim())
    if (
      message.role !== "candidate" ||
      typeof questionMessageId !== "string" ||
      !questionMessageId.trim() ||
      hasSelectedOption === hasFreeText ||
      (selectedOptionId !== null && typeof selectedOptionId !== "string") ||
      (freeText !== null && typeof freeText !== "string")
    ) {
      throw new CoworkWorkspaceStateError("Malformed workspace question answer metadata")
    }
    questionAnswer = {
      questionMessageId,
      selectedOptionId: hasSelectedOption ? selectedOptionId : null,
      freeText: hasFreeText ? freeText : null,
    }
  }

  return {
    id: message.message_id,
    role: message.role === "assistant" ? "assistant" : "user",
    body: message.body,
    createdAt: formatArtifactTime(message.created_at),
    ...(interactionType === "ask" ? { interactionType } : {}),
    ...(assistantQuestion ? { assistantQuestion } : {}),
    ...(questionAnswer ? { questionAnswer } : {}),
  }
}

function mapBackendProgressStep(step: CandidateWorkspaceProgressStep): CoworkProgressStep {
  return {
    id: `workspace-step-${step.key}`,
    label: step.label,
    state: step.state as CoworkProgressState,
    ...(step.detail ? { detail: step.detail } : {}),
    messageId: `cowork-changeset-${step.key}`,
  }
}

export function mergeCoworkWorkspaceBackendState(
  snapshot: CoworkWorkspaceSnapshot,
  state: CoworkWorkspaceBackendState,
): CoworkWorkspaceSnapshot {
  // The merged surface reflects ONLY live backend state — no snapshot-retention
  // fallback (WS10 B3 / rule 6). `state` is the validated, complete backend state
  // (see parseCoworkWorkspaceBackendState); a missing/malformed response never
  // reaches here — it is caught at load time and blocks the surface. The seed
  // snapshot contributes the frozen brief fields and any `briefError`; only the
  // deliverable completion rows are replaced by the authoritative live projection.
  const artifacts = state.artifacts.items.map(mapBackendArtifact)
  const messages = state.conversation.items.flatMap((item) =>
    item.kind === "message" ? [mapCandidateWorkspaceMessage(item.message)] : [],
  )
  const serverSteps = state.progress.steps.map(mapBackendProgressStep)
  const deliverableLabelByKey = new Map(
    state.progress.deliverables.map((deliverable) => [deliverable.key, deliverable.label]),
  )

  return {
    ...snapshot,
    task: {
      ...snapshot.task,
      timeRemainingMinutes: state.progress.time_remaining_minutes,
      timeboxDeadlineAt: state.progress.timebox_deadline_at,
      deliverables: state.progress.deliverables.map((deliverable) => ({
        key: deliverable.key,
        label: deliverable.label,
        selectedArtifactId: deliverable.selected_artifact_id,
        selectedArtifactTitle: deliverable.selected_artifact_title,
        eligibleArtifactIds: deliverable.eligible_artifact_ids,
        // The parse step guarantees every held key names another row.
        linkedElsewhere: deliverable.linked_elsewhere.map((held) => ({
          artifactId: held.artifact_id,
          deliverableLabel: deliverableLabelByKey.get(held.deliverable_key)!,
        })),
      })),
    },
    messages,
    progress: { steps: serverSteps },
    artifacts,
  }
}
