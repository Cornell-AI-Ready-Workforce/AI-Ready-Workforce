import { EMPLOYER_ROUTE_PREFIXES } from "@/lib/org-host"

export function portalFeatureForPath(path: string): string | null {
  const prefix = EMPLOYER_ROUTE_PREFIXES.find((prefix) => path === prefix || path.startsWith(`${prefix}/`))
  return prefix?.slice(1).replaceAll("-", "_") ?? null
}
