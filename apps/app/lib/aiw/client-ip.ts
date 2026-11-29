import "server-only"

import { isIP } from "node:net"

export function forwardedClientIp(headers: {
  get(name: string): string | null
}): string | undefined {
  const forwardedFor = headers.get("x-forwarded-for")
  if (!forwardedFor) {
    return undefined
  }
  const lastHop = forwardedFor.split(",").at(-1)?.trim()
  return lastHop && isIP(lastHop) !== 0 ? lastHop : undefined
}
