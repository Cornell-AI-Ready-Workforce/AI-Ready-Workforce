// An output_html_v1 file in the app: read through the browser validator
// mirror, then mounted from its validated tree in a Shadow DOM host
// (architecture/output-html-v1.md § Styles, Rendering). Plain DOM, no React.

import type { ResolvedTheme } from "@/lib/theme"
import { OUTPUT_ROOT_ATTRIBUTE, outputDom } from "@/lib/aiw/output-html/mount"
import { readOutput, type OutputProfile, type SanitizedOutput } from "@/lib/aiw/output-html/sanitize"
import { declaredProperties, replaceRootSelectors, styleDeclarations } from "@/lib/aiw/output-html/css-styles"
import { descendants } from "@/lib/aiw/output-html/tree"
import type { DocLook } from "@/lib/aiw/cowork-session"

import { docTokenDeclarations } from "@/components/candidate/cowork/doc-theme-tokens"
import { profileStylesheet } from "@/components/candidate/cowork/profiles"
import { decorateMail, PARTICIPANT_NAME } from "@/components/candidate/cowork/profiles/email"
import { HOUSE_STYLE_DOCUMENT_CSS } from "@/components/candidate/cowork/profiles/house-style"
import { drawCharts } from "./output-charts"

/** The contract's text elements; each carries a data-id. */
export const OUTPUT_TEXT_ELEMENTS = ["h1", "h2", "h3", "h4", "p", "li", "td", "th", "figcaption", "blockquote", "aside[data-notes]"]
  .map((tag) => `${tag}[data-id]`)
  .join(",")

// Nodes the app draws inside the document (the email profile's nodes, charts).
// The contract allows no such attribute, so a stored file never carries one.
export const RENDER_MARKER = "data-aiw-render"
const ROOT_SELECTOR = `[${OUTPUT_ROOT_ATTRIBUTE}]`
const CHART_SERIES = [1, 2, 3, 4, 5, 6]

export type OutputDocument = {
  profile: OutputProfile
  canonical: string
  // The validator's reading: the validated tree, its text projection and Markdown.
  output: SanitizedOutput
  // The stored stylesheet, with :root mapped to the wrapper element.
  css: string
  // The validated tree as DOM: the html wrapper (the root marker, the root's
  // attributes) holding the body. It is never mounted; drafts copy it.
  root: HTMLElement
  body: HTMLElement
}

export function readOutputDocument(html: string): { document: OutputDocument; rule: null } | { document: null; rule: string } {
  const reading = readOutput(html)
  if (reading.output === null) return { document: null, rule: reading.rule }
  const { output } = reading
  const root = outputDom(window.document, output.root)
  return {
    document: {
      profile: output.profile,
      canonical: output.canonical,
      output,
      // The document's :root rules apply to the wrapper, never to :host.
      css: replaceRootSelectors(output.css, ROOT_SELECTOR),
      root,
      body: root.querySelector("body")!,
    },
    rule: null,
  }
}

const SERIES_RULES = CHART_SERIES.map((index) => [
  `.aiw-chart-fill-${index}{fill:var(--chart-${index})!important;stroke:none!important}`,
  `.aiw-chart-line-${index}{fill:none!important;stroke:var(--chart-${index})!important;stroke-width:2px!important}`,
].join("")).join("")

// The app's own rules inside the shadow root, after the document's and the
// profile's: the document cannot use !important, so these win. Empty text
// elements keep one line and show no mark (L586). Text shows no box, neither
// under the pointer nor in edit: the caret alone shows where the text goes
// (L743). An edit begun from the keyboard keeps the focus outline (DESIGN.md
// §5; output-editing.ts startedBy). The element a refused save names keeps
// its outline.
// Charts are the app's.
const APP_CSS = [
  `${ROOT_SELECTOR}{display:block;min-height:100%}`,
  "svg{overflow:hidden!important}",
  "[data-id]:empty::after{content:\"\\200b\"}",
  "[contenteditable]{outline:none!important;cursor:text}",
  ":host([data-output-keyboard]) [contenteditable]{outline:2px solid var(--color-accent)!important;outline-offset:3px!important}",
  "[data-output-highlight]{outline:2px solid var(--color-accent)!important;outline-offset:3px!important}",
  // Read-only views and History hide an empty Cc or Bcc row (DESIGN.md).
  `:host(:not([data-output-editable])) header[data-email] > :is([${RENDER_MARKER}]:has(+ p:is([data-field="cc"],[data-field="bcc"]):empty),p:is([data-field="cc"],[data-field="bcc"]):empty){display:none!important}`,
  `[${RENDER_MARKER}][data-chart-render]{display:block;user-select:none}`,
  `[${RENDER_MARKER}][data-chart-render] svg{display:block;width:100%;height:auto}`,
  ".aiw-chart-grid{stroke:var(--doc-rule)!important;fill:none!important}",
  ".aiw-chart-base{stroke:var(--doc-muted)!important;fill:none!important}",
  ".aiw-chart-tick{fill:var(--doc-muted)!important;stroke:none!important}",
  ".aiw-chart-label{fill:var(--doc-fg)!important;stroke:none!important}",
  SERIES_RULES,
].join("\n")

function tokenCss(theme: ResolvedTheme, look: DocLook | undefined): string {
  // all:initial keeps the workspace's text styles out; color-scheme makes the
  // initial text colour follow the theme; the page colour fills the host
  // below a short document.
  return `:host{all:initial;${docTokenDeclarations(theme, look)};background:var(--doc-bg)}`
}

const mountedRoots = new WeakMap<ShadowRoot, Element>()

// The profile stylesheet is the output's base layer (design 2.6, Q1 A): in a
// cascade layer, so every rule of the document's own stylesheet (its template
// look, set_font, Assistant CSS) wins over it. The email header stays
// platform-owned (L589): the email stylesheet comes after the document's,
// outside the layer, as before; only its page rules sit in the layer (email.ts).
// A document in a session whose look has a house style takes the house style's
// document rules in the same layer, after the profile (L624), so the
// document's own rules and set_font still win over them. A stored rule wins
// per property, so a stored colour would meet a house background (or the
// reverse): a document that declares any colour or background draws without
// the house style.
function profileStyles(document: OutputDocument, look: DocLook | undefined): [base: string, owned: string] {
  const css = profileStylesheet(document.profile)
  if (document.profile === "email") return ["", css]
  const house = document.profile === "document" && look?.house_style && !declaresColour(document.output) ? `\n${HOUSE_STYLE_DOCUMENT_CSS}` : ""
  return [css ? `@layer profile{\n${css}${house}\n}` : "", ""]
}

const COLOUR_PROPERTIES = new Set(["color", "background", "background-color"])

/** Whether the stored stylesheet or a style attribute declares a colour or background. */
function declaresColour(output: SanitizedOutput): boolean {
  if ([...declaredProperties(output.css)].some((name) => COLOUR_PROPERTIES.has(name))) return true
  for (const element of descendants(output.root)) {
    const style = element.attributes.get("style")
    if (style && styleDeclarations(style).some((declaration) => COLOUR_PROPERTIES.has(declaration.name.toLowerCase()))) return true
  }
  return false
}

/**
 * Mounts a wrapper (the draft's own, so edits live there) in the host's
 * shadow root with the theme tokens, its profile's stylesheet (the base
 * layer with a document's house style, or an email's L589 look after the
 * document's), the document's
 * stylesheet and the app's rules. The same wrapper on
 * the same host is never moved again; a theme change only rewrites the token
 * rule. frameCss adds the deck frame rules; look is the session's look.
 */
export function mountOutput(
  host: Element,
  document: OutputDocument,
  root: Element,
  theme: ResolvedTheme,
  frameCss = "",
  look?: DocLook,
): ShadowRoot {
  const existing = host.shadowRoot
  if (existing && mountedRoots.get(existing) === root) {
    existing.firstElementChild!.textContent = tokenCss(theme, look)
    return existing
  }
  const shadow = existing ?? host.attachShadow({ mode: "open" })
  const ownerDocument = host.ownerDocument
  const [base, owned] = profileStyles(document, look)
  const styles = [tokenCss(theme, look), base, document.css, owned, `${APP_CSS}\n${frameCss}`].map((css) => {
    const style = ownerDocument.createElement("style")
    style.textContent = css
    return style
  })
  shadow.replaceChildren(...styles, root)
  mountedRoots.set(shadow, root)
  drawCharts(shadow)
  return shadow
}

/** The email profile's drawn nodes, with the save-time date (L589) and "me" for a From named "[You]" (L742). */
export function decorateEmail(main: Element, date: string | null): void {
  const header = main.querySelector("header[data-email]")
  if (header) decorateMail(header, date, null, PARTICIPANT_NAME)
}

/** The system-owned date an email shows: the time of the revision on screen. */
export function outputEmailDate(createdAt: string | undefined): string | null {
  const date = createdAt ? new Date(createdAt) : null
  if (!date || Number.isNaN(date.getTime())) return null
  return date.toLocaleString([], { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })
}
