import { fontFamily } from "@/design/tokens"
import type { ResolvedTheme } from "@/lib/theme"

import type { DocLook } from "@/lib/aiw/cowork-session"
import type { WorkspaceProfile } from "@/lib/aiw/workspace-artifact-types"

import { docTokenDeclarations } from "./doc-theme-tokens"
import { MAIL_FRAME_SCRIPT } from "./profiles/email"
import { HOUSE_STYLE_DOCUMENT_CSS } from "./profiles/house-style"
import { profileStylesheet } from "./profiles/index"
import { SOURCE_FRAME_BRIDGE_SCRIPT } from "./source-frame-bridge-script"

// architecture/source-html-v1.md § Rendering. The frame inherits the app's
// frame-src 'none' header; this policy adds the rest. No browser applies CSP to
// WebRTC yet: `webrtc 'block'` takes effect where one does (H21).
export const SOURCE_FRAME_CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'; base-uri 'none'; webrtc 'block'"

// Both themes, so a theme change over the bridge needs no new stylesheet. The
// frame is a document of its own, so it also declares the app's sans font
// (globals.css :root): a profile draws --font-sans, as an output does in the
// app's shadow root.
const tokenStylesheet = (look?: DocLook) =>
  `:root{--font-sans:${fontFamily.sans};${docTokenDeclarations("light", look)}}:root[data-theme="dark"]{${docTokenDeclarations("dark", look)}}`

// A strict subset of the HTML tokenizer, so every prefix it accepts parses the
// same way in a browser. Only HTML ASCII whitespace separates (JavaScript's \s
// also matches characters such as U+00A0, which HTML reads as part of a tag
// name). A quote is allowed only as an attribute value's delimiter.
const WS = String.raw`[\t\n\f\r ]`
const VALUE = String.raw`(?:"[^"]*"|'[^']*'|[^\t\n\f\r "'=<>\x60]+)`
const NAME = String.raw`[A-Za-z][A-Za-z0-9_:.-]*`
const ATTRIBUTES = `(?:${WS}+${NAME}(?:${WS}*=${WS}*${VALUE})?)*`
// One attribute of a list ATTRIBUTES matched: its name and its raw value.
const ATTRIBUTE_ITEM = new RegExp(`${WS}+(${NAME})(?:${WS}*=${WS}*(${VALUE}))?`, "g")
// Nothing before head, head without attributes, and meta[charset] as head's
// first child (the pack validator's rule; the shared corpus is
// apps/api/fixtures/source_html_v1/head_prefix_cases.json). Group 1 ends at
// "<html"; group 2 ends after the meta element; group 3 is the meta's
// attributes.
const SOURCE_HEAD = new RegExp(
  `^(${WS}*<!doctype${WS}+html${WS}*>${WS}*<html)(${ATTRIBUTES}${WS}*>${WS}*<head${WS}*>${WS}*<meta(${ATTRIBUTES})${WS}*/?>)`,
  "i",
)

function unquote(value: string): string {
  return /^["']/.test(value) ? value.slice(1, -1) : value
}

// The meta must have exactly one attribute: charset="utf-8".
function isCharsetMeta(attributes: string): boolean {
  const items = Array.from(attributes.matchAll(ATTRIBUTE_ITEM))
  return items.length === 1 && items[0][1].toLowerCase() === "charset"
    && items[0][2] !== undefined && unquote(items[0][2]).toLowerCase() === "utf-8"
}

/**
 * The srcdoc for a stored source: `data-theme` on html, then the CSP meta, the
 * token stylesheet and the bridge script directly after meta[charset]. A source
 * whose server profile is document or email also gets that profile's
 * stylesheet (L601), and an email gets its decorator (L589) in the bridge's
 * script element; any other source gets neither. A document source in a
 * session whose look has a house style also gets the house style's document
 * rules after the profile stylesheet (L623). The stored body is read, never changed. Null for any other start,
 * because the CSP must come before every authored script.
 */
export function buildSourceSrcdoc(body: string, profile: WorkspaceProfile, theme: ResolvedTheme, look?: DocLook): string | null {
  const head = SOURCE_HEAD.exec(body)
  if (!head || !isCharsetMeta(head[3])) return null
  const email = profile === "email"
  const css = profileStylesheet(profile)
  const houseStyle = profile === "document" && look?.house_style
  const additions = [
    `<meta http-equiv="Content-Security-Policy" content="${SOURCE_FRAME_CSP}">`,
    `<style>${tokenStylesheet(look)}</style>`,
    css ? `<style>${css}</style>` : "",
    houseStyle ? `<style>${HOUSE_STYLE_DOCUMENT_CSS}</style>` : "",
    `<script>${SOURCE_FRAME_BRIDGE_SCRIPT}${email ? `\n${MAIL_FRAME_SCRIPT}` : ""}</script>`,
  ].join("")
  return `${head[1]} data-theme="${theme}"${head[2]}${additions}${body.slice(head[0].length)}`
}
