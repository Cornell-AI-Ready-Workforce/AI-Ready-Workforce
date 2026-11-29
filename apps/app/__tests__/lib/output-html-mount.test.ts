// @vitest-environment jsdom
import { describe, expect, it } from "vitest"

import { renderOutput } from "@/lib/aiw/output-html/mount"

const FILE = `<!DOCTYPE html>
<html lang="en" data-doc-version="1" data-profile="document"><head><meta charset="utf-8"><title>T</title><style>:root{color:var(--doc-fg)}p:not(:root){font-size:16px}</style></head><body><main data-doc><p data-id="p1">Text</p><figure><svg viewBox="0 0 4 4" aria-hidden="true"><defs><linearGradient id="g1"><stop offset="0"/></linearGradient></defs><path d="M0 0H4" style="fill:url(#g1)"/></svg><figcaption data-id="c">Mark</figcaption></figure></main></body></html>`

describe("renderOutput", () => {
  it("mounts the validated tree behind trusted host and svg rules", () => {
    const host = document.createElement("div")
    expect(renderOutput(host, FILE, "section{color:inherit}").rule).toBeNull()

    expect(host.style.getPropertyValue("contain")).toBe("layout paint")
    expect(host.style.getPropertyValue("isolation")).toBe("isolate")
    expect(host.style.getPropertyValue("overflow")).toBe("auto")
    const [documentStyle, trustedStyle, wrapper] = Array.from(host.shadowRoot!.children)
    // :root maps to the inner wrapper, never to :host.
    expect(documentStyle.textContent).toBe("[data-output-root]{color:var(--doc-fg)}p:not([data-output-root]){font-size:16px}")
    expect(trustedStyle.textContent).toBe("svg{overflow:hidden!important}\nsection{color:inherit}")
    expect(wrapper.localName).toBe("html")
    expect(wrapper.getAttribute("lang")).toBe("en")
    expect(wrapper.hasAttribute("data-output-root")).toBe(true)
    expect(wrapper.querySelector("main[data-doc] p")?.textContent).toBe("Text")
    // SVG elements get the SVG namespace and the names the canonical file lowercases.
    const gradient = wrapper.querySelector("svg defs > *")!
    expect([gradient.namespaceURI, gradient.localName]).toEqual(["http://www.w3.org/2000/svg", "linearGradient"])
    expect(wrapper.querySelector("svg")!.getAttribute("viewBox")).toBe("0 0 4 4")
  })

  it("leaves nothing mounted for a refused file", () => {
    const host = document.createElement("div")
    renderOutput(host, FILE)

    expect(renderOutput(host, FILE.replace("16px", "0px")).rule).toBe("css_hidden_text")
    expect(host.shadowRoot!.childNodes).toHaveLength(0)
  })
})
