// The bridge a source frame runs (architecture/source-html-v1.md § Bridge, H6).
// The srcdoc puts it after the CSP meta and the token stylesheet, so it runs
// before every authored script. It must not contain a closing script tag.
//
// - Storage stand-ins come first: storage access throws in an opaque origin.
// - WebRTC (H21): RTCPeerConnection is removed before authored scripts run.
//   This is best effort only: a script can still reach it through a child
//   about:blank frame's globals. Pack review, which refuses WebRTC APIs, is the
//   primary control; the frame is not isolated from WebRTC.
// - The bridge keeps the native functions and getters it uses, taken before
//   authored scripts run, and accepts aiw:hello only as a trusted event from
//   the parent. Its capture listener runs first and hides aiw:hello from
//   authored listeners. The nonce stays in this closure and reaches only
//   object literals for the kept postMessage; no helper an authored script can
//   replace sees it. The nonce correlates messages with a load: authored
//   scripts share the frame, so the app still treats every message as untrusted.
// - Errors before aiw:hello wait for it. At most 12 are sent per load, as
//   kinds only: error text could hold candidate input.
// - A selection is sent when it is 1-4,000 characters and its message fits in
//   20 KB; any other selection counts as cleared, so the app never keeps a
//   stale toolbar after a message it would drop.
// - aiw:theme sets data-theme on html; authored listeners can redraw after it.
// - data-wide on html marks a page wider than the frame, and the document
//   profile draws its scroll bars only then (L628). html is measured with the
//   attribute off, as the browser draws it without the profile's bars, so the
//   bars the attribute draws never change the result. The page counts as wide
//   only when it runs more than 1 px past the client width: both are whole
//   pixels, and at a fractional zoom a page that fits can measure 1 px over.
//   Dropping the bars can clamp the scroll position to a smaller maximum, so
//   the measure puts the position back; on a page that now fits, the browser
//   clamps it again, which is right.
//   The attribute changes in the next animation frame, never inside the
//   observer's delivery, where resizing html would raise a ResizeObserver
//   loop error. WebKit keeps the native bars when the bar rule starts to
//   match after they are drawn, so when the attribute comes on, html's
//   overflow is hidden for one layout and the bars are drawn again with the
//   rule; a rule that stops matching needs no step. The step comes before
//   the scroll restore, so a position it moves is put back. It puts back
//   html's inline style as it was (cssText, so an authored longhand or
//   !important value stays). The same step runs in OutputPage's measure; the
//   frame cannot import it.
// - A table that is its own scroll box (a document source's table) and runs
//   more than 1 px past it gets a tab stop while it does, when it has none, so
//   a keyboard can scroll it, and the name of the app's table region
//   (table-scroll.tsx, written out because the frame cannot import it) when it
//   has no name of its own (a caption, aria-label, aria-labelledby or title).
//   It keeps its table role. The same measure runs it, and it takes back only
//   what it added: the stored source is never changed. While a box that got
//   something from the bridge has focus, the left and right arrow keys move it
//   80 px, as in the app's table region, unless other code already handled the
//   key: WebKit does not scroll a focused box with them. A table that has its
//   own tab stop and name keeps the browser's keys.
export const SOURCE_FRAME_BRIDGE_SCRIPT = `(() => {
"use strict";
const memoryStorage = () => {
  const items = new Map();
  return {
    get length() { return items.size; },
    key: (index) => Array.from(items.keys())[index] ?? null,
    getItem: (key) => items.get(String(key)) ?? null,
    setItem: (key, value) => { items.set(String(key), String(value)); },
    removeItem: (key) => { items.delete(String(key)); },
    clear: () => { items.clear(); },
  };
};
for (const name of ["localStorage", "sessionStorage"]) {
  Object.defineProperty(window, name, { value: memoryStorage(), configurable: true, enumerable: true });
}
for (const name of ["RTCPeerConnection", "webkitRTCPeerConnection"]) {
  Object.defineProperty(window, name, { value: undefined, writable: false, configurable: false });
}
const apply = Reflect.apply;
const getter = (prototype, name) => Object.getOwnPropertyDescriptor(prototype, name).get;
const sourceOf = getter(MessageEvent.prototype, "source");
const dataOf = getter(MessageEvent.prototype, "data");
const stopImmediatePropagation = Event.prototype.stopImmediatePropagation;
const stringify = JSON.stringify;
const encoder = new TextEncoder();
const encode = TextEncoder.prototype.encode;
const later = setTimeout;
const parentWindow = window.parent;
const post = parentWindow.postMessage.bind(parentWindow);
const bytes = (value) => apply(encode, encoder, [apply(stringify, JSON, [value])]).length;
let nonce = null;
let errors = 0;
const waiting = [];
const report = (kind) => {
  if (errors >= 12) return;
  errors += 1;
  if (nonce === null) waiting.push(kind);
  else post({ type: "aiw:error", nonce, kind }, "*");
};
window.addEventListener("error", (event) => report(event.target === window ? "runtime" : "resource"), true);
window.addEventListener("unhandledrejection", () => report("promise"));
window.addEventListener("load", () => later(() => {
  const body = document.body;
  if (!body || (!body.innerText.trim() && !body.querySelector("svg, canvas, img"))) report("blank");
}));
const box = (rect) => ({ x: rect.x, y: rect.y, width: rect.width, height: rect.height });
const union = (boxes) => {
  const left = Math.min(...boxes.map((item) => item.x));
  const top = Math.min(...boxes.map((item) => item.y));
  const right = Math.max(...boxes.map((item) => item.x + item.width));
  const bottom = Math.max(...boxes.map((item) => item.y + item.height));
  return { x: left, y: top, width: right - left, height: bottom - top };
};
// The selected text's own boxes, in document order. A range's getClientRects
// also returns the border box of every element it contains whole, so each
// selected text node is measured on its own.
const textBoxes = (range) => {
  const boxes = [];
  const root = range.commonAncestorContainer;
  const walker = document.createTreeWalker(root.nodeType === Node.TEXT_NODE ? root.parentNode : root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (!range.intersectsNode(node)) continue;
    const part = document.createRange();
    part.selectNodeContents(node);
    if (node === range.startContainer) part.setStart(node, range.startOffset);
    if (node === range.endContainer) part.setEnd(node, range.endOffset);
    for (const rect of Array.from(part.getClientRects())) if (rect.width > 0 && rect.height > 0) boxes.push(box(rect));
  }
  return boxes;
};
// Boxes share a visual line when they overlap by more than half the shorter height.
const sameLine = (a, b) => Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > Math.min(a.height, b.height) / 2;
// The whole first or last line: the fragments (inline formatting, wrapped
// text nodes) next to the end box that share its line, merged.
const line = (boxes, fromEnd) => {
  const ordered = fromEnd ? boxes.slice().reverse() : boxes;
  const fragments = [];
  for (const item of ordered) {
    if (fragments.length > 0 && !sameLine(ordered[0], item)) break;
    fragments.push(item);
  }
  return union(fragments);
};
// The selection without the nonce: its quote, bounding box and first and last lines.
const readSelection = () => {
  const selection = document.getSelection();
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return null;
  const quote = selection.toString().trim();
  if (!quote || Array.from(quote).length > 4000) return null;
  const boxes = [];
  for (let index = 0; index < selection.rangeCount; index += 1) boxes.push(...textBoxes(selection.getRangeAt(index)));
  if (boxes.length === 0) return null;
  const selected = { quote, rect: union(boxes), first_line: line(boxes, false), last_line: line(boxes, true) };
  // Type, nonce and their keys take well under 128 bytes.
  return bytes(selected) + 128 > 20480 ? null : selected;
};
let sent = "";
let scheduled = 0;
const sendSelection = () => {
  scheduled = 0;
  if (nonce === null) return;
  const selected = readSelection();
  const key = selected ? apply(stringify, JSON, [selected]) : "";
  if (key === sent) return;
  sent = key;
  if (selected) post({ type: "aiw:selection", nonce, quote: selected.quote, rect: selected.rect, first_line: selected.first_line, last_line: selected.last_line }, "*");
  else post({ type: "aiw:selection-cleared", nonce }, "*");
};
const scheduleSelection = () => {
  if (!scheduled) scheduled = later(sendSelection, 100);
};
document.addEventListener("selectionchange", scheduleSelection);
window.addEventListener("scroll", scheduleSelection, true);
window.addEventListener("resize", scheduleSelection);
const page = document.documentElement;
let widthFrame = 0;
const tableStops = new WeakMap();
const measureTables = () => {
  for (const table of Array.from(document.getElementsByTagName("table"))) {
    const overflow = getComputedStyle(table).overflowX;
    const scrolls = (overflow === "auto" || overflow === "scroll") && table.scrollWidth > table.clientWidth + 1;
    const added = tableStops.get(table);
    if (scrolls && !added) {
      const stop = !table.hasAttribute("tabindex");
      const name = !table.caption && !table.hasAttribute("aria-label") && !table.hasAttribute("aria-labelledby") && !table.hasAttribute("title");
      if (stop) table.setAttribute("tabindex", "0");
      if (name) table.setAttribute("aria-label", "Scrollable table");
      if (stop || name) tableStops.set(table, { stop, name });
    } else if (!scrolls && added) {
      if (added.stop) table.removeAttribute("tabindex");
      if (added.name) table.removeAttribute("aria-label");
      tableStops.delete(table);
    }
  }
};
document.addEventListener("keydown", (event) => {
  const table = event.target;
  if (!tableStops.has(table) || (event.key !== "ArrowLeft" && event.key !== "ArrowRight")) return;
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  table.scrollLeft += event.key === "ArrowRight" ? 80 : -80;
});
const measureWidth = () => {
  widthFrame = 0;
  const left = window.scrollX;
  const top = window.scrollY;
  const wide = page.hasAttribute("data-wide");
  page.removeAttribute("data-wide");
  page.toggleAttribute("data-wide", page.scrollWidth > page.clientWidth + 1);
  if (!wide && page.hasAttribute("data-wide")) {
    const cssText = page.style.cssText;
    page.style.setProperty("overflow", "hidden", "important");
    void page.offsetWidth;
    page.style.cssText = cssText;
  }
  if (window.scrollX !== left || window.scrollY !== top) window.scrollTo({ left, top, behavior: "instant" });
  measureTables();
};
const widthObserver = new ResizeObserver(() => {
  if (!widthFrame) widthFrame = requestAnimationFrame(measureWidth);
});
widthObserver.observe(page);
document.addEventListener("DOMContentLoaded", () => widthObserver.observe(document.body));
window.addEventListener("message", (event) => {
  if (!event.isTrusted || apply(sourceOf, event, []) !== parentWindow) return;
  const data = apply(dataOf, event, []);
  if (data === null || typeof data !== "object") return;
  if (data.type === "aiw:hello") {
    apply(stopImmediatePropagation, event, []);
    if (typeof data.nonce !== "string") return;
    nonce = data.nonce;
    post({ type: "aiw:ready", nonce }, "*");
    for (let index = 0; index < waiting.length; index += 1) post({ type: "aiw:error", nonce, kind: waiting[index] }, "*");
    waiting.length = 0;
  } else if (data.type === "aiw:theme" && (data.theme === "light" || data.theme === "dark")) {
    document.documentElement.setAttribute("data-theme", data.theme);
  }
}, true);
})();`
