import "server-only"

import type { ReactNode } from "react"

import type { ScenarioKey } from "@/components/tryout-library/content"
import { dawn } from "./dawn"
import { dusk } from "./dusk"
import { night } from "./night"
import { noon } from "./noon"

export type SceneArt = { bodies: Record<ScenarioKey, ReactNode>; wedge: ReactNode }

/** Draws every picture once, on the server; the page reuses each body for the card and the sheet. */
export function sceneArt(): SceneArt {
  const recovery = dawn()
  return {
    bodies: {
      "recovery-day": recovery.body,
      "customer-faq": noon(),
      "public-notice": dusk(),
      "customer-complaints": night(),
    },
    wedge: recovery.wedge,
  }
}
