import type { ScenarioKey } from "@/components/tryout-library/content"

export type Crop = "wide" | "tile" | "tall"

/** Each picture's main subject, in view-box x; the tile and tall crops centre on it. */
const FOCUS: Record<ScenarioKey, number> = {
  "recovery-day": 400,
  "customer-faq": 398,
  "public-notice": 455,
  "customer-complaints": 451,
}

export function viewBox(key: ScenarioKey, crop: Crop): string {
  if (crop === "wide") return "0 0 800 500"
  if (crop === "tile") return `${FOCUS[key] - 330} 78 660 307`
  return `${FOCUS[key] - 190} 0 380 500`
}
