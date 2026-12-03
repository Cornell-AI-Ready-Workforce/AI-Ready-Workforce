// Shape checks shared by the operator BFF response parsers.

import type { OperatorTenantReadError } from "@/lib/aiw/types"

export type JsonRecord = Record<string, unknown>

export function isRecord(value: unknown): value is JsonRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

export function isInteger(value: unknown, minimum?: number, maximum?: number): value is number {
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    (minimum === undefined || value >= minimum) &&
    (maximum === undefined || value <= maximum)
  )
}

export function isDateTime(value: unknown): value is string {
  return typeof value === "string" && value !== "" && !Number.isNaN(Date.parse(value))
}

export function parseNullable<T>(value: unknown, parse: (candidate: unknown) => T | null): T | null | false {
  if (value === null) {
    return null
  }
  return parse(value) ?? false
}

export function parseReadError(value: unknown): OperatorTenantReadError | null {
  if (!isRecord(value) || typeof value.code !== "string" || typeof value.detail !== "string") {
    return null
  }
  return { code: value.code, detail: value.detail }
}
