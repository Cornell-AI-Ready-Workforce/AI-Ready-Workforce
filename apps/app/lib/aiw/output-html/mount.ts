// Mounting a validated output file (architecture/output-html-v1.md,
// Rendering): sanitize, then build the validated tree in a Shadow DOM. Style
// text goes in through textContent, never through HTML parsing. :root maps to
// an inner wrapper, never to :host; the host's trusted rules come from the
// outer scope, which wins over every shadow rule.

import { replaceRootSelectors } from "./css-styles"
import { readOutput, type OutputReading, type SanitizedOutput } from "./sanitize"
import { elementChildren, type OutputElement, type OutputNode } from "./tree"

const SVG_NAMESPACE = "http://www.w3.org/2000/svg"
// The HTML parser's SVG name adjustments for this vocabulary; lxml stores them lowercase.
const SVG_NAMES: ReadonlyMap<string, string> = new Map([
  ["clippath", "clipPath"], ["lineargradient", "linearGradient"], ["radialgradient", "radialGradient"], ["viewbox", "viewBox"],
  ["preserveaspectratio", "preserveAspectRatio"], ["gradientunits", "gradientUnits"], ["gradienttransform", "gradientTransform"],
])
export const OUTPUT_ROOT_ATTRIBUTE = "data-output-root"
// H24: the document cannot make a graphic overflow its box; it cannot use !important.
const TRUSTED_CSS = "svg{overflow:hidden!important}"
// The host's trusted rules; the caller sets the pane's size.
const HOST_STYLE: ReadonlyArray<readonly [string, string]> = [["contain", "layout paint"], ["isolation", "isolate"], ["overflow", "auto"]]

function domNode(document: Document, node: OutputNode, svg: boolean): Node {
  if (node.type === "text") return document.createTextNode(node.data)
  if (node.type === "comment") return document.createComment(node.data)
  const inSvg = svg || node.tag === "svg"
  const element = inSvg ? document.createElementNS(SVG_NAMESPACE, SVG_NAMES.get(node.tag) ?? node.tag) : document.createElement(node.tag)
  for (const [name, value] of node.attributes) element.setAttribute(inSvg ? (SVG_NAMES.get(name) ?? name) : name, value)
  for (const child of node.children) element.append(domNode(document, child, inSvg))
  return element
}

/** The validated tree's html and body as DOM nodes of document; html carries the root marker. */
export function outputDom(document: Document, root: OutputElement): HTMLElement {
  const wrapper = document.createElement("html")
  for (const [name, value] of root.attributes) wrapper.setAttribute(name, value)
  wrapper.setAttribute(OUTPUT_ROOT_ATTRIBUTE, "")
  const body = elementChildren(root).find((child) => child.tag === "body")!
  wrapper.append(domNode(document, body, false))
  return wrapper
}

/**
 * Mounts a sanitized file in host's open shadow root, replacing what it held.
 * frameCss: trusted rules the renderer adds inside the shadow root, such as a
 * deck's slide frame.
 */
export function mountOutput(host: HTMLElement, output: SanitizedOutput, frameCss = ""): ShadowRoot {
  for (const [property, value] of HOST_STYLE) host.style.setProperty(property, value)
  const shadow = host.shadowRoot ?? host.attachShadow({ mode: "open" })
  const document = host.ownerDocument
  const documentStyle = document.createElement("style")
  documentStyle.textContent = replaceRootSelectors(output.css, `[${OUTPUT_ROOT_ATTRIBUTE}]`)
  const trustedStyle = document.createElement("style")
  trustedStyle.textContent = `${TRUSTED_CSS}\n${frameCss}`
  shadow.replaceChildren(documentStyle, trustedStyle, outputDom(document, output.root))
  return shadow
}

/** Sanitizes html, then mounts it; a refused file leaves the shadow root empty. */
export function renderOutput(host: HTMLElement, html: string, frameCss = ""): OutputReading {
  const reading = readOutput(html)
  if (reading.output !== null) mountOutput(host, reading.output, frameCss)
  else (host.shadowRoot ?? host.attachShadow({ mode: "open" })).replaceChildren()
  return reading
}
