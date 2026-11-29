import { readFileSync } from "node:fs"

import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies } = vi.hoisted(() => ({ mockCookies: vi.fn() }))

vi.mock("next/headers", () => ({ cookies: mockCookies }))

import { served } from "@/__tests__/factories/server-format"
import { POST as saveCandidateArtifactRevision } from "@/app/api/candidate/[sessionId]/workspace/artifacts/[artifactId]/revisions/route"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { CandidateApiClient } from "@/lib/aiw/candidate-client"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"
import { candidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"
import { appPath } from "@/__tests__/test-paths"

const SAMPLE = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")
const SESSION = "session-1"
const CSRF_COOKIE = assessmentSessionCookieNames(SESSION).csrf

const DECK: CandidateWorkspaceArtifact = served({
  artifact_id: "artifact-deck",
  tenant_id: "tenant-a",
  session_id: SESSION,
  artifact_type: "html",
  title: "q3-workforce-plan.html",
  status: "active",
  latest_revision_id: "revision-a",
  latest_revision: {
    revision_id: "revision-a",
    tenant_id: "tenant-a",
    session_id: SESSION,
    artifact_id: "artifact-deck",
    parent_revision_id: null,
    revision_number: 1,
    content: SAMPLE,
    content_hash: "a".repeat(64),
    metadata: { path: "outputs/q3-workforce-plan.html", content_mode: "deck_html_v1" },
    created_by_actor: "assistant",
    created_from_changeset_id: null,
    created_at: "2026-10-11T12:00:00Z",
  },
  created_by_actor: "assistant",
  created_at: "2026-10-11T12:00:00Z",
  updated_at: "2026-10-11T12:00:00Z",
})

// The API's refusal of a stale expected_text, as apps/api/app/main.py writes it.
const UPSTREAM_REFUSAL = {
  detail: "deck_html_invalid:expected_text",
  error_code: "deck_html_invalid",
  error_detail: "deck_html_invalid:expected_text",
  request_id: "upstream-request-id",
  rule: "expected_text",
  element_id: "s3-b2",
  op_kind: "set_text",
}

// The browser's fetch: the app's own route handler serves /api/candidate,
// and the API behind it refuses every save.
function stubNetwork() {
  const upstreamBodies: Array<Record<string, unknown>> = []
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.startsWith("/api/candidate/")) {
      return saveCandidateArtifactRevision(
        new Request(`https://app.test${url}`, init),
        { params: Promise.resolve({ sessionId: SESSION, artifactId: DECK.artifact_id }) },
      )
    }
    upstreamBodies.push(JSON.parse(new TextDecoder().decode(init?.body as ArrayBuffer)))
    return Response.json(UPSTREAM_REFUSAL, { status: 409 })
  }))
  return upstreamBodies
}

function canvas(): ShadowRoot {
  return screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!
}

beforeEach(() => {
  vi.stubEnv("AIW_API_BASE_URL", "https://api.aiw.example.test")
  vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
  const values = candidateSessionCookies(SESSION)
  mockCookies.mockResolvedValue({
    get: (name: string) => values[name] === undefined ? undefined : { value: values[name] },
  })
  document.cookie = `${CSRF_COOKIE}=${values[CSRF_COOKIE]}`
})

afterEach(() => {
  cleanup()
  document.cookie = `${CSRF_COOKIE}=; expires=Thu, 01 Jan 1970 00:00:00 GMT`
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

describe("a deck save refused by the API", () => {
  it("shows the refused rule through the proxy and the client, marks the element and keeps the draft", async () => {
    const upstreamBodies = stubNetwork()
    const client = new CandidateApiClient(SESSION)
    render(
      <FileViewerPane
        artifact={DECK}
        requestedTitle="q3-workforce-plan.html"
        loading={false}
        error={null}
        editable
        onSave={(input) => client.saveWorkspaceArtifactRevision(DECK.artifact_id, input)}
        onClose={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    const bullet = canvas().querySelector('[data-id="s3-b2"]') as HTMLElement
    fireEvent.click(bullet)
    ;(bullet.lastChild as Text).data = " roles open longer than 90 days"
    fireEvent.input(bullet)
    fireEvent.click(screen.getByRole("button", { name: "Slide 1" }))

    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    expect(await screen.findByRole("alert")).toHaveTextContent("The text you edited no longer matches the saved deck. Cancel the change, then edit it again.")
    expect(canvas().querySelector("section[data-deck-current]")).toHaveAttribute("data-slide", "3")
    expect(canvas().querySelector('[data-id="s3-b2"]')).toHaveAttribute("data-deck-highlight")
    expect(canvas().querySelector('[data-id="s3-b2"]')).toHaveTextContent("90 days")
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()

    // A retry of the same ops keeps the client save id; changed ops get a new one.
    fireEvent.click(screen.getByRole("button", { name: /Retry Save/ }))
    await vi.waitFor(() => expect(upstreamBodies).toHaveLength(2))
    const edited = canvas().querySelector('[data-id="s3-b2"]') as HTMLElement
    fireEvent.click(edited)
    ;(edited.lastChild as Text).data = " roles open longer than 120 days"
    fireEvent.input(edited)
    fireEvent.click(await screen.findByRole("button", { name: /^Save/ }))
    await vi.waitFor(() => expect(upstreamBodies).toHaveLength(3))
    expect(upstreamBodies[0]).toMatchObject({ base_revision_id: "revision-a", ops: [{ kind: "set_text", id: "s3-b2" }] })
    expect(upstreamBodies[1].client_save_id).toBe(upstreamBodies[0].client_save_id)
    expect(upstreamBodies[2].client_save_id).not.toBe(upstreamBodies[0].client_save_id)
  })
})
