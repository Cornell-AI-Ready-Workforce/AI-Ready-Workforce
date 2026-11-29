export type AiwHostKind = "platform" | "organization" | "unknown"

export interface AiwHostResolution {
  kind: AiwHostKind
  hostname: string
  port: string | null
  orgSlug: string | null
  baseHostname: string | null
}

const LOCAL_PLATFORM_HOSTS = new Set(["localhost", "127.0.0.1", "test", "testserver"])
const LOCAL_ORG_SUFFIXES = [".localhost", ".test"]
const RESERVED_ORG_SLUGS = new Set(["app", "api", "rf", "www", "mail", "ops", "operator"])

export function orgBaseDomain(appBaseDomain: string): string {
  return appBaseDomain.replace(/^app\./, "")
}

function isOrganizationSlug(slug: string): boolean {
  // Match the backend /v1/tenant/by-slug/{org_slug} path validator.
  return slug.length <= 63 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug) && !RESERVED_ORG_SLUGS.has(slug)
}

function normalizeHostname(value: string): string {
  return value.trim().toLowerCase().replace(/\.$/, "")
}

function splitHost(value: string | null | undefined): { hostname: string; port: string | null } {
  const raw = (value ?? "").trim()
  if (!raw) {
    return { hostname: "", port: null }
  }

  const withoutBrackets = raw.replace(/^\[/, "").replace(/\]$/, "")
  const lastColon = withoutBrackets.lastIndexOf(":")
  if (lastColon <= 0 || withoutBrackets.includes("::")) {
    return { hostname: normalizeHostname(withoutBrackets), port: null }
  }

  return {
    hostname: normalizeHostname(withoutBrackets.slice(0, lastColon)),
    port: withoutBrackets.slice(lastColon + 1) || null,
  }
}

export function resolveAiwHost(rawHost: string | null | undefined): AiwHostResolution {
  const { hostname, port } = splitHost(rawHost)
  const configuredBaseDomain = normalizeHostname(process.env.AIW_APP_BASE_DOMAIN ?? "")
  if (!hostname) {
    return { kind: "unknown", hostname: "", port, orgSlug: null, baseHostname: null }
  }

  if (LOCAL_PLATFORM_HOSTS.has(hostname)) {
    return { kind: "platform", hostname, port, orgSlug: null, baseHostname: hostname }
  }

  if (configuredBaseDomain) {
    if (hostname === configuredBaseDomain) {
      return {
        kind: "platform",
        hostname,
        port,
        orgSlug: null,
        baseHostname: configuredBaseDomain,
      }
    }
    for (const baseDomain of [configuredBaseDomain, orgBaseDomain(configuredBaseDomain)]) {
      const suffix = `.${baseDomain}`
      if (hostname.endsWith(suffix)) {
        const orgSlug = hostname.slice(0, -suffix.length)
        if (isOrganizationSlug(orgSlug)) {
          return {
            kind: "organization",
            hostname,
            port,
            orgSlug,
            baseHostname: configuredBaseDomain,
          }
        }
      }
    }
  }

  for (const suffix of LOCAL_ORG_SUFFIXES) {
    if (hostname.endsWith(suffix)) {
      const orgSlug = hostname.slice(0, -suffix.length)
      if (isOrganizationSlug(orgSlug)) {
        return {
          kind: "organization",
          hostname,
          port,
          orgSlug,
          baseHostname: suffix.slice(1),
        }
      }
    }
  }

  return { kind: "unknown", hostname, port, orgSlug: null, baseHostname: null }
}

export const EMPLOYER_ROUTE_PREFIXES = ["/dashboard", "/team"] as const

export function isEmployerPath(pathname: string): boolean {
  return EMPLOYER_ROUTE_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  )
}

function withPort(hostname: string, port: string | null): string {
  return port ? `${hostname}:${port}` : hostname
}

function resolveOrgBaseHostname(baseHostname: string): string {
  if (baseHostname === "127.0.0.1") {
    return "localhost"
  }
  return orgBaseDomain(baseHostname)
}

/** The host org hosts sit under (`<slug>.` + this), with the request port. Needs the server-only AIW_APP_BASE_DOMAIN. */
export function buildOrgHostBase(currentHost: string | null | undefined): string {
  const resolved = resolveAiwHost(currentHost)
  if (!resolved.baseHostname) {
    throw new Error("Cannot determine organization host base domain.")
  }
  return withPort(resolveOrgBaseHostname(resolved.baseHostname), resolved.port)
}

export function buildOrgAppOrigin(args: {
  orgSlug: string
  currentHost: string | null | undefined
  protocol?: string | null
}): string {
  const protocol = args.protocol?.trim() || "http"
  return `${protocol}://${args.orgSlug}.${buildOrgHostBase(args.currentHost)}`
}

export function buildPlatformAppOrigin(args: {
  currentHost: string | null | undefined
  protocol?: string | null
}): string {
  const resolved = resolveAiwHost(args.currentHost)
  const protocol = args.protocol?.trim() || "http"
  if (!resolved.baseHostname) {
    throw new Error("Cannot determine platform host base domain.")
  }
  return `${protocol}://${withPort(resolved.baseHostname, resolved.port)}`
}

export function buildOrgAppUrl(args: {
  orgSlug: string
  currentHost: string | null | undefined
  pathname: string
  protocol?: string | null
  searchParams?: URLSearchParams
}): string {
  const url = new URL(args.pathname, buildOrgAppOrigin(args))
  if (args.searchParams) {
    url.search = args.searchParams.toString()
  }
  return url.toString()
}

export function buildPlatformAppUrl(args: {
  currentHost: string | null | undefined
  pathname: string
  protocol?: string | null
  searchParams?: URLSearchParams
}): string {
  const url = new URL(args.pathname, buildPlatformAppOrigin(args))
  if (args.searchParams) {
    url.search = args.searchParams.toString()
  }
  return url.toString()
}
