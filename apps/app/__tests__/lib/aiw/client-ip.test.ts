import { describe, expect, it } from "vitest"

import { forwardedClientIp } from "@/lib/aiw/client-ip"

describe("forwardedClientIp", () => {
  it.each([
    ["IPv4", "203.0.113.9, 198.51.100.42", "198.51.100.42"],
    ["IPv6", "203.0.113.9, 2001:db8::42", "2001:db8::42"],
  ])("accepts a literal %s address from the last forwarded hop", (_kind, value, expected) => {
    expect(forwardedClientIp(new Headers({ "x-forwarded-for": value }))).toBe(expected)
  })

  it.each([
    ["hostname", "proxy.internal"],
    ["address with port", "198.51.100.42:443"],
    ["arbitrary text", "unknown client"],
  ])("rejects a last forwarded hop shaped as %s", (_kind, value) => {
    expect(forwardedClientIp(new Headers({ "x-forwarded-for": value }))).toBeUndefined()
  })
})
