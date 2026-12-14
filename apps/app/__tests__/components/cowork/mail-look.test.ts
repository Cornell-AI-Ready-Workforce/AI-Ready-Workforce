/**
 * The mail look (L589): one decorator and one stylesheet for a source email in
 * its frame and an email output. The decorator draws the avatar, the recipient
 * labels, "to me" on a source sent to "[You]", "me" on an output sent from
 * "[You]" (L742), and an output's date as empty nodes whose words are CSS
 * generated content, and never changes a stored node. Every other stored field
 * shows as stored, the From value as the sender line; the only stored text off
 * screen is a source's To and an output's From named "[You]".
 */

import { afterEach, describe, expect, it } from "vitest"

import { decorateMail, MAIL_CSS, MAIL_FRAME_SCRIPT, PARTICIPANT_NAME } from "@/components/candidate/cowork/profiles/email"
import { SOURCE_FRAME_BRIDGE_SCRIPT } from "@/components/candidate/cowork/source-frame-bridge-script"
import { buildSourceSrcdoc } from "@/components/candidate/cowork/source-frame-document"

// The frozen source email form (acceptance-email-template.txt), placeholder values:
// from, to, cc, bcc, date, subject; cc, bcc and date are optional.
const FIELDS: [string, string][] = [
  ["from", "Alex Rivera &lt;alex.rivera@example.test&gt;"],
  ["to", "[You] &lt;you@example.test&gt;"],
  ["cc", "Sam Lee"],
  ["date", "Monday, March 1, 2027, 9:00 am"],
  ["subject", "Kickoff plan"],
]
const header = (fields = FIELDS) =>
  `<header data-email>${fields.map(([name, value]) => `<p data-field="${name}">${value}</p>`).join("")}</header>`
const SOURCE = (fields = FIELDS, profile = ' data-profile="email"', before = "", after = "", head = "") =>
  `<!DOCTYPE html>\n<html lang="en"${profile}>\n<head>\n<meta charset="utf-8">\n<title>Kickoff plan</title>${head}\n</head>\n<body>\n<main>\n${before}${header(fields)}<section data-body><p>Hi,</p><p>The plan is attached.</p></section>${after}\n</main>\n</body>\n</html>\n`
const withField = (name: string, value: string) => FIELDS.map(([field, old]): [string, string] => [field, field === name ? value : old])

const parse = (html: string) => new DOMParser().parseFromString(html, "text/html")
// Each drawn node: its role and its generated text from data-aiw-text, if any.
const drawnOf = (root: ParentNode) =>
  Array.from(root.querySelectorAll("header[data-email] > [data-aiw-render]"), (node) => [node.getAttribute("data-aiw-render"), node.getAttribute("data-aiw-text")])
const storedOf = (root: ParentNode) => Array.from(root.querySelectorAll("header[data-email] > p[data-field]"), (node) => node.outerHTML)
// The header's DOM text is the stored fields' text only: no drawn word is DOM text.
const expectNoDrawnText = (root: ParentNode) => {
  const head = root.querySelector("header[data-email]")!
  expect(Array.from(head.querySelectorAll("[data-aiw-render]"), (node) => node.textContent)).toEqual(Array(head.querySelectorAll("[data-aiw-render]").length).fill(""))
  expect(head.textContent).toBe(Array.from(head.querySelectorAll("p[data-field]"), (node) => node.textContent).join(""))
}

describe("decorateMail", () => {
  it("draws a source email's look around its stored fields and changes none of them", () => {
    const doc = parse(SOURCE())
    const before = storedOf(doc)
    decorateMail(doc.querySelector("header[data-email]")!, null, PARTICIPANT_NAME, null)

    expect(drawnOf(doc)).toEqual([
      ["avatar", "AR"],
      ["label-to", null],
      ["me", null],
      ["label-cc", null],
    ])
    expect(storedOf(doc)).toEqual(before)
    expectNoDrawnText(doc)
    // Each label sits directly before its field; "me" before the To value it shows for.
    expect(Array.from(doc.querySelector("header[data-email]")!.children, (node) => node.getAttribute("data-field") ?? node.getAttribute("data-aiw-render")))
      .toEqual(["avatar", "from", "label-to", "me", "to", "label-cc", "cc", "date", "subject"])
    // Drawn nodes carry no attribute but the marker, the generated text and the avatar's aria-hidden.
    const attributes = new Set(Array.from(doc.querySelectorAll("[data-aiw-render], [data-aiw-render] *")).flatMap((node) => node.getAttributeNames()))
    expect([...attributes].sort()).toEqual(["aria-hidden", "data-aiw-render", "data-aiw-text"])
    expect(doc.querySelector('[data-aiw-render="avatar"]')!.getAttribute("aria-hidden")).toBe("true")
  })

  it.each(["[You] &lt;you@acme-example.com&gt;", "[You]", " [You]  &lt;other@example.test&gt; "])("draws \"to me\" before a stored To named exactly \"[You]\" (%j)", (to) => {
    const doc = parse(SOURCE(withField("to", to)))
    decorateMail(doc.querySelector("header[data-email]")!, null, PARTICIPANT_NAME, null)
    expect(drawnOf(doc).slice(1, 3)).toEqual([["label-to", null], ["me", null]])
    expect(doc.querySelector('[data-aiw-render="me"]')!.nextElementSibling!.getAttribute("data-field")).toBe("to")
  })

  it.each(["You", "[you] &lt;you@example.test&gt;", "[You] &lt;you@example.test&gt;, Sam Lee &lt;sam@example.test&gt;", "&lt;you@example.test&gt;", "Sam Lee"])("draws \"to\" and leaves any other stored To on screen (%j)", (to) => {
    const doc = parse(SOURCE(withField("to", to)))
    decorateMail(doc.querySelector("header[data-email]")!, null, PARTICIPANT_NAME, null)
    expect(doc.querySelector('[data-aiw-render="me"]')).toBeNull()
    expect(doc.querySelector('[data-aiw-render="label-to"]')!.nextElementSibling!.getAttribute("data-field")).toBe("to")
  })

  it("draws a source's Bcc as a deliverable's, and no date when the source has none", () => {
    const fields: [string, string][] = [FIELDS[0], ["to", "Sam Lee"], FIELDS[2], ["bcc", "Pat Kim"], FIELDS[4]]
    const doc = parse(SOURCE(fields))
    decorateMail(doc.querySelector("header[data-email]")!, null, PARTICIPANT_NAME, null)
    expect(drawnOf(doc).map(([role]) => role)).toEqual(["avatar", "label-to", "label-cc", "label-bcc"])
    expect(Array.from(doc.querySelector("header[data-email]")!.children, (node) => node.getAttribute("data-field") ?? node.getAttribute("data-aiw-render")))
      .toEqual(["avatar", "from", "label-to", "to", "label-cc", "cc", "label-bcc", "bcc", "subject"])
  })

  it("draws an output's date before the subject, shows its To value, and updates in place on a later call", () => {
    const doc = parse(SOURCE([["from", "[You]"], ["to", "Dana"], ["cc", ""], ["bcc", ""], ["subject", ""]]))
    const head = doc.querySelector("header[data-email]")!
    const before = storedOf(doc)
    decorateMail(head, "Tue, 10 Nov 2026, 02:34 pm", null, PARTICIPANT_NAME)
    // L742: a From named "[You]" shows as "me"; the CSS shows a person icon in place of the initials.
    expect(drawnOf(doc)).toEqual([
      ["avatar", "Y"],
      ["me-from", null],
      ["label-to", null],
      ["label-cc", null],
      ["label-bcc", null],
      ["date", "Tue, 10 Nov 2026, 02:34 pm"],
    ])
    expectNoDrawnText(doc)
    expect(storedOf(doc)).toEqual(before)
    expect(head.querySelector('[data-aiw-render="me-from"]')!.nextElementSibling!.getAttribute("data-field")).toBe("from")
    expect(head.lastElementChild!.getAttribute("data-field")).toBe("subject")

    head.querySelector('[data-field="from"]')!.textContent = "Jordan Ellis <jordan@example.test>"
    decorateMail(head, null, null, PARTICIPANT_NAME)
    expect(drawnOf(doc)).toEqual([
      ["avatar", "JE"],
      ["label-to", null],
      ["label-cc", null],
      ["label-bcc", null],
    ])
  })
})

describe("the source frame's mail look", () => {
  let iframe: HTMLIFrameElement | null = null
  afterEach(() => iframe?.remove())

  it("adds the stylesheet and the decorator to a source email's srcdoc, in the bridge's one script element", () => {
    const parsed = parse(buildSourceSrcdoc(SOURCE(), "email", "light")!)
    const styles = Array.from(parsed.head.querySelectorAll("style"), (style) => style.textContent)
    expect(styles[1]).toBe(MAIL_CSS)
    const scripts = parsed.head.querySelectorAll("script")
    expect(scripts).toHaveLength(1)
    expect(scripts[0].textContent).toBe(`${SOURCE_FRAME_BRIDGE_SCRIPT}\n${MAIL_FRAME_SCRIPT}`)
    expect(MAIL_FRAME_SCRIPT).not.toMatch(/<\/script/i)
  })

  it("leaves a source without the email profile exactly as before", () => {
    const srcdoc = buildSourceSrcdoc(SOURCE(FIELDS, ""), null, "light")!
    const parsed = parse(srcdoc)
    expect(parsed.head.querySelectorAll("style")).toHaveLength(1)
    expect(parsed.head.querySelector("script")!.textContent).toBe(SOURCE_FRAME_BRIDGE_SCRIPT)
    expect(srcdoc).not.toContain("data-aiw-render")
  })

  function framed(html: string) {
    iframe = document.createElement("iframe")
    document.body.append(iframe)
    const frame = iframe.contentWindow as Window & { eval: (code: string) => unknown }
    frame.document.open()
    frame.document.write(html)
    frame.document.close()
    frame.eval(MAIL_FRAME_SCRIPT)
    return frame
  }

  it("draws in the frame what the decorator draws in the app", () => {
    const frame = framed(SOURCE())

    const expected = parse(SOURCE())
    decorateMail(expected.querySelector("header[data-email]")!, null, PARTICIPANT_NAME, null)
    expect(frame.document.querySelector("header[data-email]")!.outerHTML).toBe(expected.querySelector("header[data-email]")!.outerHTML)
  })

  // The stored text that is off screen: every element with its own text, as the AI
  // Assistant reads it, whose display or an ancestor's is none.
  function hiddenText(frame: Window) {
    const hidden = (node: Element | null): boolean =>
      node !== null && (frame.getComputedStyle(node).display === "none" || hidden(node.parentElement))
    return Array.from(frame.document.body.querySelectorAll("*"))
      .filter((node) => !node.hasAttribute("data-aiw-render") && Array.from(node.childNodes).some((child) => child.nodeType === 3 && child.textContent!.trim()))
      .filter((node) => hidden(node))
      .map((node) => node.textContent)
  }

  it("keeps a paragraph before the header, one after the body, and a stored To on screen", () => {
    const frame = framed(SOURCE(withField("to", "Sam Lee &lt;sam@example.test&gt;"), ' data-profile="email"', "<p>Forwarded by Dana.</p>", "<p>Sent from the shared inbox.</p>", `<style>${MAIL_CSS}</style>`))
    expect(hiddenText(frame)).toEqual([])
  })

  it("puts \"me\" on screen in place of a stored To named \"[You]\"", () => {
    const frame = framed(SOURCE(FIELDS, ' data-profile="email"', "", "", `<style>${MAIL_CSS}</style>`))
    expect(hiddenText(frame)).toEqual(["[You] <you@example.test>"])
  })

  // An output's header in the same stylesheet: the sender line reads "me" (L742).
  it.each([
    ["[You] &lt;you@example.test&gt;", ["[You] <you@example.test>"], "Y"],
    ["[You]", ["[You]"], "Y"],
    ["Alex Rivera &lt;alex.rivera@example.test&gt;", [], "AR"],
  ])("puts \"me\" on screen in place of an output's stored From %j only when it is named \"[You]\"", (stored, hidden, initials) => {
    const fields = withField("to", "Sam Lee").map(([name, value]): [string, string] => [name, name === "from" ? stored : value])
    const frame = framed(SOURCE(fields, ' data-profile="email"', "", "", `<style>${MAIL_CSS}</style>`))
    decorateMail(frame.document.querySelector("header[data-email]")!, null, null, PARTICIPANT_NAME)
    expect(hiddenText(frame)).toEqual(hidden)
    expect(frame.document.querySelector('[data-aiw-render="avatar"]')!.getAttribute("data-aiw-text")).toBe(initials)
    expectNoDrawnText(frame.document)
  })

  // The From line on screen is the stored From value itself, for every form.
  it.each([
    ["Alex Rivera &lt;alex.rivera@example.test&gt;", "Alex Rivera <alex.rivera@example.test>", "AR"],
    ["Dana&lt;dana@example.test&gt;", "Dana<dana@example.test>", "D"],
    ["&lt;dana@example.test&gt;", "<dana@example.test>", "D"],
    ["dana.lee@example.test", "dana.lee@example.test", "D"],
    ["Facilities Team", "Facilities Team", "FT"],
    ["Dr. Ana María López &lt;ana@example.test&gt;", "Dr. Ana María López <ana@example.test>", "DL"],
    ["Dana &amp; Co &lt;d@example.test&gt;", "Dana & Co <d@example.test>", "DC"],
    ["<b>Dana</b> <i>Lee</i> &lt;d@example.test&gt;", "Dana Lee <d@example.test>", "DL"],
    ["[You] &lt;you@example.test&gt;", "[You] <you@example.test>", "Y"],
  ])("shows the stored From %j as %j, with initials %j", (stored, shown, initials) => {
    const fields = withField("to", "Sam Lee").map(([name, value]): [string, string] => [name, name === "from" ? stored : value])
    const frame = framed(SOURCE(fields, ' data-profile="email"', "", "", `<style>${MAIL_CSS}</style>`))
    const from = frame.document.querySelector('p[data-field="from"]')!
    expect(from.textContent).toBe(shown)
    expect(from.innerHTML).toBe(stored)
    expect(hiddenText(frame)).toEqual([])
    expect(frame.document.querySelector('[data-aiw-render="avatar"]')!.getAttribute("data-aiw-text")).toBe(initials)
    expectNoDrawnText(frame.document)
  })
})
