/** The session look reaches source frames and every output profile in both themes. */

import { act, cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { outputTemplateArtifact } from "@/__tests__/factories/server-format"
import { DocLookContext } from "@/components/candidate/cowork/doc-theme-tokens"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { SourceFrame } from "@/components/candidate/cowork/source-frame"
import { buildSourceSrcdoc } from "@/components/candidate/cowork/source-frame-document"
import type { DocLook } from "@/lib/aiw/cowork-session"
import { setThemePreference, THEME_STORAGE_KEY } from "@/lib/theme"

afterEach(() => {
  cleanup()
  window.localStorage.removeItem(THEME_STORAGE_KEY)
})
const RED_LIGHT = "--doc-accent:#c50f2d;--doc-accent-fill:#c8102e;--doc-on-accent:#ffffff"
const RED_DARK = "--doc-accent:#f4878f;--doc-accent-fill:#6b1d25;--doc-on-accent:#f8e7e8"
const ACME_LOOK: DocLook = {
  light: { "doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff" },
  dark: { "doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8" },
}

const SOURCE = `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Plan</title></head><body><h1>Plan</h1></body></html>`

describe("the source frame stylesheet", () => {
  it("takes the session's look in the workspace frame", async () => {
    render(
      <DocLookContext value={ACME_LOOK}>
        <SourceFrame title="Plan" profile={null} body={SOURCE} />
      </DocLookContext>,
    )
    const frame = await screen.findByTitle("Plan")
    expect(frame.getAttribute("srcdoc")).toBe(buildSourceSrcdoc(SOURCE, null, "light", ACME_LOOK))
  })
})

describe("the output mount", () => {
  it.each(["document.html", "email.html", "deck.html"])("shows %s with the session's look and follows the theme", (name) => {
    const artifact = outputTemplateArtifact(name)
    const { container } = render(
      <DocLookContext value={ACME_LOOK}>
        <FileViewerPane artifact={artifact} requestedTitle={name} loading={false} error={null} editable onSave={vi.fn()} onClose={vi.fn()} />
      </DocLookContext>,
    )
    const tokenRules = () =>
      [screen.getByTestId("output-page"), ...container.querySelectorAll("[data-slide-thumb] span")]
        .map((host) => host.shadowRoot?.firstElementChild?.textContent ?? "")
        .filter(Boolean)
    expect(tokenRules().length).toBeGreaterThan(0)
    for (const rule of tokenRules()) expect(rule).toContain(RED_LIGHT)

    act(() => setThemePreference("dark"))
    for (const rule of tokenRules()) expect(rule).toContain(RED_DARK)
  })
})
