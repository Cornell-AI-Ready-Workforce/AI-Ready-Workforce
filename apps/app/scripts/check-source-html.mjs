// The headless half of the source_html_v1 pack-build check
// (architecture/source-html-v1.md § Pack-build checks). apps/api/scripts/
// check_source_html.py runs the static checks, sends this script the sources
// that pass them, and writes the stamp. Node-only; needs
// `npx playwright install chromium`.
//
// Each source loads as the app renders it: the app's srcdoc (CSP, token
// stylesheet, and the bridge with its storage stand-ins) in a
// sandbox="allow-scripts" frame, once with each initial theme. The parent is a
// synthetic https document served here, so relative URLs in the source resolve
// against an app-like origin. A probe after the bridge, before every authored
// script, reports uncaught errors, unhandled rejections and CSP-blocked loads to
// the parent. Every other request is recorded and aborted, so the network stays
// blocked; WebSockets and frame navigations are recorded too. The app's
// frame-src 'none' header is left out so that a navigation shows as a request
// here instead of being dropped.
//
// Usage: node scripts/check-source-html.mjs < sources.json
// Reads [{path, content}] on stdin; prints [{path, network, errors}] in order.
import { text } from "node:stream/consumers"
import { chromium } from "@playwright/test"

import { buildSourceSrcdoc, SOURCE_FRAME_BRIDGE_SCRIPT } from "./source-check-modules.mjs"

// The app's load clock (source-html-v1.md § Bridge): a source that has not
// loaded by then is reset in the app.
const LOAD_TIMEOUT_MS = 10_000
// Time for timers and theme redraws after load. Errors later than this are not seen.
const SETTLE_MS = 500
// A script that never yields also stops the parent page's load clock when the
// frame shares its process, so Node keeps its own deadline per load.
const SOURCE_DEADLINE_MS = LOAD_TIMEOUT_MS + 5_000
// CSP violations of these kinds block code, not a load; a blocked eval throws,
// and the error listener reports it.
const CODE_VIOLATIONS = new Set(["inline", "eval", "wasm-eval", "trusted-types-policy", "trusted-types-sink"])
// The bridge element's start: an email's decorator follows the bridge in the
// same element, so the probe goes after that element's end.
const BRIDGE = `<script>${SOURCE_FRAME_BRIDGE_SCRIPT}`
const THEMES = ["light", "dark"]
// Served for the parent navigation only; every other request is a finding.
const PARENT_URL = "https://app.source-check.invalid/session/check"
const PARENT_HTML = '<!DOCTYPE html><html><head><meta charset="utf-8"><title>Source check</title></head><body></body></html>'

const PROBE = `<script>(() => {
const post = window.parent.postMessage.bind(window.parent);
const send = (kind, detail) => post({ type: "aiw-check", kind, detail: String(detail).slice(0, 500) }, "*");
window.addEventListener("error", (event) => {
  if (event.target === window) send("error", event.message || "Uncaught error");
}, true);
window.addEventListener("unhandledrejection", (event) => {
  const reason = event.reason;
  send("error", "Unhandled rejection: " + (reason && reason.message ? reason.message : reason));
});
document.addEventListener("securitypolicyviolation", (event) => {
  send("blocked", event.effectiveDirective + " " + event.blockedURI);
});
})();</script>`

// The server's profile of the source (html_profile in apps/api/app/content/
// formats/profiles.py): the html element's data-profile, read here by the
// browser's HTML parser. The static checks refuse any other value.
const SOURCE_PROFILES = new Set(["document", "email"])

async function sourceProfile(page, content) {
  const profile = await page.evaluate(
    (html) => new DOMParser().parseFromString(html, "text/html").documentElement.getAttribute("data-profile"),
    content,
  )
  if (profile !== null && !SOURCE_PROFILES.has(profile)) throw new Error(`unknown source profile: ${profile}`)
  return profile
}

function checkedSrcdoc(body, profile, theme) {
  const srcdoc = buildSourceSrcdoc(body, profile, theme)
  const end = srcdoc?.indexOf(BRIDGE)
  if (srcdoc === null || end < 0) throw new Error("the app cannot build a frame for this source (head prefix)")
  const at = srcdoc.indexOf("</script>", end) + "</script>".length
  return srcdoc.slice(0, at) + PROBE + srcdoc.slice(at)
}

function isNetwork(blocked) {
  const uri = blocked.slice(blocked.indexOf(" ") + 1)
  return !CODE_VIOLATIONS.has(uri) && !/^(data|blob)(:|$)/.test(uri)
}

// Runs in the parent page: mounts the frame and resolves whether it loaded in time.
async function mount([srcdoc, timeout]) {
  window.aiwCheck = []
  const frame = document.createElement("iframe")
  addEventListener("message", (event) => {
    if (event.source === frame.contentWindow && event.data?.type === "aiw-check") window.aiwCheck.push(event.data)
  })
  frame.setAttribute("sandbox", "allow-scripts")
  frame.style.cssText = "width:960px;height:720px;border:0"
  const loaded = new Promise((resolve) => frame.addEventListener("load", () => resolve(true), { once: true }))
  frame.srcdoc = srcdoc
  document.body.append(frame)
  return Promise.race([loaded, new Promise((resolve) => setTimeout(() => resolve(false), timeout))])
}

async function postTheme(page, theme) {
  await page.evaluate((value) => {
    document.querySelector("iframe").contentWindow.postMessage({ type: "aiw:theme", theme: value }, "*")
  }, theme)
  await page.waitForTimeout(SETTLE_MS / 2)
}

// One load with one initial theme; errors carry the theme.
async function checkLoad(browser, content, theme, { network, errors }) {
  const context = await browser.newContext({ viewport: { width: 1000, height: 760 } })
  try {
    const page = await context.newPage()
    let parentServed = false
    await page.route("**/*", (route) => {
      const request = route.request()
      if (!parentServed && request.url() === PARENT_URL && request.frame() === page.mainFrame()) {
        parentServed = true
        return route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: PARENT_HTML })
      }
      if (!request.url().startsWith("data:")) network.add(`request ${request.url()}`)
      return route.abort("blockedbyclient")
    })
    page.on("websocket", (socket) => network.add(`websocket ${socket.url()}`))
    page.on("framenavigated", (frame) => {
      const url = frame.url().split("#")[0]
      if (frame !== page.mainFrame() && url !== "about:srcdoc") network.add(`navigation ${frame.url()}`)
    })
    page.on("crash", () => errors.push(`${theme}: the page crashed`))
    await page.goto(PARENT_URL)
    const srcdoc = checkedSrcdoc(content, await sourceProfile(page, content), theme)
    if (!(await page.evaluate(mount, [srcdoc, LOAD_TIMEOUT_MS]))) {
      errors.push(`${theme}: the frame did not finish loading within ${LOAD_TIMEOUT_MS / 1000} seconds`)
    } else {
      await postTheme(page, theme === "light" ? "dark" : "light")
      await postTheme(page, theme)
    }
    for (const { kind, detail } of await page.evaluate(() => window.aiwCheck)) {
      if (kind === "error") errors.push(`${theme}: ${detail}`)
      else if (isNetwork(detail)) network.add(`blocked ${detail}`)
    }
  } finally {
    await context.close()
  }
}

// Resolves false when the load did not finish in time.
async function finishesInTime(browser, content, theme, findings) {
  const run = checkLoad(browser, content, theme, findings)
  run.catch(() => {}) // A run cut off by the deadline rejects when its browser closes.
  let timer
  const deadline = new Promise((resolve) => { timer = setTimeout(() => resolve(false), SOURCE_DEADLINE_MS) })
  try {
    return await Promise.race([run.then(() => true), deadline])
  } finally {
    clearTimeout(timer)
  }
}

const sources = JSON.parse(await text(process.stdin))
let browser = await chromium.launch({ headless: true })
try {
  const reports = []
  for (const { path, content } of sources) {
    const findings = { network: new Set(), errors: [] }
    for (const theme of THEMES) {
      if (!(await finishesInTime(browser, content, theme, findings))) {
        findings.errors.push(`${theme}: the source did not finish its check within ${SOURCE_DEADLINE_MS / 1000} seconds`)
        await browser.close()
        browser = await chromium.launch({ headless: true })
      }
    }
    reports.push({ path, network: [...findings.network], errors: findings.errors })
  }
  console.log(JSON.stringify(reports))
} finally {
  await browser.close()
}
