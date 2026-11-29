/**
 * Typed boundary from a live `CandidateSession` to the Cowork Workspace surface.
 *
 * BOOTSTRAP CONTRACT (backend on `main`; coordinator corrections applied):
 * everything the frontend needs to *decide a session renders the cowork surface*
 * and *seed the left brief* is funnelled through this one module.
 *
 * - Discriminator: route only on the canonical bootstrap runtime
 *   (`policy.workspace_runtime`). Missing or different runtimes are unsupported.
 * - Change Sets: the assistant writes file changes inside its turn, and the
 *   conversation shows each set as a card. The candidate does not apply or
 *   discard a set. The UI never authors operations client-side.
 */

import type {
  CoworkBriefErrorReason,
  CoworkTask,
  CoworkTaskStatus,
  CoworkWorkspaceSnapshot,
} from "@/lib/aiw/cowork-workspace"
import type { components } from "@/lib/aiw/api-schema"
import { validFontFamily } from "@/lib/aiw/output-html/font-family"
import type { CandidateSession } from "@/lib/aiw/types"

/** Bootstrap runtime a cowork-surface session runs on. */
export const CANDIDATE_WORKSPACE_RUNTIME = "candidate_workspace"

/**
 * Structured left-brief the backend freezes into `policy.cowork_brief` at session
 * creation (SEAM; WS10 B1 / D26). A live cowork session that is missing this
 * snapshot — or carries a malformed one — is a hard error, never a neutral
 * `"Task brief"` default: {@link resolveCoworkBrief} reports it so the surface
 * blocks (rule 6).
 */
export interface CoworkSessionBriefContract {
  project?: string
  title?: string
  objective?: string
  primary_source?: { material_id: string; label: string }
  deliverables?: Array<{ key: string; label: string }>
  // The scenario's look (architecture/document-looks.md); present only when the scenario sets one.
  look?: unknown
}

/** A scenario's look: three accent tokens per theme, an optional font family and an optional house style. */
export type DocLook = components["schemas"]["DocumentLook"]

const LOOK_TOKENS = ["doc-accent", "doc-accent-fill", "doc-on-accent"]
const LOOK_HEX = /^#[0-9a-fA-F]{6}$/

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function isLookPalette(value: unknown): boolean {
  return isRecord(value) && Object.keys(value).length === LOOK_TOKENS.length &&
    LOOK_TOKENS.every((token) => {
      const color = value[token]
      return typeof color === "string" && LOOK_HEX.test(color)
    })
}

const hasOnlyKeys = (value: Record<string, unknown>, keys: ReadonlySet<string>) => Object.keys(value).every((key) => keys.has(key))
const LOOK_KEYS = new Set(["light", "dark", "font_family", "house_style"])
const HOUSE_STYLE_KEYS = new Set(["cell_highlights"])
const HIGHLIGHT_KEYS = new Set(["match", "text", "fill", "accent_text"])

const MAX_HIGHLIGHTS = 12
const MAX_HIGHLIGHT_TEXT = 80
const CONTROL_CHARACTER = /[\u0000-\u001f\u007f-\u009f]/
// Python's str.strip() whitespace, which differs from String.trim() at U+FEFF.
const PYTHON_SPACE = String.raw`[\t-\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]`
const EDGE_SPACE = new RegExp(`^${PYTHON_SPACE}|${PYTHON_SPACE}$`)

// The server counts code points, so the length limit does too.
function isHighlightText(value: unknown): value is string {
  if (typeof value !== "string") return false
  const length = Array.from(value).length
  return length >= 1 && length <= MAX_HIGHLIGHT_TEXT && !EDGE_SPACE.test(value) && !CONTROL_CHARACTER.test(value)
}

function isHighlightFill(value: unknown): boolean {
  return isRecord(value) && Object.keys(value).length === 2 &&
    [value.light, value.dark].every((color) => typeof color === "string" && LOOK_HEX.test(color))
}

// One cell highlight: closed, a match kind, its text, and exactly one of a fill
// per theme or accent text.
function isCellHighlight(value: unknown): value is { match: string; text: string } {
  if (!isRecord(value) || !hasOnlyKeys(value, HIGHLIGHT_KEYS)) return false
  const drawsOne = ("fill" in value) !== ("accent_text" in value)
  const drawing = "fill" in value ? isHighlightFill(value.fill) : value.accent_text === true
  return (value.match === "equals" || value.match === "starts_with") && isHighlightText(value.text) && drawsOne && drawing
}

// The house style: closed, an optional list of up to 12 highlights with no two
// rules on the same match and text.
function isHouseStyle(value: unknown): boolean {
  if (!isRecord(value) || !hasOnlyKeys(value, HOUSE_STYLE_KEYS)) return false
  const rules = value.cell_highlights
  if (rules === undefined) return true
  if (!Array.isArray(rules) || rules.length > MAX_HIGHLIGHTS || !rules.every(isCellHighlight)) return false
  return new Set(rules.map((rule) => JSON.stringify([rule.match, rule.text]))).size === rules.length
}

// The server's DocumentLook shape: closed, both themes, hex values, a font
// family in the set_font grammar, which the profile roots draw, and an optional
// house style (architecture/document-looks.md § House style).
function isDocLook(value: unknown): value is DocLook {
  if (!isRecord(value) || !hasOnlyKeys(value, LOOK_KEYS)) return false
  const font = value.font_family
  const fontValid = font === undefined || font === null || validFontFamily(font)
  const house = value.house_style
  const houseValid = house === undefined || isHouseStyle(house)
  return fontValid && houseValid && isLookPalette(value.light) && isLookPalette(value.dark)
}

/** Outcome of resolving the frozen brief snapshot off a live session. */
export type CoworkBriefResolution =
  | { status: "ready"; task: CoworkTask }
  | { status: "error"; reason: CoworkBriefErrorReason }

function hasUsableDeliverables(
  value: unknown,
): value is Array<{ key: string; label: string }> {
  return (
    Array.isArray(value) &&
    value.length > 0 &&
    value.every(
      (item) =>
        typeof item === "object" &&
        item !== null &&
        typeof (item as { key?: unknown }).key === "string" &&
        (item as { key: string }).key.trim().length > 0 &&
        typeof (item as { label?: unknown }).label === "string" &&
        (item as { label: string }).label.trim().length > 0,
    )
  )
}

function hasUsablePrimarySource(
  value: unknown,
): value is { material_id: string; label: string } {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as { material_id?: unknown }).material_id === "string" &&
    (value as { material_id: string }).material_id.trim().length > 0 &&
    typeof (value as { label?: unknown }).label === "string" &&
    (value as { label: string }).label.trim().length > 0
  )
}

/** Whether the candidate route should render the Cowork Workspace surface. */
export function isCoworkWorkspaceSession(session: CandidateSession): boolean {
  // `workspace_runtime` is not yet in the typed policy; read it via cast.
  const runtime = (session.policy as Record<string, unknown> | undefined)?.workspace_runtime
  return runtime === CANDIDATE_WORKSPACE_RUNTIME
}

function mapCoworkStatus(sessionStatus: string): CoworkTaskStatus {
  const status = sessionStatus.toLowerCase()
  if (status === "submitted" || status === "in_review" || status === "under_review") {
    return "in_review"
  }
  if (status === "active" || status === "ready" || status === "in_progress") {
    return "in_progress"
  }
  return "complete"
}

/**
 * Resolve the frozen brief snapshot (`policy.cowork_brief`) into the left-brief
 * task, or report a blocking error when the snapshot is absent (`missing`) or
 * does not carry a usable title + objective + deliverables (`malformed`). No neutral default:
 * a live session without a real brief must surface the error, not a fabricated
 * `"Task brief"` with an empty checklist (B1).
 */
export function resolveCoworkBrief(session: CandidateSession): CoworkBriefResolution {
  const raw = (session.policy as Record<string, unknown> | undefined)?.cowork_brief
  if (raw === undefined || raw === null) {
    return { status: "error", reason: "missing" }
  }
  if (typeof raw !== "object") {
    return { status: "error", reason: "malformed" }
  }
  const brief = raw as CoworkSessionBriefContract
  const title = typeof brief.title === "string" ? brief.title.trim() : ""
  const objective = typeof brief.objective === "string" ? brief.objective.trim() : ""
  if (
    !title ||
    !objective ||
    !hasUsableDeliverables(brief.deliverables) ||
    (brief.primary_source !== undefined && !hasUsablePrimarySource(brief.primary_source)) ||
    // An unknown look shape is a broken brief: the surface blocks, never the default look.
    (brief.look !== undefined && !isDocLook(brief.look))
  ) {
    return { status: "error", reason: "malformed" }
  }
  return {
    status: "ready",
    task: {
      id: session.id,
      project: typeof brief.project === "string" ? brief.project.trim() : "",
      title,
      objective,
      ...(brief.primary_source
        ? {
            primarySource: {
              materialId: brief.primary_source.material_id.trim(),
              label: brief.primary_source.label.trim(),
            },
          }
        : {}),
      status: mapCoworkStatus(session.status),
      deliverables: brief.deliverables.map((deliverable) => ({
        key: deliverable.key,
        label: deliverable.label,
        selectedArtifactId: null,
        selectedArtifactTitle: null,
        eligibleArtifactIds: [],
        linkedElsewhere: [],
      })),
    },
  }
}

/**
 * Seed snapshot for a live cowork session. When the frozen brief is missing or
 * malformed the snapshot carries a `briefError` so the surface renders a blocking
 * error instead of a fabricated brief (B1). Messages, progress, and artifacts are
 * intentionally empty — the WS8a backend owner in `CoworkWorkspace` fills them
 * from `workspace/messages`, `workspace/progress`, and `workspace/artifacts`.
 */
export function buildCoworkSnapshotFromSession(session: CandidateSession): CoworkWorkspaceSnapshot {
  const resolution = resolveCoworkBrief(session)
  if (resolution.status === "error") {
    return {
      task: {
        id: session.id,
        project: "",
        title: "",
        objective: "",
        status: mapCoworkStatus(session.status),
        deliverables: [],
      },
      messages: [],
      progress: { steps: [] },
      artifacts: [],
      briefError: { reason: resolution.reason },
    }
  }
  return {
    task: {
      ...resolution.task,
      timeboxDeadlineAt: session.timebox_deadline_at ?? null,
    },
    messages: [],
    progress: { steps: [] },
    artifacts: [],
  }
}

/**
 * The brief's look, or none. An unknown shape never reaches here as a colour:
 * {@link resolveCoworkBrief} already blocked that brief.
 */
export function coworkDocumentLook(session: CandidateSession): DocLook | undefined {
  const brief = (session.policy as Record<string, unknown> | undefined)?.cowork_brief as CoworkSessionBriefContract | null | undefined
  const look = brief?.look
  return isDocLook(look) ? look : undefined
}
