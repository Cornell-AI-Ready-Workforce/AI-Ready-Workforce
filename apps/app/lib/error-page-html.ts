// Frozen interface for the error-page tracks. Owner of the body: the frontend (Opus) track.
// The proxy (Codex) track builds against these exports and must not change their signatures.

import { registers } from "@/design/tokens"
import { ERROR_PAGE_COPY, ERROR_PAGE_PRODUCT_NAME } from "@/lib/error-page-copy"
import { ERROR_PAGE_LOGO_DATA_URI } from "@/lib/error-page-logo"

/** Unmatched internal path: the proxy rewrites every 404 here so app/not-found.tsx renders it. */
export const NOT_FOUND_REWRITE_PATH = "/__aiw/not-found"

export type StatusPageKind = "unavailable" | "wrong-organization"

export interface StatusPageOptions {
  /** Staff sign-in URL for this host after "Sign out" (wrong-organization only); null keeps the current URL. */
  signInUrl?: string | null
}

const portal = registers.portal

interface PortalColors {
  text: { heading: string; body: string; invert: string }
  surface: { canvas: string; card: string }
  border: { default: string }
  accent: { base: string; hover: string }
}

function themeVariables(theme: PortalColors): string {
  return [
    `--canvas:${theme.surface.canvas}`,
    `--card:${theme.surface.card}`,
    `--heading:${theme.text.heading}`,
    `--body:${theme.text.body}`,
    `--border:${theme.border.default}`,
    `--accent:${theme.accent.base}`,
    `--accent-hover:${theme.accent.hover}`,
    `--on-accent:${theme.text.invert}`,
  ].join(";")
}

// The "A · Quiet notice" card (DESIGN.md §4 "Error pages"), with the portal
// register tokens from design/tokens.ts. app/not-found.tsx renders the same
// card with the app primitives. Hanken Grotesk is not loaded here, so the
// register's system fallbacks apply.
const STYLE = `:root{color-scheme:light;${themeVariables(portal)}}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;${themeVariables(portal.dark)}}}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--canvas);color:var(--body);font:${portal.type.body.fontSize}px/${portal.type.body.lineHeight} ${portal.fontFamily.sans};font-feature-settings:"ss01"}
main{display:grid;place-items:center;min-height:100vh;min-height:100dvh;padding:72px 16px}
.card{display:flex;flex-direction:column;align-items:center;gap:22px;width:min(420px,100%);padding:24px;background:var(--card);border:1px solid var(--border);border-radius:${portal.radius.card}px;text-align:center;animation:enter 180ms cubic-bezier(0.4,0,0.2,1)}
@keyframes enter{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.mark{display:flex;align-items:center;gap:10px}
.logo{display:inline-flex;width:34px;height:34px;padding:4px;border:1px solid var(--border);border-radius:${portal.radius.control}px;background:#fff}
.logo img{width:100%;height:100%;object-fit:contain}
.mark b{font-weight:600;color:var(--heading)}
.msg{display:flex;flex-direction:column;gap:8px}
h1{margin:0;font-size:25px;line-height:1.25;font-weight:600;letter-spacing:-0.01em;color:var(--heading);text-wrap:balance}
p{margin:0;text-wrap:pretty}
.btn{display:inline-flex;align-items:center;justify-content:center;height:38px;padding:0 14px;border:1px solid transparent;border-radius:${portal.radius.control}px;background:var(--accent);color:var(--on-accent);font-family:inherit;font-size:16px;font-weight:500;line-height:1;cursor:pointer;transition:background-color 120ms cubic-bezier(0.4,0,0.2,1)}
.btn:hover{background:var(--accent-hover)}
.btn:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.btn:disabled{opacity:.5;pointer-events:none}
.code{font-family:${portal.fontFamily.mono};font-size:${portal.type.micro.fontSize}px;font-variant-numeric:tabular-nums}
@media (max-width:480px){main{padding:40px 16px;place-items:start center}.btn{width:100%}}
@media (prefers-reduced-motion:reduce){.card{animation:none}.btn{transition:none}}`

const HTML_ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => HTML_ESCAPES[character])
}

const LOCAL_BASE = "https://local.invalid"

// A same-origin path ("/sign-in") or an https URL (an identity provider).
// URL parsing drops tabs and newlines and reads "\" as "/", so "/<TAB>/host"
// would resolve off-site: those characters are refused outright, and a path
// must still resolve to the fixed base's origin. Anything else is a caller
// bug, not a page to serve.
function checkedSignInUrl(value: string | null | undefined): string | null {
  if (value == null) return null
  try {
    if (!/[\u0000-\u001f\u007f\\]/.test(value)) {
      if (value.startsWith("/") && new URL(value, LOCAL_BASE).origin === LOCAL_BASE) return value
      if (new URL(value).protocol === "https:") return value
    }
  } catch {
    // Not an absolute URL: rejected below.
  }
  throw new TypeError("renderStatusPage: signInUrl must be a same-origin path or an https URL")
}

// ES5 so it parses wherever the page loads. The body is a polite live region,
// so the failure line is announced.
const SIGN_OUT_SCRIPT = `(function () {
var button = document.getElementById("action");
var body = document.getElementById("body");
var next = button.getAttribute("data-next");
button.addEventListener("click", function () {
button.disabled = true;
button.textContent = ${JSON.stringify(ERROR_PAGE_COPY["wrong-organization"].pendingAction)};
function failed() {
button.disabled = false;
button.textContent = ${JSON.stringify(ERROR_PAGE_COPY["wrong-organization"].action)};
body.textContent = ${JSON.stringify(ERROR_PAGE_COPY["wrong-organization"].failure)};
}
fetch("/api/staff-auth/session", { method: "DELETE", credentials: "same-origin", cache: "no-store" }).then(function (response) {
if (!response.ok) return failed();
if (next) window.location.assign(next); else window.location.reload();
}, failed);
});
})();`

function actionMarkup(kind: StatusPageKind, signInUrl: string | null): string {
  const copy = ERROR_PAGE_COPY[kind]
  if (kind === "unavailable") {
    return `<button class="btn" type="button" onclick="window.location.reload()">${escapeHtml(copy.action)}</button>`
  }
  const next = signInUrl === null ? "" : ` data-next="${escapeHtml(signInUrl)}"`
  return `<button class="btn" id="action" type="button"${next}>${escapeHtml(copy.action)}</button>
<script>${SIGN_OUT_SCRIPT}</script>`
}

/** A complete HTML document for a proxy-served 503 or 403 page. */
export function renderStatusPage(kind: StatusPageKind, options: StatusPageOptions = {}): string {
  const copy = ERROR_PAGE_COPY[kind]
  const signInUrl = kind === "wrong-organization" ? checkedSignInUrl(options.signInUrl) : null
  const live = kind === "wrong-organization" ? ` aria-live="polite"` : ""
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>${escapeHtml(copy.title)}</title>
<style>${STYLE}</style>
</head>
<body>
<main>
<div class="card">
<div class="mark"><span class="logo" aria-hidden="true"><img alt="" src="${ERROR_PAGE_LOGO_DATA_URI}"></span><b>${escapeHtml(ERROR_PAGE_PRODUCT_NAME)}</b></div>
<div class="msg"><h1>${escapeHtml(copy.heading)}</h1><p id="body"${live}>${escapeHtml(copy.body)}</p></div>
${actionMarkup(kind, signInUrl)}
<p class="code">${escapeHtml(copy.code)}</p>
</div>
</main>
</body>
</html>
`
}
