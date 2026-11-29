import "server-only"

import { cache } from "react"
import { cookies, headers } from "next/headers"
import { notFound, redirect } from "next/navigation"
import type { NextResponse } from "next/server"

import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { AiwApiError, type CurrentUserSession, type StaffSessionRole } from "@/lib/aiw/types"
import { resolveAiwHost } from "@/lib/org-host"
import { getStaffSignInUrl } from "@/lib/staff-sign-in"

export const STAFF_SESSION_COOKIE = "aiw-staff-session"
export const STAFF_ORG_SLUG_COOKIE = "aiw-staff-org-slug"

interface StaffCookieOptionOverrides {
  secure?: boolean
}

function buildStaffCookieOptions(maxAge: number, overrides: StaffCookieOptionOverrides = {}) {
  return {
    httpOnly: true,
    secure: overrides.secure ?? process.env.NODE_ENV === "production",
    sameSite: "lax" as const,
    path: "/",
    maxAge,
  }
}

export function staffCookieSecureForRequest(request: Request): boolean {
  const forwardedProto = request.headers
    .get("x-forwarded-proto")
    ?.split(",")[0]
    ?.trim()
    .toLowerCase()
  if (forwardedProto) {
    return forwardedProto === "https"
  }
  return new URL(request.url).protocol === "https:"
}

export async function readStoredStaffToken(): Promise<string | null> {
  const cookieStore = await cookies()
  return cookieStore.get(STAFF_SESSION_COOKIE)?.value ?? null
}

export async function readStoredStaffOrgSlug(): Promise<string | null> {
  const cookieStore = await cookies()
  return cookieStore.get(STAFF_ORG_SLUG_COOKIE)?.value ?? null
}

export const getCurrentStaffSession = cache(async (): Promise<CurrentUserSession | null> => {
  const token = await readStoredStaffToken()
  if (!token) {
    return null
  }

  const headerStore = await headers()
  const host = resolveAiwHost(headerStore.get("host"))
  if (host.kind === "unknown") return null
  const orgSlug = host.orgSlug ?? (await readStoredStaffOrgSlug())
  if (!orgSlug) {
    return null
  }

  try {
    const client = createAiwClientFromEnv()
    return await client.getCurrentStaffSession(token, orgSlug)
  } catch (error) {
    if (error instanceof AiwApiError && error.status === 401) {
      return null
    }
    throw error
  }
})

export async function requireCurrentStaffSession(allowedRoles?: StaffSessionRole[]): Promise<CurrentUserSession> {
  const session = await getCurrentStaffSession()
  if (!session) {
    const headerStore = await headers()
    const redirectUrl = await getStaffSignInUrl(
      headerStore.get("host"),
    )
    if (!redirectUrl) notFound()
    redirect(redirectUrl)
  }

  if (allowedRoles && !allowedRoles.includes(session.role)) {
    throw new Error(`Forbidden for role ${session.role}`)
  }

  return session
}

export function applyStaffSessionCookies(
  response: NextResponse,
  payload: {
    accessToken: string
    orgSlug: string
    expiresAt?: string
  },
  overrides: StaffCookieOptionOverrides = {},
): NextResponse {
  const maxAge = payload.expiresAt ? Math.max(0, Math.floor((Date.parse(payload.expiresAt) - Date.now()) / 1000)) : 3600
  response.cookies.set(STAFF_SESSION_COOKIE, payload.accessToken, buildStaffCookieOptions(maxAge, overrides))
  response.cookies.set(STAFF_ORG_SLUG_COOKIE, payload.orgSlug, buildStaffCookieOptions(maxAge, overrides))
  return response
}

export function applyClearedStaffSessionCookies(
  response: NextResponse,
  overrides: StaffCookieOptionOverrides = {},
): NextResponse {
  response.cookies.set(STAFF_SESSION_COOKIE, "", buildStaffCookieOptions(0, overrides))
  response.cookies.set(STAFF_ORG_SLUG_COOKIE, "", buildStaffCookieOptions(0, overrides))
  return response
}
