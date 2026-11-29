import "server-only"

import { cache } from "react"
import { headers } from "next/headers"
import { notFound } from "next/navigation"

import { loadOrgPublic } from "@/lib/aiw/org-portal-loaders"
import { AiwApiError } from "@/lib/aiw/types"
import { resolveAiwHost } from "@/lib/org-host"

/**
 * True on the host of a password-auth organization, which gets the WS23
 * portal. Other hosts have no employer console.
 */
export const usesOrgPortal = cache(async (): Promise<boolean> => {
  if (resolveAiwHost((await headers()).get("host")).kind !== "organization") return false
  try {
    return (await loadOrgPublic()).staff_auth_mode === "password"
  } catch (error) {
    if (error instanceof AiwApiError && error.status === 404) notFound()
    throw error
  }
})
