// The server parses with libxml2's strict HTML parser, checks the tree, and
// then reads the source again with Python's html.parser (its source guard).
// The browser parser repairs instead of failing, and repairs differently. One
// linear pass over the source records what the server sees there: the source
// guard's first refusal, the strict-parse failures libxml2 reports, and where
// libxml2's tree differs from the browser's. The source is never reparsed.
// One difference stays: libxml2 closes an unclosed link at the end of its
// parent, and the browser reopens it in the text that follows, so the browser
// refuses that source as source_repaired.
// deck_html_v1 and output_html_v1 share this pass; a ScanPolicy holds what
// differs between the formats.

const HTML_SPACE = /[\t\n\f ]/
const COMMENT_END = /--!?>/g
// libxml2's blanks: text made only of these, also as character references, implies no element.
const BLANKS = /^(?:[\t\n\r ]|&#0*(?:9|10|13|32)(?![0-9]);?|&#[xX]0*(?:9|[aAdD]|20)(?![0-9a-fA-F]);?|&Tab;|&NewLine;)*$/
// libxml2's limit on open elements, html, head and body included: a start tag
// that would open the next one fails its strict parse.
const LIBXML_MAX_DEPTH = 256
// html.parser's CDATA_CONTENT_ELEMENTS and RCDATA_CONTENT_ELEMENTS: their
// text is raw until an end tag of their name, so no tag hides inside.
// libxml2 and the browser read these the same way, script escapes aside.
const RAW_TEXT_TAGS = new Set(["script", "style", "xmp", "iframe", "noembed", "noframes", "textarea", "title"])
// The server's VOID_TAGS, HTML's void elements: only these may end with a
// self-closing slash anywhere, and html.parser's guard never holds one open.
export const HTML_VOID_TAGS = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"])
// Elements the HTML parser may supply when the source omits them.
export const IMPLIED_TAGS = new Set(["html", "head", "body"])
// The elements that make libxml2 supply a head when the source starts with one.
const HEAD_CONTENT = new Set(["script", "style", "meta", "link", "title", "base"])
// libxml2 reports an end tag that closes one of these while it is still open.
const END_TAG_REQUIRED = new Set(["strong", "em", "b", "i", "u", "s", "small", "big", "tt", "strike", "font", "sub", "sup"])
// libxml2 ignores, and reports, an end tag that would close an open element of higher priority.
const END_PRIORITY: ReadonlyMap<string, number> = new Map([
  ["div", 150], ["td", 160], ["th", 160], ["tr", 170], ["thead", 180], ["tbody", 180], ["tfoot", 180],
  ["table", 190], ["head", 200], ["body", 200], ["html", 220],
])
export const TABLE_PARTS = new Set(["thead", "tbody", "tr", "td", "th"])
export const TABLE_CONTEXT = new Set(["table", "thead", "tbody", "tr"])
// libxml2 closes an open paragraph before these start tags, as the browser does.
export const CLOSES_PARAGRAPH = new Set(["h1", "h2", "h3", "p", "div", "ul", "ol", "table", "li", "td", "th", "tr", "tbody"])
// The start tags before which libxml2 2.14 closes a paragraph that is the
// current element, found by parsing each HTML tag name. An end tag for that
// paragraph then fails libxml2's strict parse.
export const LIBXML_CLOSES_PARAGRAPH = new Set([
  ...CLOSES_PARAGRAPH, "address", "blockquote", "caption", "center", "col", "colgroup", "dd", "dir", "dl", "dt",
  "fieldset", "form", "frameset", "h4", "h5", "h6", "hr", "listing", "menu", "pre", "tfoot", "title", "xmp",
])

// One start tag as written, with its attribute names in order of first
// appearance and the attributes written without a value: libxml2 keeps those
// bare, and the browser's tree does not show them.
export type SourceStart = { name: string; start: number; end: number; names: string[]; bare: Set<string> }

/** One start tag as the format's policy reads it. */
export type ScannedTag = {
  name: string
  // Attribute names in order of first appearance.
  names: string[]
  // An attribute's last value, decoded; "" when absent or bare.
  value: (name: string) => string
  // Attributes written, repeats included.
  count: number
  selfClosing: boolean
}

export type ScanPolicy = {
  // html.parser's syntax guard: a start tag that is not void may end with "/>".
  selfCloses: (name: string, tags: SourceTags) => boolean
  // The source guard's refusal for this start tag, or null.
  guard: (tag: ScannedTag, tags: SourceTags) => string | null
  // After libxml2's automatic closes: what the server answers for an element
  // libxml2 keeps where the browser moves it, or null. It may also record a
  // strict-parse failure that only this format's markup reaches.
  read: (tag: ScannedTag, tags: SourceTags) => string | null
  // libxml2 holds this element open after its start tag.
  opens: (tag: ScannedTag) => boolean
  // The source guard's refusal for an end tag or a <!DOCTYPE …> declaration
  // that starts at this source index, or null.
  end?: (name: string, start: number, tags: SourceTags) => string | null
  declaration?: (start: number, tags: SourceTags) => string | null
  // What the server answers for text that is not blank, at this source index, where the browser moves it, or null.
  text?: (text: string, start: number, tags: SourceTags) => string | null
  // libxml2 supplies a body before this start tag, which is not head content,
  // while no body is open; without the hook, every such tag does.
  impliesBody?: (name: string, tags: SourceTags) => boolean
}

export type SourceTags = {
  counts: Map<string, number>
  // Each start tag's first data-id, decoded.
  ids: string[]
  openTables: number
  starts: SourceStart[]
  // The open tags: an end tag closes the last open tag of its name, and a
  // start tag closes a paragraph or list item as libxml2 does.
  open: string[]
  // The source guard's first refusal.
  guard: string | null
  // The server's source check before libxml2 parses: a self-closing slash
  // on an element that is not void, a title outside head, or a second title.
  early: string | null
  // That check's open tags as html.parser reads them: every start tag that is
  // not void, until an end tag of its name closes it and everything after it.
  guardOpen: string[]
  // How many of each tag guardOpen holds, so no end tag searches for a tag that is not open.
  guardCounts: Map<string, number>
  // libxml2's strict parser fails on this source.
  parseFailure: boolean
  // What the server answers for the first element libxml2 keeps where it was
  // written and the browser drops or moves.
  moved: string | null
  // A start tag or text has been read.
  content: boolean
  // libxml2's head and body: written, or supplied before an element that needs one.
  head: boolean
  headOpen: boolean
  body: boolean
  // An element libxml2 places directly under html, after </body>.
  htmlChild: boolean
  // Content after </html>, which libxml2 places beside the root.
  afterHtml: boolean
  // The end of the first </body>, and where the first </html> starts and ends.
  bodyEnd: number | null
  htmlEnd: readonly [number, number] | null
}

/** How many open tags of this name html.parser's stack holds. */
export function guardHolds(tags: SourceTags, name: string): number {
  return tags.guardCounts.get(name) ?? 0
}

export function tagName(source: string, start: number): [string, number] {
  let index = start
  while (index < source.length && !HTML_SPACE.test(source[index]) && source[index] !== "/" && source[index] !== ">") index += 1
  return [source.slice(start, index).toLowerCase(), index]
}

// libxml2 refuses an html, head or body start tag where it cannot go, and
// supplies a head or body around an element that needs one.
function placeStartTag(name: string, tags: SourceTags, policy: ScanPolicy): void {
  if (tags.bodyEnd !== null && !tags.body && tags.htmlEnd === null) tags.htmlChild = true
  if (name === "html") {
    // After </html>, libxml2 starts a second root beside the first.
    if (tags.content && tags.htmlEnd === null) tags.parseFailure = true
  } else if (name === "head") {
    if (tags.headOpen || tags.body || tags.open.some((open) => open !== "html")) tags.parseFailure = true
    tags.head = true
    tags.headOpen = true
  } else if (name === "body") {
    if (tags.body) tags.parseFailure = true
    tags.body = true
    tags.headOpen = false
  } else if (HEAD_CONTENT.has(name)) {
    // Between </head> and <body>, libxml2 places head content under html.
    if (tags.head && !tags.headOpen && !tags.body) tags.htmlChild = true
    if (!tags.head && !tags.body) {
      tags.head = true
      tags.headOpen = true
    }
  } else if (!tags.body && tags.bodyEnd === null && (policy.impliesBody?.(name, tags) ?? true)) {
    tags.body = true
    tags.headOpen = false
  }
  tags.content = true
}

// Reads one start tag from the character after "<"; answers the index after
// it. Both parsers drop a tag that the end of the file cuts off, and read a
// raw-text element that is never closed to the end of the file.
function scanStartTag(source: string, start: number, tags: SourceTags, decode: (value: string) => string, policy: ScanPolicy): number {
  const [name, nameEnd] = tagName(source, start)
  let index = nameEnd
  const bare = new Set<string>()
  // Each attribute's last value, in the order of first appearance, as html.parser reads them.
  const values = new Map<string, string | null>()
  let attributeCount = 0
  let id: string | null = null
  // A slash directly before ">", outside a value, closes the tag as html.parser reads it.
  let selfClosing = false
  for (;;) {
    selfClosing = false
    while (index < source.length && (HTML_SPACE.test(source[index]) || source[index] === "/")) {
      selfClosing = source[index] === "/"
      index += 1
    }
    if (index >= source.length) return source.length
    if (source[index] === ">") break
    const nameStart = index
    index += 1
    while (index < source.length && !HTML_SPACE.test(source[index]) && !"/>=".includes(source[index])) index += 1
    const attribute = source.slice(nameStart, index).toLowerCase()
    attributeCount += 1
    while (index < source.length && HTML_SPACE.test(source[index])) index += 1
    if (source[index] !== "=") {
      // Both parsers keep the first of two same-named attributes.
      if (!values.has(attribute)) bare.add(attribute)
      values.set(attribute, null)
      continue
    }
    index += 1
    while (index < source.length && HTML_SPACE.test(source[index])) index += 1
    let value: string
    const quote = source[index]
    if (quote === '"' || quote === "'") {
      const end = source.indexOf(quote, index + 1)
      if (end < 0) return source.length
      value = source.slice(index + 1, end)
      index = end + 1
    } else {
      const valueStart = index
      while (index < source.length && !HTML_SPACE.test(source[index]) && source[index] !== ">") index += 1
      value = source.slice(valueStart, index)
    }
    if (attribute === "data-id" && !values.has(attribute)) id = decode(value)
    values.set(attribute, value)
  }
  index += 1
  // After a strict-parse failure, only the source guards still read the source.
  const modeled = !tags.parseFailure
  if (modeled) placeStartTag(name, tags, policy)
  const tag: ScannedTag = {
    name, names: [...values.keys()], value: (attribute) => decode(values.get(attribute) ?? ""), count: attributeCount, selfClosing,
  }
  const closesItself = selfClosing && !HTML_VOID_TAGS.has(name) && policy.selfCloses(name, tags)
  // A title counts as in head only directly inside a head start tag the source wrote.
  if ((selfClosing && !HTML_VOID_TAGS.has(name) && !closesItself) || (name === "title" && (tags.guardOpen.at(-1) !== "head" || tags.counts.has("title")))) {
    tags.early ??= "html_input"
  }
  if (!HTML_VOID_TAGS.has(name) && !closesItself) {
    tags.guardOpen.push(name)
    tags.guardCounts.set(name, guardHolds(tags, name) + 1)
  }
  tags.counts.set(name, (tags.counts.get(name) ?? 0) + 1)
  tags.starts.push({ name, start: start - 1, end: index, names: tag.names, bare })
  if (id !== null) tags.ids.push(id)
  if (tags.guard === null) tags.guard = policy.guard(tag, tags)
  if (modeled) readStartTag(tag, tags, policy)

  // html.parser reads everything after a plaintext start tag as its text.
  if (name === "plaintext") return source.length
  if (!RAW_TEXT_TAGS.has(name)) return index
  // html.parser's set_cdata_mode: the end tag's name, then a space, "/" or ">".
  // Without the u flag, the i flag matches only ASCII letters to the name, as re.ASCII does.
  const close = new RegExp(`</${name}(?=[\\t\\n\\r\\f />])`, "gi")
  close.lastIndex = index
  return close.exec(source)?.index ?? source.length
}

// libxml2's reading of a start tag the source guards have read.
function readStartTag(tag: ScannedTag, tags: SourceTags, policy: ScanPolicy): void {
  const { name } = tag
  // libxml2 closes a paragraph only when it is the current element, and a
  // list item before the next one; the browser closes a paragraph anywhere
  // in scope, so libxml2 keeps the block inside the paragraph.
  if (tags.open.at(-1) === "p" && LIBXML_CLOSES_PARAGRAPH.has(name)) tags.open.pop()
  if (name === "li" && tags.open.at(-1) === "li") tags.open.pop()
  // The policy reads every tag, also after the first moved element.
  const moved = policy.read(tag, tags)
  tags.moved ??= moved
  // html, then head or body, then the elements written inside them; a void element counts while libxml2 opens it.
  if (!IMPLIED_TAGS.has(name) && tags.open.filter((open) => !IMPLIED_TAGS.has(open)).length + 3 > LIBXML_MAX_DEPTH) {
    tags.parseFailure = true
    return
  }
  if (name === "table") tags.openTables += 1
  if (policy.opens(tag)) tags.open.push(name)
}

function scanEndTag(name: string, start: number, end: number, tags: SourceTags): void {
  // Each open tag is searched past and removed at most once, so deep nesting stays linear.
  if (guardHolds(tags, name) > 0) {
    const guardOpen = tags.guardOpen.lastIndexOf(name)
    for (const closed of tags.guardOpen.slice(guardOpen)) tags.guardCounts.set(closed, guardHolds(tags, closed) - 1)
    tags.guardOpen.length = guardOpen
  }
  if (tags.parseFailure) return
  // libxml2: an html, head or body end tag after </html> is unexpected.
  if (tags.htmlEnd !== null && IMPLIED_TAGS.has(name)) tags.parseFailure = true
  if (name === "table") tags.openTables = Math.max(0, tags.openTables - 1)
  const open = tags.open.lastIndexOf(name)
  if (name === "head") {
    if (!tags.headOpen) tags.parseFailure = true
    tags.headOpen = false
  } else if (name === "body") {
    if (!tags.body) tags.parseFailure = true
    tags.body = false
    tags.bodyEnd ??= end
  } else if (name === "html") {
    tags.htmlEnd ??= [start, end]
  } else if (open < 0) {
    // libxml2: "Unexpected end tag".
    tags.parseFailure = true
  }
  // libxml2: "Opening and ending tag mismatch", for an end tag that would close
  // an element whose end tag is required or that ranks above it.
  const priority = END_PRIORITY.get(name) ?? 100
  const above = tags.open.slice(open + 1)
  if (above.some((tag) => END_TAG_REQUIRED.has(tag) || (!IMPLIED_TAGS.has(name) && (END_PRIORITY.get(tag) ?? 100) > priority))) {
    tags.parseFailure = true
  }
  if (open >= 0) tags.open.length = open
}

function scanText(text: string, start: number, tags: SourceTags, policy: ScanPolicy): void {
  if (tags.parseFailure) return
  const blank = BLANKS.test(text)
  // libxml2 places text that is not blank after </html> beside the root.
  if (tags.htmlEnd !== null && !blank) tags.afterHtml = true
  if (blank) return
  const moved = policy.text?.(text, start, tags) ?? null
  tags.moved ??= moved
  tags.content = true
  // Text outside any element makes libxml2 supply a body.
  if (!tags.body && tags.bodyEnd === null && tags.open.every((open) => IMPLIED_TAGS.has(open))) {
    tags.body = true
    tags.headOpen = false
  }
}

export function scanSource(source: string, decode: (value: string) => string, policy: ScanPolicy): SourceTags {
  const tags: SourceTags = {
    counts: new Map(), ids: [], openTables: 0, starts: [], open: [], guard: null, early: null, guardOpen: [], guardCounts: new Map(), parseFailure: false, moved: null,
    content: false, head: false, headOpen: false, body: false, htmlChild: false, afterHtml: false, bodyEnd: null, htmlEnd: null,
  }
  let index = 0
  while (index < source.length) {
    const next = source.indexOf("<", index)
    if (next !== index) scanText(source.slice(index, next < 0 ? source.length : next), index, tags, policy)
    if (next < 0) break
    index = next
    const after = source[index + 1] ?? ""
    if (source.startsWith("<!--", index)) {
      // "<!-->" and "<!--->" are empty comments; "--!>" also ends one, and
      // the end of the file ends an open one.
      const empty = /^-?>/.exec(source.slice(index + 4, index + 6))
      COMMENT_END.lastIndex = index + 4
      const end = empty ? null : COMMENT_END.exec(source)
      index = empty ? index + 4 + empty[0].length : end ? end.index + end[0].length : source.length
    } else if (after === "!" || after === "?" || after === "/") {
      const found = source.indexOf(">", index)
      const end = found < 0 ? source.length : found + 1
      // html.parser reads a processing instruction, which the source guard refuses;
      // both tree parsers keep it as a comment.
      if (after === "?") tags.guard ??= "html_input"
      if (after === "!" && /^<!doctype/i.test(source.slice(index, index + 9))) tags.guard ??= policy.declaration?.(index, tags) ?? null
      if (found >= 0 && after === "/" && /[A-Za-z]/.test(source[index + 2] ?? "")) {
        const name = tagName(source, index + 2)[0]
        tags.guard ??= policy.end?.(name, index, tags) ?? null
        scanEndTag(name, index, end, tags)
        if (tags.htmlEnd !== null && tags.htmlEnd[1] !== end) tags.afterHtml = true
      }
      index = end
    } else if (/[A-Za-z]/.test(after)) {
      if (tags.htmlEnd !== null) tags.afterHtml = true
      index = scanStartTag(source, index + 1, tags, decode, policy)
    } else {
      scanText("<", index, tags, policy)
      index += 1
    }
  }
  // A document with no element and no text: libxml2's "Document is empty".
  if (!tags.content) tags.parseFailure = true
  return tags
}
