/**
 * The email profile (L601): a source email, an output email and a Recovery Day
 * document_v1 email draw from one profile stylesheet (S3-1). The document_v1
 * header is a profile root with the document tokens and the session's look,
 * not the app's tokens (S3-2).
 */

import { act, cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { outputTemplateArtifact } from "@/__tests__/factories/server-format"
import { DocLookContext, docTokenDeclarations, docTokenValues } from "@/components/candidate/cowork/doc-theme-tokens"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { profileStylesheet } from "@/components/candidate/cowork/profiles"
import { MAIL_CSS } from "@/components/candidate/cowork/profiles/email"
import { SourceFrame } from "@/components/candidate/cowork/source-frame"
import { WorkspaceDocumentView } from "@/components/candidate/cowork/workspace-document-view"
import type { DocLook } from "@/lib/aiw/cowork-session"
import type { CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"
import { setThemePreference, THEME_STORAGE_KEY } from "@/lib/theme"

afterEach(() => {
  cleanup()
  window.localStorage.removeItem(THEME_STORAGE_KEY)
})

const ACME_LOOK: DocLook = {
  light: { "doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff" },
  dark: { "doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8" },
}

const SOURCE_EMAIL = `<!DOCTYPE html><html lang="en" data-profile="email"><head><meta charset="utf-8"><title>Request</title></head><body><main><header data-email><p data-field="from">Renee Ortiz</p><p data-field="to">[You]</p><p data-field="subject">Onboarding plan</p></header><section data-body><p>Hi,</p></section></main></body></html>`

const RD_EMAIL: CandidateWorkspaceDocumentV1 = {
  schema_version: "document_v1",
  presentation_type: "email",
  presentation: {},
  blocks: [
    { block_id: "from", block_type: "email_header", text: "Dana Whitfield <dana.whitfield@example.test>", attributes: { field: "from" }, marks: [] },
    { block_id: "to", block_type: "email_header", text: "[You] <you@example.test>", attributes: { field: "to" }, marks: [] },
    { block_id: "subject", block_type: "email_header", text: "SwiftSeal West: need a working day next week", attributes: { field: "subject" }, marks: [] },
    { block_id: "body", block_type: "paragraph", text: "Hi,", attributes: {}, marks: [] },
  ],
}

const srcdocStyles = (srcdoc: string) =>
  Array.from(new DOMParser().parseFromString(srcdoc, "text/html").head.querySelectorAll("style"), (style) => style.textContent)

describe("the email profile stylesheet", () => {
  it("is the one stylesheet a source email, an output email and a document_v1 email insert", async () => {
    const css = profileStylesheet("email")
    expect(css).toBe(MAIL_CSS)

    render(<SourceFrame title="Request" profile="email" body={SOURCE_EMAIL} />)
    const frame = await screen.findByTitle("Request")
    expect(srcdocStyles(frame.getAttribute("srcdoc")!)).toContain(css)
    cleanup()

    const output = outputTemplateArtifact("email.html")
    expect(output.profile).toBe("email")
    render(<FileViewerPane artifact={output} requestedTitle="email.html" loading={false} error={null} onClose={vi.fn()} />)
    const shadowStyles = Array.from(screen.getByTestId("output-page").shadowRoot!.querySelectorAll("style"), (style) => style.textContent)
    expect(shadowStyles).toContain(css)
    cleanup()

    render(<WorkspaceDocumentView document={RD_EMAIL} />)
    expect(document.head.querySelector('style[data-href="aiw-profile-email"]')?.textContent).toBe(css)
  })

  it("follows the server profile, not the file's markup, in a source frame", async () => {
    render(<SourceFrame title="Request" profile={null} body={SOURCE_EMAIL} />)
    const frame = await screen.findByTitle("Request")
    expect(srcdocStyles(frame.getAttribute("srcdoc")!)).not.toContain(MAIL_CSS)
  })
})

describe("a document_v1 email's profile root", () => {
  const tokens = (element: Element) =>
    Object.fromEntries(Object.keys(docTokenValues("light")).map((name) => [name, (element as HTMLElement).style.getPropertyValue(name)]))

  it("carries the document tokens and the session's look in both themes, and no app tokens", () => {
    const { container } = render(
      <DocLookContext value={ACME_LOOK}>
        <WorkspaceDocumentView document={RD_EMAIL} />
      </DocLookContext>,
    )
    const head = container.querySelector("header[data-email]")!
    expect(head).toHaveAttribute("data-aiw-profile", "email")
    expect(tokens(head)).toEqual(docTokenValues("light", ACME_LOOK))
    expect((head as HTMLElement).style.colorScheme).toBe("light")
    expect(head.outerHTML).not.toContain("--color-")

    act(() => setThemePreference("dark"))
    expect(tokens(head)).toEqual(docTokenValues("dark", ACME_LOOK))
    expect((head as HTMLElement).style.colorScheme).toBe("dark")
  })

  it("carries the base document tokens without a look", () => {
    const { container } = render(<WorkspaceDocumentView document={RD_EMAIL} />)
    expect(tokens(container.querySelector("header[data-email]")!)).toEqual(docTokenValues("light"))
  })
})

describe("the email profile's page and body type", () => {
  const style = (element: Element) => getComputedStyle(element)
  // The page and body as the S0 pick (variant A) draws them: [page padding top
  // and left, font, size], the column (the body section), then the margins of
  // the second block, a heading, a list and a second list item.
  const drawn = (page: Element) => {
    const body = page.querySelector("section[data-body]")!
    const [, heading, list] = Array.from(body.children)
    return [
      [style(page).paddingTop, style(page).paddingLeft, style(page).fontFamily, style(page).fontSize],
      style(body).maxWidth,
      [style(heading).marginTop, style(heading).fontSize, style(list).marginTop, style(list).paddingLeft, style(list.children[1]).marginTop],
    ]
  }
  const PAGE = [["28px", "40px", "system-ui, sans-serif", "15px"], "640px", ["20px", "18px", "14px", "22px", "6px"]]
  const FIELDS = '<header data-email><p data-field="from">Renee Ortiz</p><p data-field="to">[You]</p><p data-field="subject">Onboarding plan</p></header>'
  const BODY = '<section data-body><p>Hi,</p><h2>Week one</h2><ol><li>Plan</li><li>Schedule</li></ol></section>'

  // Acme v6 02_welcome_email_draft: an output with no stylesheet (L603 Q1 A).
  const OUTPUT = `<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="email"><head><meta charset="utf-8"><title></title></head><body><main data-doc><header data-email><p data-field="from" data-id="from">[You]</p><p data-field="to" data-id="to">Jordan Ellis</p><p data-field="subject" data-id="subject">Welcome</p></header><section data-body><p data-id="b-1">Hi Jordan,</p><h2 data-id="b-2">Week one</h2><ul><li data-id="b-3">Monday</li><li data-id="b-4">Tuesday</li></ul></section></main></body></html>`
  const mountEmail = (content: string, look?: DocLook) => {
    const template = outputTemplateArtifact("email.html")
    const output = { ...template, latest_revision: { ...template.latest_revision!, content } }
    render(<DocLookContext value={look}><FileViewerPane artifact={output} requestedTitle="email.html" loading={false} error={null} onClose={vi.fn()} /></DocLookContext>)
    return screen.getByTestId("output-page").shadowRoot!.querySelector("main[data-doc]")!
  }

  it("draws an output with no stylesheet in the platform font, not the look's", () => {
    expect(drawn(mountEmail(OUTPUT, { ...ACME_LOOK, font_family: "Georgia, serif" }))).toEqual(PAGE)
  })

  it("keeps a stored output's own rules (the Acme v5 template look)", () => {
    const v5 = "*{box-sizing:border-box;margin:0;padding:0}main[data-doc]{max-width:680px;margin:0 auto;padding:8px 0 40px}section,div,figure{display:flex;flex-direction:column;gap:12px}section[data-body]{padding:20px 24px}"
    const page = mountEmail(OUTPUT.replace("</head>", `<style>${v5}</style></head>`))
    const [, heading, list] = Array.from(page.querySelector("section[data-body]")!.children)
    expect([style(page).paddingTop, style(page).paddingLeft, style(heading).marginTop, style(list).marginTop]).toEqual(["8px", "0px", "0px", "0px"])
  })

  it("draws a source's page on its main, or on its body without one, with an unlimited header, and keeps a stored source's type", () => {
    // The frame's token stylesheet, then the profile (buildSourceSrcdoc).
    const html = document.documentElement
    const css = Object.assign(document.createElement("style"), { textContent: `:root{${docTokenDeclarations("light")}}\n${profileStylesheet("email")}` })
    html.setAttribute("data-profile", "email")
    document.head.append(css)
    try {
      document.body.innerHTML = `<main>${FIELDS}${BODY}</main>`
      const main = document.querySelector("main")!
      // Only the body section has the column (variant A): the page and header have no max-width.
      const limits = (page: Element) => [style(page).maxWidth, style(page.querySelector("header[data-email]")!).maxWidth]
      expect(drawn(main)).toEqual(PAGE)
      expect(limits(main)).toEqual(["none", "none"])
      expect([style(document.body).marginTop, style(document.body).paddingTop]).toEqual(["0px", "0px"])
      document.body.innerHTML = `${FIELDS}${BODY}`
      expect(drawn(document.body)).toEqual(PAGE)
      expect(limits(document.body)).toEqual(["none", "none"])
      // Acme v1-v5 leader_request's stored rules, after the profile: its type
      // and one padding, on main; its body in the 40rem column. L605 covers
      // outputs only.
      const v5 = Object.assign(document.createElement("style"), { textContent: 'body{margin:0;font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}main{max-width:760px;margin:0 auto;padding:28px 32px 48px}p,ul,ol{margin:0 0 12px}' })
      document.head.append(v5)
      document.body.innerHTML = `<main>${FIELDS}${BODY}</main>`
      const stored = document.querySelector("main")!
      const paragraph = stored.querySelector("section[data-body] > p")!
      expect([style(paragraph).fontSize, style(paragraph).lineHeight, style(stored).maxWidth, style(stored.querySelector("section[data-body]")!).maxWidth])
        .toEqual(["16px", "24.8px", "760px", "640px"]) // 24.8px: 1.55 of 16px
      expect([style(document.body).paddingTop, style(stored).paddingLeft, style(stored.querySelector("ol")!).marginTop]).toEqual(["0px", "32px", "0px"])
      v5.remove()
    } finally {
      html.removeAttribute("data-profile")
      css.remove()
      document.body.innerHTML = ""
    }
  })
})
