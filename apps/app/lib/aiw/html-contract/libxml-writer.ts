// libxml2's HTML writer as the server stores a file (deck_html_rules.py's
// _serialize), for both deck_html_v1 and output_html_v1, and the text and
// comments around head and body that libxml2 keeps where the browser's tree
// drops or moves them.

import { decodeTexts } from "./characters"
import type { SourceTags } from "./source-scan"

export function escapeText(text: string): string {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
}

// libxml2 writes href as a URI: leading blanks go, and spaces, controls and
// non-ASCII characters become percent-encoded UTF-8.
function uriText(value: string): string {
  let uri = ""
  for (const character of value.replace(/^[ \t\n\r]+/, "")) {
    const code = character.codePointAt(0)!
    uri += code > 0x20 && code < 0x7f
      ? character
      : Array.from(new TextEncoder().encode(character), (byte) => `%${byte.toString(16).toUpperCase().padStart(2, "0")}`).join("")
  }
  return uri
}

// libxml2 2.14 copies "&{…}" up to the first "}" (HTML 4.01, B.7.1) and a
// complete "<!--…-->" in an attribute value as written, and escapes the rest.
// The next "}" and "-->" are found once and reused, so the pass stays linear.
function escapeAttribute(value: string): string {
  let text = ""
  let index = 0
  let brace = -2
  let close = -2
  while (index < value.length) {
    let end = -1
    if (value.startsWith("&{", index)) {
      if (brace !== -1 && brace < index) brace = value.indexOf("}", index)
      if (brace >= 0) end = brace + 1
    } else if (value.startsWith("<!--", index)) {
      if (close !== -1 && close < index + 2) close = value.indexOf("-->", index + 2)
      if (close >= 0) end = close + 3
    }
    if (end >= 0) {
      text += value.slice(index, end)
      index = end
      continue
    }
    const character = value[index]
    text += character === "&" ? "&amp;" : character === "<" ? "&lt;" : character === ">" ? "&gt;" : character
    index += 1
  }
  return text
}

// libxml2 quotes a value that holds only double quotes with single quotes.
export function attributeHtml(name: string, value: string, bare: boolean): string {
  if (bare) return ` ${name}`
  const text = escapeAttribute(name === "href" ? uriText(value) : value)
  if (!text.includes('"')) return ` ${name}="${text}"`
  return text.includes("'") ? ` ${name}="${text.replaceAll('"', "&quot;")}"` : ` ${name}='${text}'`
}

export type FrameItem = { type: "text"; data: string } | { type: "comment"; data: string }

export type DocumentFrame = {
  // What libxml2 keeps between <html …> and the next start tag; the browser drops its text.
  afterHtmlTag: FrameItem[]
  // What libxml2 keeps between </body> and </html>, written after </body>.
  afterBody: FrameItem[]
  // In source order, what the browser appended to the body from after </body>
  // and after </html>: all text, and the comments that follow text that is not blank.
  moved: FrameItem[]
}

const COMMENT_END = /--!?>/g

// The text and comments of a source region as both parsers read them, with
// character references decoded: a doctype and an end tag add nothing, and a
// bogus comment ("<!x>", "<?x>", "</ x>") is a comment.
function frameItems(region: string): FrameItem[] {
  const items: FrameItem[] = []
  const encoded: Array<{ type: "text"; data: string }> = []
  const text = (raw: string) => {
    if (!raw) return
    const item = { type: "text" as const, data: raw }
    if (raw.includes("&")) encoded.push(item)
    items.push(item)
  }
  let index = 0
  while (index < region.length) {
    const next = region.indexOf("<", index)
    if (next < 0) {
      text(region.slice(index))
      break
    }
    text(region.slice(index, next))
    const after = region[next + 1] ?? ""
    if (region.startsWith("<!--", next)) {
      const empty = /^-?>/.exec(region.slice(next + 4, next + 6))
      COMMENT_END.lastIndex = next + 4
      const end = empty ? null : COMMENT_END.exec(region)
      items.push({ type: "comment", data: empty ? "" : region.slice(next + 4, end ? end.index : region.length) })
      index = empty ? next + 4 + empty[0].length : end ? end.index + end[0].length : region.length
    } else if (after === "!" || after === "?" || after === "/" || /[A-Za-z]/.test(after)) {
      const found = region.indexOf(">", next)
      const data = region.slice(next + (after === "?" ? 1 : 2), found < 0 ? region.length : found)
      const bogus = (after === "!" && !/^doctype/i.test(data)) || after === "?" || (after === "/" && data !== "" && !/^[A-Za-z]/.test(data))
      if (bogus) items.push({ type: "comment", data })
      index = found < 0 ? region.length : found + 1
    } else {
      text("<")
      index = next + 1
    }
  }
  decodeTexts(encoded.map((item) => item.data)).forEach((data, index) => {
    encoded[index].data = data
  })
  return items
}

// The browser moves all text after </body> and after </html> into the body; after
// text that is not blank, it parses in the body, so later comments move too.
function movedItems(region: FrameItem[]): FrameItem[] {
  let parsesInBody = false
  return region.filter((item) => {
    if (item.type === "text") {
      parsesInBody ||= /[^\t\n\f\r ]/.test(item.data)
      return true
    }
    return parsesInBody
  })
}

/** libxml2's writing of frame items. */
export function writeFrame(items: readonly FrameItem[]): string {
  return items.map((item) => (item.type === "text" ? escapeText(item.data) : `<!--${item.data}-->`)).join("")
}

// libxml2 keeps the text and comments after <html …> and after </body>, and
// drops what follows </html>; the browser drops or moves them.
export function documentFrame(source: string, tags: SourceTags): DocumentFrame {
  const afterHtmlTag = tags.starts[0]?.name === "html" ? frameItems(source.slice(tags.starts[0].end, tags.starts[1]?.start ?? source.length)) : []
  const htmlStart = tags.htmlEnd && tags.bodyEnd !== null && tags.htmlEnd[0] >= tags.bodyEnd ? tags.htmlEnd[0] : source.length
  const afterBody = tags.bodyEnd === null ? [] : frameItems(source.slice(tags.bodyEnd, htmlStart))
  const afterHtml = tags.htmlEnd ? frameItems(source.slice(tags.htmlEnd[1])) : []
  return { afterHtmlTag, afterBody, moved: [...movedItems(afterBody), ...movedItems(afterHtml)] }
}
