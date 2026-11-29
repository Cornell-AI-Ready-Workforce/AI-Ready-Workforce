// Joins eight scene bodies into one film: a push transition between scenes, the
// corner label and the style. The result is a standalone SVG document.
import { H, L, T, W, anim, c, rules } from "./clock.mjs"
import { baseCss } from "./css.mjs"

// A scene waits to the right of the frame, slides in, plays, and leaves to the left.
function slide(k) {
  const at = (x) => `transform:translateX(${x}px)`
  const s0 = k * L
  const e = s0 + L
  const f =
    k === 0
      ? [[0, at(0)], [L - 1, at(0)], [L, at(-W)], [L + 0.05, at(W)], [T - 1, at(W)], [T, at(0)]]
      : [[0, at(W)], [s0 - 1, at(W)], [s0, at(0)], [e - 1, at(0)], [e, at(-W)], ...(e + 0.05 < T ? [[e + 0.05, at(W)]] : [])]
  return anim(`wf-scene${k}`, f, "cubic-bezier(.65,0,.35,1)")
}

// A class for a column of label items 24 px apart: it shows one item per scene.
export function labelTrack(count) {
  const at = (k) => `transform:translateY(${-k * 24}px)`
  const frames = [[0, at(0)]]
  for (let k = 1; k < count; k++) frames.push([k * L - 0.53, at(k - 1)], [k * L - 0.5, at(k)])
  frames.push([T - 0.53, at(count - 1)], [T - 0.5, at(0)])
  return anim("wf-days", frames)
}

// `label` runs after the scenes, so its tracks join the same rule list.
export function assemble(bodies, label) {
  const scenes = bodies.map((body, k) => `<g class="${slide(k)}" clip-path="url(#wf-frame)">${body}</g>`).join("\n")
  const corner = label()
  const css = `${baseCss}
${rules.join("\n")}
.wf-paused .wf *{animation-play-state:paused}
@media (prefers-reduced-motion:reduce){.wf *{animation:none!important}}`
  return `<svg xmlns="http://www.w3.org/2000/svg" class="wf" viewBox="0 0 ${W} ${H}" aria-hidden="true" focusable="false">
<style>
${css}
</style>
<defs><clipPath id="wf-frame"><rect width="${W}" height="${H}"/></clipPath></defs>
<rect width="${W}" height="${H}" fill="${c.canvas}"/>
${scenes}
${corner}
</svg>
`
}

// A corner label without text: the time of day of each scene. The sun climbs and
// falls on an arc from hour 6 to hour 18; a moon stands for the night.
export const dayDial = (hours) => () => {
  const mark = (hour, i) => {
    const y = 34 + i * 24
    const horizon = `<line x1="24" y1="${y}" x2="50" y2="${y}" stroke="${c.muted}" stroke-width="1.4" stroke-linecap="round"/>`
    if (hour < 6 || hour > 18)
      return `${horizon}<path d="M39.5,${y - 13.5}a5.2,5.2 0 1 0 4.6,7.6a4.2,4.2 0 0 1 -4.6,-7.6z" fill="${c.body}"/><circle cx="30" cy="${y - 11}" r=".9" fill="${c.body}"/><circle cx="33.5" cy="${y - 5}" r=".7" fill="${c.body}"/>`
    const a = ((hour - 6) / 12) * Math.PI
    const x = Math.round((37 - 10 * Math.cos(a)) * 10) / 10
    const sy = Math.round((y - 2 - 9 * Math.sin(a)) * 10) / 10
    return `${horizon}<path d="M27,${y - 2}a10,9 0 0 1 20,0" fill="none" stroke="${c.line}" stroke-width="1" stroke-dasharray="1.5 2.5"/><circle cx="${x}" cy="${sy}" r="3.4" fill="${c.ochre}"/>`
  }
  return `<clipPath id="wf-day"><rect x="20" y="14" width="34" height="22"/></clipPath>
<rect x="14" y="12" width="46" height="26" rx="13" fill="${c.paper}" stroke="${c.line}" stroke-width="1"/>
<g clip-path="url(#wf-day)"><g class="${labelTrack(hours.length)}">${hours.map(mark).join("")}</g></g>`
}
