// Recovery Day wait film: the one-day working session the coordinator planned,
// from the empty room at dawn to the close at dusk, in eight scenes.
import { reset, rules } from "../clock.mjs"
import { assemble, dayDial } from "../film.mjs"
import { rdCss } from "./kit.mjs"
import { delivery, setUp, talk, welcome } from "./scenes-a.mjs"
import { close, groups, lunch, plan } from "./scenes-b.mjs"

const HOURS = [7, 8, 9, 10, 11, 13, 15, 18]

export function build() {
  reset()
  rules.push(rdCss)
  return assemble([setUp(), delivery(), welcome(), talk(), groups(), lunch(), plan(), close()], dayDial(HOURS))
}
