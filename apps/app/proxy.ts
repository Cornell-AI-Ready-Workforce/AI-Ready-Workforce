import { NextResponse, type NextRequest } from "next/server"

import { NOT_FOUND_REWRITE_PATH, renderStatusPage } from "@/lib/error-page-html"
import { isEmployerPath, orgBaseDomain, resolveAiwHost } from "@/lib/org-host"
import { portalFeatureForPath } from "@/lib/portal-features"
import { getStaffSignInUrl } from "@/lib/staff-sign-in"
import { TRYOUT_VISITOR_COOKIE, TRYOUT_VISITOR_HEADER, TRYOUT_VISITOR_PATTERN, tryoutVisitorCookieOptions } from "@/lib/aiw/tryout-visitor"

let cachedAppDomain: string | undefined
let cachedApp: { url: string; operatorAliases: string[]; aliases: string[] } | null = null

function appConfiguration(raw: string | undefined) {
  if (raw === cachedAppDomain) return cachedApp
  const configured = raw?.trim()
  const url = configured ? URL.parse(`https://${configured}`) : null
  const base = url ? orgBaseDomain(url.hostname) : null
  cachedAppDomain = raw
  cachedApp = url ? {
    url: url.href,
    operatorAliases: [`ops.${url.hostname}`, `operator.${url.hostname}`, `ops.${base}`, `operator.${base}`],
    aliases: [`www.${url.hostname}`, `www.${base}`, ...(base !== url.hostname ? [base!] : [])],
  } : null
  return cachedApp
}

function notFound(request: NextRequest, headers: Headers): NextResponse {
  return NextResponse.rewrite(new URL(NOT_FOUND_REWRITE_PATH, request.url), {
    request: { headers },
  })
}

function unavailable(cause: string): NextResponse {
  console.error("aiw_proxy_unavailable", cause)
  return new NextResponse(renderStatusPage("unavailable"), {
    status: 503,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      "Retry-After": "60",
    },
  })
}

export async function proxy(request: NextRequest): Promise<NextResponse> {
  const pathname = request.nextUrl.pathname
  if (pathname === "/health") {
    return NextResponse.next()
  }

  const rawHost = request.headers.get("host") ?? request.nextUrl.host
  const host = resolveAiwHost(rawHost)
  const configuredAppDomain = process.env.AIW_APP_BASE_DOMAIN
  const app = appConfiguration(configuredAppDomain)
  if (configuredAppDomain?.trim() && !app) {
    console.error("aiw_proxy_invalid_AIW_APP_BASE_DOMAIN")
  }
  if (app) {
    const hostname = host.hostname
    const operatorAlias = app.operatorAliases.includes(hostname)
    if (operatorAlias || app.aliases.includes(hostname)) {
      const appUrl = new URL(app.url)
      appUrl.pathname = operatorAlias ? "/operator" : pathname
      appUrl.search = operatorAlias ? "" : request.nextUrl.search
      return NextResponse.redirect(appUrl, 308)
    }
  }
  const requestHeaders = new Headers(request.headers)
  requestHeaders.delete("x-aiw-org-slug")
  requestHeaders.delete(TRYOUT_VISITOR_HEADER)
  requestHeaders.set("x-aiw-pathname", pathname)

  if (host.kind === "unknown") {
    return notFound(request, requestHeaders)
  }

  const token = isEmployerPath(pathname) ? request.cookies.get("aiw-staff-session")?.value : undefined
  let sessionRequest: Promise<Response | null> | undefined
  if (host.orgSlug) {
    const apiBaseUrl = process.env.AIW_API_BASE_URL?.trim().replace(/\/$/, "")
    if (!apiBaseUrl) {
      return unavailable("org_lookup_unconfigured")
    }
    let tenantFound = false
    let sessionController: AbortController | undefined
    try {
      const tenantRequest = fetch(`${apiBaseUrl}/v1/tenant/by-slug/${encodeURIComponent(host.orgSlug)}`, {
        cache: "no-store",
        signal: AbortSignal.timeout(5000),
      })
      if (token) {
        sessionController = new AbortController()
        sessionRequest = fetch(`${apiBaseUrl}/v1/auth/session`, {
          headers: { Authorization: `Bearer ${token}`, "x-aiw-org-slug": host.orgSlug },
          cache: "no-store", redirect: "error",
          signal: AbortSignal.any([sessionController.signal, AbortSignal.timeout(5000)]),
        }).catch(() => null)
      }
      const response = await tenantRequest
      await response.body?.cancel()
      if (response.status === 404) {
        return notFound(request, requestHeaders)
      }
      if (response.status !== 204) {
        return unavailable("org_lookup_status")
      }
      tenantFound = true
    } catch {
      return unavailable("org_lookup_failed")
    } finally {
      if (!tenantFound && sessionRequest) {
        sessionController?.abort()
        void sessionRequest.then((response) => response?.body?.cancel()).catch(() => {})
      }
    }
    requestHeaders.set("x-aiw-org-slug", host.orgSlug)
  }

  if (pathname === "/") {
    if (host.kind === "organization" && !request.nextUrl.searchParams.has("participantId")) {
      return NextResponse.redirect(new URL("/dashboard", request.url))
    }
    // WS19 P-7: the platform root is the external-panel study front door.
    // Dev opens the operator portal unless a Connect arrival's
    // participantId marks the request as a front-door exercise.
    if (
      process.env.NODE_ENV !== "production" &&
      !request.nextUrl.searchParams.has("participantId")
    ) {
      return NextResponse.redirect(new URL("/operator", request.url))
    }
    return NextResponse.next({
      request: {
        headers: requestHeaders,
      },
    })
  }

  if (pathname === "/dev" || pathname.startsWith("/dev/")) {
    if (process.env.NODE_ENV === "production") {
      return notFound(request, requestHeaders)
    }
    if (host.kind === "organization") {
      return notFound(request, requestHeaders)
    }
    return NextResponse.next({
      request: {
        headers: requestHeaders,
      },
    })
  }

  if (isEmployerPath(pathname)) {
    if (host.kind !== "organization" || !host.orgSlug) {
      return notFound(request, requestHeaders)
    }
    if (token) {
      try {
        const response = await sessionRequest
        if (!response) return unavailable("staff_session_failed")
        if (response.status === 401) {
          await response.body?.cancel()
          const target = await getStaffSignInUrl(
            rawHost,
          )
          if (!target) {
            requestHeaders.delete("x-aiw-org-slug")
            return notFound(request, requestHeaders)
          }
          return NextResponse.redirect(new URL(target, request.url))
        }
        if (response.status === 403) {
          return new NextResponse(renderStatusPage("wrong-organization", {
            signInUrl: await getStaffSignInUrl(rawHost),
          }), {
            status: 403,
            headers: {
              "Content-Type": "text/html; charset=utf-8",
              "Cache-Control": "no-store",
            },
          })
        }
        if (!response.ok) return unavailable("staff_session_status")
        const session = await response.json()
        if (session.org_slug !== host.orgSlug || !Array.isArray(session.portal_features)) return unavailable("staff_session_invalid")
        if (!session.portal_features.includes(portalFeatureForPath(pathname))) return notFound(request, requestHeaders)
      } catch { return unavailable("staff_session_failed") }
    }
  }

  const storedVisitor = request.cookies.get(TRYOUT_VISITOR_COOKIE)?.value
  let visitor: string | null = null
  if (pathname === "/tryout" && request.method === "GET") {
    visitor = storedVisitor && TRYOUT_VISITOR_PATTERN.test(storedVisitor) ? storedVisitor : crypto.randomUUID()
    if (visitor !== storedVisitor) requestHeaders.set(TRYOUT_VISITOR_HEADER, visitor)
  }
  const response = NextResponse.next({
    request: {
      headers: requestHeaders,
    },
  })
  if (visitor) response.cookies.set(TRYOUT_VISITOR_COOKIE, visitor, tryoutVisitorCookieOptions())
  return response
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico).*)"],
}
