import type {
  OperatorSpendByOrganization,
  OperatorSpendDaily,
  OperatorSpendMetric,
  OperatorSpendResponse,
} from "@/lib/aiw/types"
import { isInteger, isRecord, parseReadError } from "@/app/api/operator/_lib/validate"

function isMoney(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^(?:0|[1-9]\d{0,29})(?:\.\d{1,10})?$/.test(value)
  )
}

function isUtcDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false
  }
  const parsed = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(parsed.valueOf()) && parsed.toISOString().startsWith(value)
}

function isSpendMetric(value: unknown): value is OperatorSpendMetric {
  return (
    isRecord(value) &&
    isMoney(value.spend_usd) &&
    isInteger(value.input_tokens, 0) &&
    isInteger(value.output_tokens, 0) &&
    isInteger(value.calls, 0) &&
    isInteger(value.unpriced_calls, 0)
  )
}

function isSpendOrganization(value: unknown): value is OperatorSpendByOrganization {
  if (
    !isRecord(value) ||
    typeof value.organization_id !== "string" ||
    typeof value.slug !== "string" ||
    typeof value.name !== "string"
  ) {
    return false
  }
  return value.status === "available"
    ? isSpendMetric(value.metric) && value.error === null
    : value.status === "error" && value.metric === null && parseReadError(value.error) !== null
}

function isSpendDaily(value: unknown, categories: string[]): value is OperatorSpendDaily {
  if (
    !isRecord(value) ||
    !isUtcDate(value.date) ||
    !isSpendMetric(value.total) ||
    !isRecord(value.by_category)
  ) {
    return false
  }
  const byCategory = value.by_category
  return (
    Object.keys(byCategory).length === categories.length &&
    categories.every((category) => isSpendMetric(byCategory[category]))
  )
}

export function parseSpend(value: unknown): OperatorSpendResponse | null {
  if (
    !isRecord(value) ||
    !isRecord(value.period) ||
    !(value.period.days === 7 || value.period.days === 30 || value.period.days === 90) ||
    !isUtcDate(value.period.from_date) ||
    !isUtcDate(value.period.to_date) ||
    value.period.timezone !== "America/New_York" ||
    value.pricing_basis !== "list_price_estimate" ||
    !Array.isArray(value.categories) ||
    !value.categories.every((category) => typeof category === "string" && category.length > 0) ||
    !isRecord(value.total) ||
    !isInteger(value.total.missing_attribution_rejections, 0) ||
    !isSpendMetric(value.total) ||
    !Array.isArray(value.by_category) ||
    !Array.isArray(value.by_model) ||
    !Array.isArray(value.by_organization) ||
    !Array.isArray(value.daily)
  ) {
    return null
  }
  const categories: string[] = value.categories
  const uniqueCategories = new Set(categories)
  if (uniqueCategories.size !== categories.length) return null
  const knownCategories = ["assistant", "scoring", "feedback", "transcription", "generation"]
  const orderedCategories = [
    ...knownCategories.filter((category) => uniqueCategories.has(category)),
    ...categories.filter((category) => !knownCategories.includes(category)).sort(),
  ]
  if (
    categories.some((category, index) => category !== orderedCategories[index]) ||
    value.by_category.length !== categories.length ||
    !value.by_category.every((item) =>
      isRecord(item) &&
      typeof item.category === "string" &&
      uniqueCategories.has(item.category) &&
      isSpendMetric(item),
    ) ||
    new Set(value.by_category.map((item) => item.category)).size !== categories.length ||
    !value.by_model.every((item) =>
      isRecord(item) &&
      (item.model_id === null || typeof item.model_id === "string") &&
      isSpendMetric(item),
    ) ||
    !value.by_organization.every(isSpendOrganization) ||
    value.daily.length !== value.period.days
  ) {
    return null
  }
  const fromDate = Date.parse(`${value.period.from_date}T00:00:00Z`)
  if (
    !value.daily.every((day, index) =>
      isSpendDaily(day, categories) &&
      day.date === new Date(fromDate + index * 86_400_000).toISOString().slice(0, 10),
    ) ||
    value.daily[value.daily.length - 1].date !== value.period.to_date
  ) {
    return null
  }
  return value as OperatorSpendResponse
}
