/**
 * The session wrapper hands the brief's look to the workspace's source frames
 * and output documents. The workspace is a stand-in that renders
 * the real SourceFrame and output view, so this file tests the wrapper alone.
 */

import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { outputTemplateArtifact } from "@/__tests__/factories/server-format"
import { docTokenDeclarations } from "@/components/candidate/cowork/doc-theme-tokens"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { SourceFrame } from "@/components/candidate/cowork/source-frame"
import { buildSourceSrcdoc } from "@/components/candidate/cowork/source-frame-document"
import type { DocLook } from "@/lib/aiw/cowork-session"
import type { CandidateSession } from "@/lib/aiw/types"

const SOURCE = `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Plan</title></head><body><h1>Plan</h1></body></html>`

vi.mock("@/actions/session", () => ({ submitCoworkSession: vi.fn() }))
vi.mock("@/components/candidate/cowork/cowork-workspace", () => ({
  CoworkWorkspace: () => (
    <>
      <SourceFrame title="Plan" profile={null} body={SOURCE} />
      <FileViewerPane artifact={outputTemplateArtifact("document.html")} requestedTitle="document.html" loading={false} error={null} onClose={() => {}} />
    </>
  ),
}))

import { CoworkWorkspaceSession } from "@/components/candidate/cowork/cowork-workspace-session"

afterEach(cleanup)

const ACME_LOOK: DocLook = {
  light: { "doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff" },
  dark: { "doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8" },
}

function session(look?: DocLook): CandidateSession {
  return {
    id: "session-1", organization_id: "org-1", task_family_id: "tf-1", candidate_id: "cand-1", status: "in_progress",
    final_response: null, created_at: "2026-11-10T00:00:00Z", updated_at: "2026-11-10T00:00:00Z", task_prompt: "Plan.",
    workspace_modes: ["cowork"],
    policy: {
      raw_content_opt_in: false, retention_ttl_days: 90, time_limit_minutes: null, preflight_acknowledged: true,
      workspace_runtime: "candidate_workspace",
      cowork_brief: {
        title: "Onboarding plan", objective: "Write the plan.", deliverables: [{ key: "plan", label: "Plan" }],
        ...(look ? { look } : {}),
      },
    } as CandidateSession["policy"],
  }
}

async function rendered(look?: DocLook) {
  render(<CoworkWorkspaceSession session={session(look)} />)
  const frame = await screen.findByTitle("Plan")
  const tokens = screen.getByTestId("output-page").shadowRoot!.firstElementChild!.textContent
  return { srcdoc: frame.getAttribute("srcdoc"), tokens }
}

describe("CoworkWorkspaceSession document look", () => {
  it("gives the brief's look to a source frame and an output document", async () => {
    const { srcdoc, tokens } = await rendered(ACME_LOOK)
    expect(srcdoc).toBe(buildSourceSrcdoc(SOURCE, null, "light", ACME_LOOK))
    expect(tokens).toContain(docTokenDeclarations("light", ACME_LOOK))
  })

  it("renders both as today when the brief has no look", async () => {
    const { srcdoc, tokens } = await rendered()
    expect(srcdoc).toBe(buildSourceSrcdoc(SOURCE, null, "light"))
    expect(tokens).toContain(docTokenDeclarations("light"))
  })
})
