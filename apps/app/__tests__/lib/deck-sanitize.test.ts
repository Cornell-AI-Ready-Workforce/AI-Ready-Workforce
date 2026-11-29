// @vitest-environment jsdom
// The sanitizer parses with DOMParser, so this lib test runs in jsdom.
import { readFileSync } from "node:fs"

import { describe, expect, it, vi } from "vitest"

import { DECK_TEMPLATE_CSS, readDeck } from "@/components/candidate/cowork/deck-sanitize"
import { appPath } from "@/__tests__/test-paths"

const SAMPLE = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")
const TEMPLATE = readFileSync(appPath("__tests__/fixtures/deck_v1/template.html"), "utf8")

// deck_html.py freezes the stylesheet to the template's (L197).
const CSS = DECK_TEMPLATE_CSS
const SLIDE = '<section data-slide="1" data-id="s1"><h2 data-id="s1-t">Title</h2><ul><li data-id="s1-b1">One <strong>two</strong></li></ul><aside data-notes data-id="s1-n">Notes</aside></section>'

// A minimal valid deck; each case changes one part of it.
function deck({
  css = CSS,
  slides = SLIDE,
  beforeHtml = "",
  body = "",
  afterHtml = "",
}: Partial<Record<"css" | "slides" | "beforeHtml" | "body" | "afterHtml", string>> = {}): string {
  return `<!DOCTYPE html>\n${beforeHtml}<html lang="en" data-deck-version="1"><head><meta charset="utf-8"><title>T</title><style>${css}</style></head><body><main data-deck>${slides}</main>${body}</body></html>${afterHtml}`
}

function slide(content: string): string {
  return `<section data-slide="1" data-id="s1">${content}</section>`
}

describe("readDeck", () => {
  it("accepts the sample deck: slides, notes, tokens, inline fonts and links", () => {
    const { deck: sample, rule } = readDeck(SAMPLE)

    expect(rule).toBeNull()
    expect(sample!.slides.map((entry) => [entry.number, entry.notes?.slice(0, 20) ?? null])).toEqual([
      [1, null], [2, null], [3, "Operations hiring ra"], [4, null], [5, "Agency rates are fix"], [6, null],
    ])
    expect(sample!.css).toContain(":host{--deck-accent:#0b3d91;")
    expect(sample!.css).not.toContain(":root")
    expect(sample!.body.querySelector('[data-id="s6-b2"]')!.getAttribute("style")).toBe("font-weight:var(--deck-weight-bold)")
    expect(sample!.body.querySelector('[data-id="s4-note"] a')!.getAttribute("href")).toBe("https://intranet.northwind.example/q3-cost-model")
  })

  it("accepts the blank template", () => {
    expect(readDeck(TEMPLATE).rule).toBeNull()
    expect(readDeck(TEMPLATE).deck!.slides).toHaveLength(4)
  })

  it("accepts the minimal deck the refusal cases start from with LF line endings, and refuses CR as a control character", () => {
    expect(readDeck(deck()).rule).toBeNull()
    expect(readDeck(deck().replaceAll("><", ">\n<")).rule).toBeNull()
    expect(readDeck(deck().replaceAll("><", ">\r\n<")).rule).toBe("control_character")
  })

  it.each([
    ["a comment opener and closer inside strings around an escaped url(",
      'section[data-slide]{--before:"/*";background:\\75 rl("https://example.invalid/probe");--after:"*/"}', "unsafe_css"],
    ["url( between two strings that look like a comment",
      'p::before{content:"/*"}p{background:url(https://evil.example/a.png)}p::after{content:"*/"}', "unsafe_css"],
    ["@import after a charset string that looks like a comment",
      '@charset "/*";@import "https://evil.example/x.css";p::after{content:"*/"}', "unsafe_css"],
    ["\\75 rl(", "p{background:\\75 rl(https://evil.example/a.png)}", "unsafe_css"],
    ["\\55 RL(", "p{background:\\55 RL(https://evil.example/a.png)}", "unsafe_css"],
    ["url\\(", "p{background:url\\(https://evil.example/a.png)}", "unsafe_css"],
    ["CRLF after a hex escape", "p{background:\\75\r\nrl(https://evil.example/a.png)}", "control_character"],
    ["@\\69mport", '@\\69mport "https://evil.example/x.css";', "unsafe_css"],
    ["\\3c", "p{color:\\3c}", "unsafe_css"],
    ["image-set(", 'p{background:image-set("https://evil.example/a.png" 1x)}', "unsafe_css"],
    ["-webkit-image-set(", 'p{background:-webkit-image-set("https://evil.example/a.png" 1x)}', "unsafe_css"],
    ["expression(", "p{width:expression(alert(1))}", "unsafe_css"],
    ["src(", '@font-face{font-family:x;src:src("https://evil.example/font.woff2")}', "unsafe_css"],
    ["a mixed-case src(", '@font-face{font-family:x;src:SrC("https://evil.example/font.woff2")}', "unsafe_css"],
    ["a comment inside src(", '@font-face{font-family:x;src:s/**/rc("https://evil.example/font.woff2")}', "unsafe_css"],
    ["image(", 'p{background-image:image("https://evil.example/pixel.png")}', "unsafe_css"],
    ["an identifier ending in url(", "p{background:prefixurl(https://evil.example/a.png)}", "unsafe_css"],
    ["a no-break space before url(", "p{background: url(https://evil.example/a.png)}", "unsafe_css"],
    ["an escaped no-break space before url(", "p{background:\\a0 url(https://evil.example/a.png)}", "unsafe_css"],
    ["a zero-width space before url(", "p{background:​url(https://evil.example/a.png)}", "control_character"],
    ["!important", "p{color:red ! important}", "unsafe_css"],
    ["a host that paints over the viewport",
      ":host{position:fixed!important;inset:0!important;transform:none!important;width:100vw!important;height:100vh!important;z-index:2147483647!important;background:red!important}",
      "unsafe_css"],
    ["an unterminated comment", "p{color:red}/* open", "unsafe_css"],
    ["an unterminated string", 'p::before{content:"open}', "unsafe_css"],
    ["a string broken by a raw newline", 'p::before{content:"a\nb"}', "unsafe_css"],
    ["an unterminated block", "p{color:red", "css_declaration"],
  ])("refuses a style element with %s", (_label, extra, rule) => {
    expect(readDeck(deck({ css: `${CSS}${extra}` })).rule).toBe(rule)
  })

  it("reads strings as strings: comment, url( and important text inside them meets only the template check", () => {
    const { rule } = readDeck(deck({ css: `${CSS}p{font-family:"/* url( @import !important"}` }))

    expect(rule).toBe("stylesheet_template")
  })

  it.each([
    ["a :root selector list", ":root, body{--deck-weight-bold:700}"],
    ["a comment after :root", ":root/**/{--deck-weight-bold:700}"],
    ["an underscore in the token name", ":root{--deck-weight_bold:700}"],
  ])("refuses a stylesheet that declares a token through %s", (_label, root) => {
    expect(readDeck(deck({ css: `${CSS}${root}` })).rule).toBe("stylesheet_template")
  })

  it.each([
    ["an image", slide('<p data-id="s1-p">T</p><img src="https://evil.example/a.png">'), "forbidden_element"],
    ["an inline mark outside a text element", slide("<strong>loose</strong>"), "element_placement"],
    ["a wrapper inside a text element", slide('<ul><li data-id="s1-b1"><div>block</div></li></ul>'), "content_model"],
    ["a paragraph inside a list", slide('<ul><p data-id="s1-p">T</p></ul>'), "content_model"],
    ["a list item directly under the slide", slide('<li data-id="s1-b1">T</li>'), "content_model"],
    ["a figcaption directly under a div", slide('<div><figcaption data-id="s1-c">T</figcaption></div>'), "content_model"],
    ["notes inside a div", slide('<div><aside data-notes data-id="s1-n">T</aside></div>'), "content_model"],
    ["an svg", slide('<p data-id="s1-p">T</p><svg><text>x</text></svg>'), "forbidden_element"],
    ["an id attribute", slide('<p data-id="s1-p" id="clobber">T</p>'), "forbidden_attribute"],
    ["a C0 control character", slide('<p data-id="s1-p">a\u0001b</p>'), "control_character"],
    ["a misplaced cell the parser drops around a kept paragraph", slide('<td data-id="x"><p data-id="y">Kept text</p></td>'), "content_model"],
    ["an empty misplaced cell without a data-id", slide('<h2 data-id="s1-t">T</h2><td></td>'), "content_model"],
    ["a tbody with onclick outside a table, which the browser parser discards",
      slide('<tbody onclick="evil()"></tbody><table><tr><td data-id="p">Cell</td></tr></table>'), "event_attribute"],
    ["a forbidden attribute on a second head tag, which the browser parser ignores",
      slide('<p data-id="s1-p">T</p><head onclick="evil()"></head>'), "event_attribute"],
    ["an empty tbody outside a table", slide('<tbody></tbody><table><tr><td data-id="p">Cell</td></tr></table>'), "content_model"],
    ["a stray end tag, which fails libxml2's strict parse", slide('<p data-id="s1-p">T</p></p>'), "html_input"],
    ["a duplicate class attribute", slide('<p data-id="s1-p" class="a" class="b">T</p>'), "duplicate_attribute"],
    ["a processing instruction", slide('<?xml-stylesheet href="https://evil.example/x.css"?><p data-id="s1-p">T</p>'), "html_input"],
  ])("refuses a deck with %s", (_label, slides, rule) => {
    expect(readDeck(deck({ slides })).rule).toBe(rule)
  })

  it.each([
    ["text outside main", deck({ body: "stray text" }), "element_placement"],
    ["an element outside main", deck({ body: '<p data-id="x">late</p>' }), "element_placement"],
    ["text after </html>", deck({ afterHtml: "after" }), "document_siblings"],
    ["an element before <html>", deck({ beforeHtml: "<p>before</p>" }), "html_input"],
    ["more than 32768 UTF-8 bytes", deck({ slides: slide(`<p data-id="s1-p">${"·".repeat(16400)}</p>`) }), "file_size"],
    ["a title under a head the source never wrote", deck().replace("<head>", "").replace("</head>", ""), "html_input"],
  ])("refuses a document with %s", (_label, html, rule) => {
    expect(readDeck(html).rule).toBe(rule)
  })

  it("accepts a title written after the style element, once </style> closes it", () => {
    expect(readDeck(deck().replace("<title>T</title>", "").replace("</style>", "</style><title>T</title>")).rule).toBeNull()
  })

  it("accepts comments beside the root and inside the deck", () => {
    expect(readDeck(`<!-- before -->${deck({ afterHtml: "<!-- after -->", slides: slide('<!-- note --><p data-id="s1-p">T</p>') })}`).rule).toBeNull()
  })

  // Server rules from the PR 328 gate rounds, each answer checked against parse_deck:
  // invisible characters, emoji selectors, named references, hex accents, table
  // order, self-closing tags and ASCII link schemes.
  it.each([
    ["a selector after a named reference", { slides: slide('<p data-id="s1-p">&hearts;\uFE0F</p>') }, null],
    ["a ZWNJ written by name", { slides: slide('<p data-id="s1-p">a&zwnj;b</p>') }, null],
    ["a selector-led comment before <html>", { beforeHtml: '<!--\uFE0F-->' }, null],
    ["a selector at the start of a text node", { slides: slide('<p data-id="s1-p"><strong>Go</strong>\uFE0F</p>') }, "control_character"],
    ["an unassigned code point", { slides: slide('<p data-id="s1-p">a\u0378b</p>') }, null],
    ["a code point Unicode 17.0 assigns", { slides: slide('<p data-id="s1-p">100\u20C1</p>') }, null],
    ["the noncharacter U+1FFFF as a reference", { slides: slide('<p data-id="s1-p">a&#x1FFFF;b</p>') }, "control_character"],
    ["a tag character as a reference", { slides: slide('<p data-id="s1-p">a&#xE0041;b</p>') }, "control_character"],
    ["a zero-width space written by name", { slides: slide('<p data-id="s1-p">a&ZeroWidthSpace;b</p>') }, "control_character"],
    ["a legacy named reference in a link, which html.unescape decodes", { slides: slide('<p data-id="s1-p"><a href="https://example.test/?q=1&shyb=2">x</a></p>') }, "control_character"],
    ["a selector-led comment inside a slide", { slides: slide('<!--\uFE0F note--><p data-id="s1-p">T</p>') }, "control_character"],
    ["a three-digit hex accent", { css: CSS.replace("--deck-accent:#0b3d91", "--deck-accent:#03f") }, null],
    ["an eight-digit hex accent", { css: CSS.replace("--deck-accent:#0b3d91", "--deck-accent:#0b3d9180") }, "color_token"],
    ["a thead before the tbody", { slides: slide('<table><thead><tr><th data-id="s1-h">H</th></tr></thead><tbody><tr><td data-id="s1-c">A</td></tr></tbody></table>') }, null],
    ["a self-closing line break", { slides: slide('<p data-id="s1-p">A<br/>B</p>') }, null],
    ["a slash and a space before the tag ends", { slides: slide('<p data-id="s1-p" / >Text</p>') }, null],
    ["a link whose unquoted value ends in a slash", { slides: slide('<p data-id="s1-p"><a href=https://example.test/>Text</a></p>') }, null],
    ["an https scheme with a long s", { slides: slide('<p data-id="s1-p"><a href="http\u017f://example.test">Text</a></p>') }, "link_href"],
    ["an uppercase HTTPS scheme", { slides: slide('<p data-id="s1-p"><a href="HTTPS://example.test">Text</a></p>') }, null],
    ["a second style whose text holds a self-closing tag", { slides: slide('<style>"<p/>"</style><p data-id="s1-p">Text</p>') }, "style_count"],
    ["a plaintext, which holds the rest of the file", { slides: slide('<plaintext>"<p/>"</plaintext><p data-id="s1-p">Text</p>') }, "forbidden_element"],
    ["an h4 after a paragraph's text", { slides: slide('<p data-id="s1-p">Text<h4>X</h4></p>') }, "forbidden_element"],
  ] as const)("gives the server's answer for %s", (_label, parts, rule) => {
    expect(readDeck(deck(parts)).rule).toBe(rule)
  })

  it.each([
    ["an end tag with a space", "<title>T</title >", "<title>T</title>"],
  ])("accepts a title with %s and stores what the server stores", (_label, title, stored) => {
    const { deck: read, rule } = readDeck(deck().replace("<title>T</title>", title))

    expect(rule).toBeNull()
    expect(read!.canonical).toContain(stored)
  })

  it("throws without a browser DOMParser instead of answering a refusal", () => {
    vi.stubGlobal("DOMParser", undefined)
    try {
      expect(() => readDeck(SAMPLE)).toThrow("readDeck needs the browser DOMParser: render a deck on the client only")
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
