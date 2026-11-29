// Acme finance wait film: one day of freight, from the dock at dawn to the bridge at night.
import { reset, rules } from "../clock.mjs"
import { assemble, dayDial } from "../film.mjs"
import { finCss } from "./parts.mjs"
import { crossdock, delivery, highway, yard } from "./scenes-a.mjs"
import { call, dusk, finance, night } from "./scenes-b.mjs"

export function build() {
  reset()
  rules.push(finCss)
  return assemble([yard(), highway(), crossdock(), delivery(), finance(), call(), dusk(), night()], dayDial([6, 9, 11, 13, 15, 17, 19, 22]))
}
