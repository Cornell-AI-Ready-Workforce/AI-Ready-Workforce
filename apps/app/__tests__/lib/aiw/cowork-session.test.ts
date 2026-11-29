/**
 * Typed boundary between a live CandidateSession and the Cowork Workspace surface.
 * The PRO Intake candidate launch/bootstrap contract (WS2 finding 1) is owned by
 * the backend; these tests pin the frontend discriminator + brief mapping so the
 * seam is a single, well-typed module.
 */

import { describe, expect, it } from "vitest"

import type { CandidateSession } from "@/lib/aiw/types"
import {
  buildCoworkSnapshotFromSession,
  CANDIDATE_WORKSPACE_RUNTIME,
  coworkDocumentLook,
  isCoworkWorkspaceSession,
  resolveCoworkBrief,
} from "@/lib/aiw/cowork-session"

function makeSession(overrides: Partial<CandidateSession> = {}): CandidateSession {
  return {
    id: "session-1",
    organization_id: "org-1",
    task_family_id: "tf-1",
    candidate_id: "cand-1",
    status: "in_progress",
    policy: { raw_content_opt_in: false, retention_ttl_days: 90, time_limit_minutes: null },
    final_response: null,
    created_at: "2026-07-07T00:00:00Z",
    updated_at: "2026-07-07T00:00:00Z",
    task_prompt: "Complete the proposal summary and the first internal kickoff email.",
    workspace_modes: [],
    ...overrides,
  }
}

function sessionWithValidBrief(overrides: Partial<CandidateSession> = {}): CandidateSession {
  return makeSession({
    policy: {
      raw_content_opt_in: false,
      retention_ttl_days: 90,
      time_limit_minutes: null,
      // Frozen brief the backend snapshots into policy at creation (WS10 B1).
      cowork_brief: {
        project: "Bowers Research Office",
        title: "PRO Intake & Kickoff Email",
        objective: "Prepare a first internal kickoff note that is useful but not overconfident.",
        primary_source: { material_id: "request-email", label: "Dana's email" },
        deliverables: [
          { key: "proposal_summary", label: "Proposal summary" },
          { key: "kickoff_email", label: "Kickoff email" },
        ],
      },
    } as CandidateSession["policy"],
    ...overrides,
  })
}

describe("isCoworkWorkspaceSession", () => {
  it("routes on the bootstrap runtime (candidate_workspace) for a PRO Intake session", () => {
    const session = makeSession({
      policy: {
        raw_content_opt_in: false,
        retention_ttl_days: 90,
        time_limit_minutes: null,
        assessment_mode: "assessment",
        assessment_type: "pro_intake_kickoff_v1",
        // Bootstrap runtime discriminator (not yet in the typed policy).
        workspace_runtime: CANDIDATE_WORKSPACE_RUNTIME,
      } as CandidateSession["policy"],
    })
    expect(isCoworkWorkspaceSession(session)).toBe(true)
  })

  it("rejects a PRO Intake assessment without the canonical runtime", () => {
    const session = makeSession({
      policy: {
        raw_content_opt_in: false,
        retention_ttl_days: 90,
        time_limit_minutes: null,
        assessment_mode: "assessment",
        assessment_type: "pro_intake_kickoff_v1",
      },
    })
    expect(isCoworkWorkspaceSession(session)).toBe(false)
  })

  it("rejects a cowork workspace mode without the canonical runtime", () => {
    expect(isCoworkWorkspaceSession(makeSession({ workspace_modes: ["cowork"] }))).toBe(false)
  })

  it("does not match a plain data-analyst session", () => {
    expect(
      isCoworkWorkspaceSession(makeSession({ workspace_modes: ["sql", "python", "dashboard"] })),
    ).toBe(false)
  })
})

const malformedBriefs: Array<[string, unknown]> = [
  ["a non-object brief", "not-a-brief"],
  ["a brief with a blank title", { title: "   ", deliverables: [{ key: "x", label: "x" }] }],
  ["a brief with an empty deliverables list", { title: "Task", deliverables: [] }],
  ["a brief with a blank-label deliverable", { title: "Task", deliverables: [{ key: "x", label: "  " }] }],
]

describe("resolveCoworkBrief", () => {
  it("maps a valid frozen brief into the left-brief task", () => {
    const resolution = resolveCoworkBrief(sessionWithValidBrief())
    expect(resolution.status).toBe("ready")
    if (resolution.status !== "ready") throw new Error("expected a ready brief")
    expect(resolution.task.project).toBe("Bowers Research Office")
    expect(resolution.task.title).toBe("PRO Intake & Kickoff Email")
    expect(resolution.task.objective).toBe(
      "Prepare a first internal kickoff note that is useful but not overconfident.",
    )
    expect(resolution.task.primarySource).toEqual({
      materialId: "request-email",
      label: "Dana's email",
    })
    expect(resolution.task.deliverables).toEqual([
      {
        key: "proposal_summary",
        label: "Proposal summary",
        selectedArtifactId: null,
        selectedArtifactTitle: null,
        eligibleArtifactIds: [],
        linkedElsewhere: [],
      },
      {
        key: "kickoff_email",
        label: "Kickoff email",
        selectedArtifactId: null,
        selectedArtifactTitle: null,
        eligibleArtifactIds: [],
        linkedElsewhere: [],
      },
    ])
  })

  it("reports a malformed error when the frozen brief omits an objective", () => {
    const session = makeSession({
      policy: {
        raw_content_opt_in: false,
        retention_ttl_days: 90,
        time_limit_minutes: null,
        cowork_brief: {
          title: "PRO Intake & Kickoff Email",
          deliverables: [{ key: "proposal_summary", label: "Proposal summary" }],
        },
      } as CandidateSession["policy"],
    })
    expect(resolveCoworkBrief(session)).toEqual({ status: "error", reason: "malformed" })
  })

  it("reports a missing error when no brief snapshot is present — no neutral default", () => {
    // The old degrade path returned a "Task brief" + empty checklist; it must now error.
    expect(resolveCoworkBrief(makeSession())).toEqual({ status: "error", reason: "missing" })
  })

  it.each(malformedBriefs)("reports a malformed error for %s", (_label, cowork_brief) => {
    const session = makeSession({
      policy: {
        raw_content_opt_in: false,
        retention_ttl_days: 90,
        time_limit_minutes: null,
        cowork_brief,
      } as CandidateSession["policy"],
    })
    expect(resolveCoworkBrief(session)).toEqual({ status: "error", reason: "malformed" })
  })

  it("maps the session status into the ready task", () => {
    expect(resolveCoworkBrief(sessionWithValidBrief({ status: "submitted" })).status === "ready").toBe(
      true,
    )
    const submitted = resolveCoworkBrief(sessionWithValidBrief({ status: "submitted" }))
    if (submitted.status !== "ready") throw new Error("expected a ready brief")
    expect(submitted.task.status).toBe("in_review")
    const scored = resolveCoworkBrief(sessionWithValidBrief({ status: "scored" }))
    if (scored.status !== "ready") throw new Error("expected a ready brief")
    expect(scored.task.status).toBe("complete")

    for (const status of ["active", "ready", "in_progress"]) {
      const open = resolveCoworkBrief(sessionWithValidBrief({ status }))
      if (open.status !== "ready") throw new Error("expected a ready brief")
      expect(open.task.status).toBe("in_progress")
    }
    for (const status of ["void", "expired", "unexpected_status"]) {
      const closed = resolveCoworkBrief(sessionWithValidBrief({ status }))
      if (closed.status !== "ready") throw new Error("expected a ready brief")
      expect(closed.task.status).toBe("complete")
    }
  })
})

describe("buildCoworkSnapshotFromSession", () => {
  it("flags a briefError when a live session has no frozen brief", () => {
    const snapshot = buildCoworkSnapshotFromSession(makeSession())
    expect(snapshot.briefError).toEqual({ reason: "missing" })
    // Messages, progress and artifacts come from the live WS8a backend, not a fixture.
    expect(snapshot.messages).toEqual([])
    expect(snapshot.progress.steps).toEqual([])
    expect(snapshot.artifacts).toEqual([])
  })

  it("seeds the task and omits briefError when the frozen brief is valid", () => {
    const snapshot = buildCoworkSnapshotFromSession(sessionWithValidBrief())
    expect(snapshot.briefError).toBeUndefined()
    expect(snapshot.task.title).toBe("PRO Intake & Kickoff Email")
    expect(snapshot.messages).toEqual([])
  })
})

describe("coworkDocumentLook", () => {
  const ACME_LOOK = {
    light: { "doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff" },
    dark: { "doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8" },
  }
  const withLook = (look: unknown) => {
    const policy = sessionWithValidBrief().policy
    const brief = { ...((policy as Record<string, unknown>).cowork_brief as object), look }
    return sessionWithValidBrief({ policy: { ...policy, cowork_brief: brief } as CandidateSession["policy"] })
  }

  it("reads the brief's look, with or without a font family, and none when the brief has none", () => {
    for (const look of [ACME_LOOK, { ...ACME_LOOK, font_family: "Arial, Helvetica, sans-serif" }]) {
      expect(coworkDocumentLook(withLook(look))).toBe(look)
      expect(buildCoworkSnapshotFromSession(withLook(look)).briefError).toBeUndefined()
    }
    expect(coworkDocumentLook(sessionWithValidBrief())).toBeUndefined()
  })

  // S1-8: an unknown look shape in a frozen snapshot blocks the workspace, never the default look.
  it.each([
    ["a named accent", "legacy_red"],
    ["null", null],
    ["an array", [ACME_LOOK.light, ACME_LOOK.dark]],
    ["a missing theme", { light: ACME_LOOK.light }],
    ["an unknown key", { ...ACME_LOOK, density: "compact" }],
    ["an unknown token", { ...ACME_LOOK, dark: { ...ACME_LOOK.dark, "doc-bg": "#000000" } }],
    ["a missing token", { ...ACME_LOOK, light: { "doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e" } }],
    ["a short hex value", { ...ACME_LOOK, light: { ...ACME_LOOK.light, "doc-accent": "#c00" } }],
    ["a named colour", { ...ACME_LOOK, dark: { ...ACME_LOOK.dark, "doc-on-accent": "white" } }],
    ["an empty font family", { ...ACME_LOOK, font_family: "" }],
    ["a font family over 200 characters", { ...ACME_LOOK, font_family: "A".repeat(201) }],
    ["a numeric font family", { ...ACME_LOOK, font_family: 1 }],
  ])("blocks the surface for %s", (_name, look) => {
    expect(buildCoworkSnapshotFromSession(withLook(look)).briefError).toEqual({ reason: "malformed" })
    expect(coworkDocumentLook(withLook(look))).toBeUndefined()
  })

  // The server's house_style shape (architecture/document-looks.md § House style).
  const PTO = { match: "equals", text: "PTO", fill: { light: "#f8cbad", dark: "#5e3a22" } }
  const NEW_HIRE = { match: "starts_with", text: "NEW HIRE START", accent_text: true }
  const withHouse = (house_style: unknown) => withLook({ ...ACME_LOOK, house_style })
  const withRule = (rule: unknown) => withHouse({ cell_highlights: [rule] })

  it("reads a house style, an empty one, and one with no highlights", () => {
    for (const house of [{ cell_highlights: [PTO, NEW_HIRE, { ...PTO, match: "starts_with" }] }, {}, { cell_highlights: [] }]) {
      expect(coworkDocumentLook(withHouse(house))?.house_style).toBe(house)
      expect(buildCoworkSnapshotFromSession(withHouse(house)).briefError).toBeUndefined()
    }
  })

  it.each([
    ["an unknown house-style key", withHouse({ cell_highlights: [], rows: "alternate" })],
    ["a house style that is not an object", withHouse([PTO])],
    ["a null house style, which the server never emits", withHouse(null)],
    ["a highlight list that is not a list", withHouse({ cell_highlights: PTO })],
    ["13 highlights", withHouse({ cell_highlights: Array.from({ length: 13 }, (_, index) => ({ ...PTO, text: `PTO ${index}` })) })],
    ["a duplicate rule", withHouse({ cell_highlights: [PTO, { ...PTO, fill: { light: "#ffe699", dark: "#554612" } }] })],
    ["an unknown highlight key", withRule({ ...PTO, bold: true })],
    ["an unknown fill key", withRule({ ...PTO, fill: { ...PTO.fill, hover: "#ffffff" } })],
    ["a wrong match", withRule({ ...PTO, match: "contains" })],
    ["empty text", withRule({ ...PTO, text: "" })],
    ["padded text", withRule({ ...PTO, text: " PTO" })],
    ["text with a trailing no-break space", withRule({ ...PTO, text: "PTO\u00a0" })],
    ["text over 80 characters", withRule({ ...PTO, text: "P".repeat(81) })],
    ["text with a control character", withRule({ ...PTO, text: "PT\u0007O" })],
    ["both fill and accent text", withRule({ ...PTO, accent_text: true })],
    ["neither fill nor accent text", withRule({ match: "equals", text: "PTO" })],
    ["accent text false", withRule({ ...NEW_HIRE, accent_text: false })],
    ["a short hex fill", withRule({ ...PTO, fill: { light: "#fcb", dark: "#5e3a22" } })],
    ["a fill missing a theme", withRule({ ...PTO, fill: { light: "#f8cbad" } })],
  ])("blocks the surface for %s", (_name, session) => {
    expect(buildCoworkSnapshotFromSession(session).briefError).toEqual({ reason: "malformed" })
    expect(coworkDocumentLook(session)).toBeUndefined()
  })

  it("counts the text limit in code points", () => {
    expect(coworkDocumentLook(withRule({ ...PTO, text: "\u{1f4c5}".repeat(80) }))).toBeDefined()
  })
})
