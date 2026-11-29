import "server-only"

import { cache } from "react"

import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { resolveAiwHost } from "@/lib/org-host"

const getOrgPublic = cache((slug: string) => createAiwClientFromEnv().getOrgPublic(slug))

export async function getStaffSignInUrl(currentHost: string | null): Promise<string | null> {
  const host = resolveAiwHost(currentHost)
  if (host.kind === "organization") {
    const org = await getOrgPublic(host.orgSlug!)
    if (org.staff_auth_mode === "password") return "/sign-in"
  }
  return null
}
