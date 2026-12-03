import "server-only"

import { createHash } from "node:crypto"
import { cookies, headers } from "next/headers"
import { redirect } from "next/navigation"

import { assessmentSessionCookieNames, sessionTokenMaxAgeSeconds } from "@/lib/aiw/assessment-session-cookies"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { mapApiError } from "@/lib/aiw/front-door"
import { signSessionBinding, verifySessionBinding } from "@/lib/aiw/session-binding"
import { TRYOUT_VISITOR_COOKIE, TRYOUT_VISITOR_HEADER, TRYOUT_VISITOR_PATTERN } from "@/lib/aiw/tryout-visitor"
import { AiwApiError } from "@/lib/aiw/types"

type LaunchDetails = { mode: "begin"; timeLimitMinutes: number | null; secondTask: boolean } | { mode: "continue" }
type PendingOffer = LaunchDetails & { version: string }

export function tryoutVisitorId(cookieStore: Awaited<ReturnType<typeof cookies>>): string | null {
  const id = cookieStore.get(TRYOUT_VISITOR_COOKIE)?.value
  return id && TRYOUT_VISITOR_PATTERN.test(id) ? id : null
}

function offerBinding(encoded: string, orgSlug: string | null, visitorId: string) {
  return `tryout-offer:v1:${orgSlug ?? ""}:${visitorId}:${encoded}`
}

export function parseTryoutOffer(rawOffer: string | null, orgSlug: string | null, storedId: string | null) {
  if (!storedId || typeof rawOffer !== "string" || rawOffer.length > 512) return null
  const [encoded, signature, extra] = rawOffer.split(".")
  if (!encoded || !signature || extra !== undefined ||
      !verifySessionBinding(offerBinding(encoded, orgSlug, storedId), signature)) return null
  try {
    const offer = JSON.parse(Buffer.from(encoded, "base64url").toString()) as PendingOffer
    return { ...offer, visitorId: storedId }
  } catch {
    return null
  }
}

export function tryoutUnavailable(error: unknown): string {
  const reason = mapApiError(error)
  console.error("[open-entry] launch failed", {
    reason,
    status: error instanceof AiwApiError ? error.status : null,
    errorCode: error instanceof AiwApiError ? error.errorCode : null,
    requestId: error instanceof AiwApiError ? error.requestId : null,
  })
  return `/tryout/unavailable?reason=${reason}`
}

export async function readTryoutLaunch(): Promise<LaunchDetails & { offer: string }> {
  const [cookieStore, requestHeaders] = await Promise.all([cookies(), headers()])
  const newVisitor = requestHeaders.get(TRYOUT_VISITOR_HEADER)
  const existingVisitor = newVisitor ? null : tryoutVisitorId(cookieStore)
  const visitorId = newVisitor ?? existingVisitor
  if (!visitorId) redirect("/tryout/unavailable?reason=unavailable")
  const orgSlug = requestHeaders.get("x-aiw-org-slug")
  let view
  try {
    view = await createAiwClientFromEnv().getOpenEntryView({ visitorId: existingVisitor, orgSlug }, forwardedClientIp(requestHeaders))
  } catch (error) {
    if (error instanceof AiwApiError && error.status === 410) redirect("/link-unavailable?reason=expired")
    redirect(tryoutUnavailable(error))
  }
  if (view.resume_key && view.resume_surface) {
    const prefix = assessmentSessionCookieNames("").sessionId
    for (const { value: sessionId } of cookieStore.getAll().filter(({ name }) => name.startsWith(prefix))) {
      if (!TRYOUT_VISITOR_PATTERN.test(sessionId) || createHash("sha256").update(sessionId).digest("hex") !== view.resume_key) continue
      const names = assessmentSessionCookieNames(sessionId)
      const signature = cookieStore.get(names.signature)?.value
      const expiry = cookieStore.get(names.expiresAt)?.value
      if (signature && verifySessionBinding(sessionId, signature) && cookieStore.get(names.token)?.value &&
          expiry && sessionTokenMaxAgeSeconds(expiry) !== null) {
        redirect(`/session/${sessionId}/${view.resume_surface}`)
      }
    }
  }
  const launch: LaunchDetails = view.mode === "begin"
    ? { mode: "begin", timeLimitMinutes: view.time_limit_minutes, secondTask: view.second_task }
    : { mode: "continue" }
  const offer: PendingOffer = { ...launch, version: view.version }
  const encoded = Buffer.from(JSON.stringify(offer)).toString("base64url")
  return { ...launch, offer: `${encoded}.${signSessionBinding(offerBinding(encoded, orgSlug, visitorId))}` }
}
