// Acme HR wait film: a new person's first 30 days, in eight scenes.
import { c, reset } from "../clock.mjs"
import { assemble, labelTrack } from "../film.mjs"
import { badge, entrance, meeting, setup } from "./scenes-a.mjs"
import { lunch, party, peak, tour } from "./scenes-b.mjs"

const DAYS = [1, 1, 2, 5, 9, 15, 22, 30]

const dayLabel = () => `<clipPath id="wf-day"><rect x="54" y="14" width="30" height="22"/></clipPath>
<rect x="14" y="12" width="72" height="26" rx="13" fill="${c.paper}" stroke="${c.line}" stroke-width="1"/>
<g class="wf-text"><text x="26" y="30">Day</text><g clip-path="url(#wf-day)"><g class="${labelTrack(DAYS.length)}">${DAYS.map((d, i) => `<text x="58" y="${30 + i * 24}">${d}</text>`).join("")}</g></g></g>`

export function build() {
  reset()
  return assemble([entrance(), badge(), setup(), meeting(), tour(), peak(), lunch(), party()], dayLabel)
}
