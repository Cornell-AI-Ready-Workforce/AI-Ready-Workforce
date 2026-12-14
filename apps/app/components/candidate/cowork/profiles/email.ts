// The email profile (L589, L601): one stylesheet and one decorator for a source
// email in its frame, an email output in its shadow root and a document_v1 email
// (L594) under its profile root. The stored header[data-email] holds the field
// values only, and each stored field shows as stored: the From value is the
// sender line. The app draws the initials avatar, the recipient
// labels, "me" on a source email sent to "[You]", "me" and a person icon on an
// output sent from "[You]" (L742), and the save-time date on an
// output. Drawn nodes are empty spans whose words are CSS generated content, so
// no drawn word is DOM text: it cannot enter a selection, a quote or the text the
// AI Assistant reads. Drawn nodes carry only data-aiw-render, data-aiw-text (the
// initials or the date) and aria-hidden on the avatar, and are never saved. The
// only stored text off screen is a source's To named "[You]" and an output's
// From named "[You]", each of which shows as "me".

// The scenario convention for the participant: a source email's To names
// "[You]" when it was sent to the candidate, and a draft output's From names
// "[You]" as its sender.
export const PARTICIPANT_NAME = "[You]"

const MARK = "header[data-email] > [data-aiw-render"
const FIELD = 'header[data-email] > p[data-field="'

// mount.ts's OUTPUT_ROOT_ATTRIBUTE, written out as in document.ts: plain Node
// loads this module for the source check (scripts/source-check-modules.mjs).
const OUTPUT_ROOT = "[data-output-root]"
const SOURCE = `html[data-profile="email"]:not(${OUTPUT_ROOT}) > body`
// A source's page: its main, or its body when it has none.
const SOURCE_PAGE = `:where(${SOURCE} > main,${SOURCE}:not(:has(> main)))`
const OUTPUT_PAGE = `:where(${OUTPUT_ROOT}[data-profile="email"] main[data-doc])`
const BODY = `:where(${SOURCE} section[data-body],${OUTPUT_ROOT}[data-profile="email"] section[data-body])`
const TYPE = "color:var(--doc-fg);font-family:var(--font-sans,system-ui,sans-serif);font-size:15px;line-height:1.6"

// The page and body type (owner pick: mock-up variant A, L603). They sit in the
// profile cascade layer at zero specificity, so a stored email's own rules win.
// A source's type is on its body, so a stored source keeps its type (a stored
// body or main rule). An output's type is on its main, so its body type gives
// way, as an output document's does (L605). The platform font, never the
// look's (DESIGN.md). The column is the document profile's 40rem, on the body
// section only, so the header keeps the page width (variant A).
const PAGE_CSS = [
  `:where(${SOURCE}){margin:0;background:var(--doc-bg);${TYPE}}`,
  `${SOURCE_PAGE}{padding:28px 40px 40px}`,
  `${OUTPUT_PAGE}{padding:28px 40px 40px;${TYPE}}`,
  `${BODY}{max-width:40rem}`,
  `${BODY} > *{margin:0}`,
  `${BODY} > * + *{margin-top:14px}`,
  `${BODY} > * + :where(h2,h3,h4){margin-top:20px}`,
  `${BODY} :where(h2,h3,h4){font-size:18px;font-weight:600;line-height:1.35}`,
  `${BODY} :where(ul,ol){padding-left:22px}`,
  `${BODY} :where(li + li){margin-top:6px}`,
  `${BODY} :where(a){color:var(--doc-accent)}`,
].join("\n")

// The read-only look, which profileStylesheet("email") returns: the page layer,
// then the header. The output's Work view adds its editing rules on top
// (output-document.ts). !important: a stored output cannot use it, and a source
// header still carries the converter's generic header rules. The date is a line
// under the last recipient in every pane width (L595). A value breaks between
// words; a word breaks inside only when it alone is wider than the line.
export const MAIL_CSS = [
  `@layer profile{\n${PAGE_CSS}\n}`,
  'header[data-email]{display:grid!important;grid-template-columns:52px auto minmax(0,1fr)!important;grid-template-areas:"subject subject subject" "avatar from from" "avatar label-to to" "avatar label-cc cc" "avatar label-bcc bcc" "avatar date date"!important;align-items:start!important;margin:0 0 18px!important;padding-top:12px!important;padding-bottom:0!important;border:0!important}',
  "header[data-email] + section[data-body]{padding-top:0!important}",
  "header[data-email] > p[data-field]{min-width:0;margin:0!important;padding:0!important;border:0!important;overflow-wrap:break-word!important;word-break:normal!important;font-size:13px!important;font-weight:400!important;line-height:1.5!important;color:var(--doc-muted)!important}",
  `${FIELD}subject"]{grid-area:subject;margin:0 0 14px!important;font-size:22px!important;font-weight:600!important;line-height:1.3!important;color:var(--doc-fg)!important}`,
  `${FIELD}from"]{grid-area:from;font-size:15px!important;font-weight:600!important;color:var(--doc-fg)!important}`,
  `${FIELD}to"],${MARK}="me"]{grid-area:to}`,
  `${FIELD}cc"]{grid-area:cc}`,
  `${FIELD}bcc"]{grid-area:bcc}`,
  `${FIELD}date"],${MARK}="date"]{grid-area:date}`,
  `${MARK}]{user-select:none;font-size:13px;line-height:1.5;color:var(--doc-muted)}`,
  `${MARK}="avatar"]::before,${MARK}="date"]::before{content:attr(data-aiw-text)}`,
  `${MARK}="label-to"]::before{content:"to"}`,
  `${MARK}="label-cc"]::before{content:"Cc"}`,
  `${MARK}="label-bcc"]::before{content:"Bcc"}`,
  `${MARK}="me"]::before,${MARK}="me-from"]::before{content:"me"}`,
  `${MARK}="avatar"]{grid-area:avatar;display:grid;place-items:center;width:40px;height:40px;border:1px solid var(--doc-rule);border-radius:50%;background:var(--doc-surface);color:var(--doc-fg);font-size:14px;font-weight:600;line-height:1}`,
  // The sender line "me" in the stored From's place, and a person icon in the
  // avatar (L742). While that From is in edit, it shows as typed, with its
  // initials: an edit that types "[You]" keeps its text on screen (L742).
  `${MARK}="me-from"]{grid-area:from;font-size:15px;font-weight:600;color:var(--doc-fg)}`,
  `${MARK}="me-from"]:has(+ p[data-field="from"][contenteditable]){display:none!important}`,
  `${MARK}="avatar"]:has(~ [data-aiw-render="me-from"] + p[data-field="from"]:not([contenteditable]))::before{content:"";width:18px;height:18px;background:currentColor;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2'/%3E%3Ccircle cx='12' cy='7' r='4'/%3E%3C/svg%3E") center/contain no-repeat}`,
  `${MARK}="label-to"]{grid-area:label-to;padding-right:4px}`,
  `${MARK}="label-cc"]{grid-area:label-cc;padding-right:4px}`,
  `${MARK}="label-bcc"]{grid-area:label-bcc;padding-right:4px}`,
  // "to me" replaces a stored To named "[You]" on screen; the value stays in the DOM.
  `${MARK}="me"] + p[data-field="to"]{display:none!important}`,
  // "me" replaces a stored From named "[You]" on an output's screen; the value stays in the DOM.
  `${MARK}="me-from"] + p[data-field="from"]:not([contenteditable]){display:none!important}`,
].join("\n")

/**
 * Draws the mail look's empty nodes in a header[data-email], or updates them when a
 * call finds them (an output draws again after each edit). date is the output's
 * save time; a source shows its stored date field, if any. participant is
 * PARTICIPANT_NAME on a source and null on an output: a To whose name part is
 * exactly that draws "to me"; any other To stays on screen after "to". sender
 * is PARTICIPANT_NAME on an output and null on a source: a From whose name part
 * is exactly that draws "me" with a person icon in the avatar (L742), and the
 * avatar keeps the initials, shown while that From is in edit (MAIL_CSS); any
 * other From stays on screen with its initials.
 *
 * Self-contained, with no outside names (so the name comes in as an argument):
 * the source frame runs its source text (MAIL_FRAME_SCRIPT).
 */
export function decorateMail(header: Element, date: string | null, participant: string | null, sender: string | null): void {
  const marker = "data-aiw-render"
  const doc = header.ownerDocument
  const children = () => Array.from(header.children)
  const field = (name: string) => children().find((child) => child.getAttribute("data-field") === name) ?? null
  const remove = (role: string) => children().find((child) => child.getAttribute(marker) === role)?.remove()
  // text, when given, is the node's generated content (data-aiw-text).
  const draw = (role: string, before: Element | null, text?: string) => {
    let node = children().find((child) => child.getAttribute(marker) === role)
    if (!node) {
      node = doc.createElement("span")
      node.setAttribute(marker, role)
      header.insertBefore(node, before)
    }
    if (text !== undefined) node.setAttribute("data-aiw-text", text)
    return node
  }
  // The name part of "Name <address>". A value with no <address> is all name;
  // "<address>" alone is the name.
  const nameOf = (node: Element | null) => {
    const value = (node?.textContent ?? "").replace(/\s+/g, " ").trim()
    const parts = /^(.*?) ?<([^<>]*)>$/.exec(value)
    return parts ? parts[1] || parts[2] : value
  }
  const from = field("from")
  const name = nameOf(from)
  const fromMe = Boolean(sender && from && name === sender)
  // Initials: the first letters of the name's first and last words, or the
  // first letter of an address.
  const isAddress = name.includes("@") && !name.includes(" ")
  const words = name.replace(/[^\p{L}\p{N}]+/gu, " ").trim().split(" ").filter(Boolean)
  const initial = (word: string | undefined) => (word ? Array.from(word)[0] : "")
  const initials = (initial(words[0]) + (words.length > 1 && !isAddress ? initial(words[words.length - 1]) : "")).toUpperCase()
  draw("avatar", header.firstElementChild, initials).setAttribute("aria-hidden", "true")
  if (fromMe) draw("me-from", from)
  else remove("me-from")
  for (const fieldName of ["to", "cc", "bcc"]) {
    const target = field(fieldName)
    if (target) draw(`label-${fieldName}`, target)
  }
  const to = field("to")
  if (participant && to && nameOf(to) === participant) draw("me", to)
  else remove("me")
  if (date) draw("date", field("subject"), date)
  else remove("date")
}

// Runs in the source frame after the bridge, in the same script element, only
// for a source whose server profile is email (source-frame-document.ts).
export const MAIL_FRAME_SCRIPT = `(() => {
"use strict";
const decorateMail = ${decorateMail.toString()};
const participant = ${JSON.stringify(PARTICIPANT_NAME)};
const draw = () => {
  const header = document.querySelector("header[data-email]");
  if (header) decorateMail(header, null, participant, null);
};
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", draw);
else draw();
})();`
