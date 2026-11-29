// The people and the furniture they use, for the wait films.
import { FY, S, c, r } from "./clock.mjs"

const EDGE = `stroke="rgba(51,49,44,.28)" stroke-width=".6"`
// ---- people (drawn at 1x, facing right, origin between the feet) -----------------
const head = (p, look = "") =>
  `${p.tail ? `<circle cx="-5" cy="-30.6" r="2.3" fill="${p.hair}"/>` : ""}<circle cx="0" cy="-31.6" r="4.6" fill="${p.skin}"/><path d="M-4.6,-32a4.6,4.6 0 0 1 9.2,0z" fill="${p.hair}"/><g class="${look}"><circle cx="2.5" cy="-30.5" r=".6" fill="${c.ink}"/></g>`
export const lanyard = `<path d="M-2.6,-27l2.6,8.4l2.6,-8.4" fill="none" stroke="${c.ochre}" stroke-width=".8"/><rect x="-1.7" y="-19" width="3.4" height="4.4" rx=".5" fill="${c.paper}" stroke="${c.ink}" stroke-width=".4"/>`
export const hardHat = `<path d="M-5.3,-33.2a5.3,5.4 0 0 1 10.6,0z" fill="${c.ochre}"/><rect x="-5.6" y="-33.9" width="12.6" height="1.4" rx=".7" fill="${c.ochre}"/>`
export const vest = `<rect x="-5" y="-27" width="3.4" height="15" rx="1.6" fill="#f2c230"/><rect x="1.6" y="-27" width="3.4" height="15" rx="1.6" fill="#f2c230"/><rect x="-5" y="-19" width="10" height="1.6" fill="#fff" opacity=".85"/>`
export const coat = `<rect x="-5.6" y="-27.4" width="11.2" height="19" rx="4" fill="${c.clay}"/><rect x="-4.8" y="-27.8" width="9.6" height="3.2" rx="1.6" fill="${c.ochre}"/>`

export function person({ x, fy = FY, s = S, move = "", dir = 1, who, shirt = who.shirt, pants = c.ink, walking = false, step = 0.56, arm = "down", extra = "", inHand = "", top = "" }) {
  const sd = `style="animation-duration:${step}s"`
  const leg = (cls, lx) => `<rect ${walking ? `class="wf-leg ${cls}" ${sd}` : ""} x="${lx}" y="-13" width="3.3" height="13" rx="1.6" fill="${pants}"/>`
  const a = `<rect x="-1.6" y="-25" width="3.2" height="11" rx="1.6" fill="${shirt}" ${EDGE}/>`
  const turn = (deg, inner = a) => `<g transform="rotate(${deg} 0 -25)">${inner}</g>`
  const wag = (delay = 0) => `<g class="wf-wag" style="animation-delay:${delay}s">${a}</g>`
  const arms = {
    down: a + inHand,
    swing: `<g class="wf-swing" ${sd}>${a}${inHand}</g>`,
    hold: turn(-70) + inHand,
    point: turn(-118, `<g class="wf-wag" style="animation-duration:1.1s">${a}</g>`),
    back: turn(118, `<g class="wf-wag" style="animation-duration:1.1s">${a}</g>`),
    wave: a + turn(-150, wag()),
    cheer: turn(150, wag()) + turn(-150, wag(-0.21)),
  }[arm]
  return `<g transform="translate(${x},${fy})"><g class="${move}"><g transform="scale(${dir * s},${s})"><g class="${walking ? "wf-bob" : ""}" ${walking ? `style="animation-duration:${step / 2}s"` : ""}>
${leg("wf-leg-a", -3.7)}${leg("wf-leg-b", 0.4)}<rect x="-5" y="-27" width="10" height="15.5" rx="4" fill="${shirt}"/>${extra}${arms}${head(who)}${top}</g></g></g></g>`
}

export const chair = (x, dir = 1, fill = c.body) => `<g transform="translate(${x},${FY}) scale(${dir * S},${S})"><rect x="-10.5" y="-29" width="2.4" height="17" rx="1.2" fill="${fill}"/>
<rect x="-10.5" y="-13.4" width="15" height="2.4" rx="1.2" fill="${fill}"/><rect x="-3.6" y="-11" width="1.6" height="9" fill="${c.muted}"/><rect x="-9" y="-2" width="13" height="2" rx="1" fill="${c.muted}"/></g>`

// mode: new | slow | fast | rest | eat | cheer
export function sitter({ x, dir = 1, vis = "", who, pants = c.label, mode = "slow", extra = "", delay = 0, hand = "" }) {
  const lean = { new: -3, slow: 2, fast: 8, rest: 0, eat: 3, cheer: -4 }[mode]
  const up = `<rect x="-2.6" y="-25" width="3.2" height="11" rx="1.6" fill="${who.shirt}" ${EDGE}/>`
  const fore = (cls = "", st = "") => `<rect class="${cls}" style="${st}" x="-1" y="-26" width="13" height="3" rx="1.5" fill="${who.shirt}" ${EDGE}/>`
  const arms =
    mode === "cheer"
      ? `<g transform="rotate(158 -1 -25)"><g class="wf-wag2">${up}</g></g><g transform="rotate(-150 -1 -25)"><g class="wf-wag2" style="animation-delay:-.21s">${up}</g></g>`
      : mode === "eat"
        ? `<g class="wf-eat" style="animation-delay:${delay}s">${fore()}${hand}</g>`
        : mode === "rest"
          ? `<g transform="rotate(20 -1 -24.5)">${fore()}</g>`
          : `<g transform="rotate(20 -1 -24.5)">${fore("wf-type", `animation-duration:${{ new: 0.85, slow: 0.4, fast: 0.19 }[mode]}s`)}</g>`
  return `<g transform="translate(${x},${FY}) scale(${dir * S},${S})"><g class="${vis}">
<rect x="-5" y="-17.6" width="13.5" height="4.2" rx="2.1" fill="${pants}"/><rect x="5" y="-16.5" width="3.6" height="15.5" rx="1.8" fill="${pants}"/>
<g transform="rotate(${lean} -2 -14)"><rect x="-7" y="-30" width="10" height="16" rx="4" fill="${who.shirt}"/>${extra}${arms}
<g class="wf-nod" style="animation-duration:${mode === "fast" ? 2.9 : 5.3}s;animation-delay:${delay}s"><g transform="translate(-1.5,-3.4)">${head(who, mode === "new" ? "wf-look" : "")}</g></g></g></g></g>`
}
export const sitLanyard = `<path d="M-4.6,-30l2.6,8.4l2.6,-8.4" fill="none" stroke="${c.ochre}" stroke-width=".8"/><rect x="-3.7" y="-22" width="3.4" height="4.4" rx=".5" fill="${c.paper}" stroke="${c.ink}" stroke-width=".4"/>`

export function desk({ x, dir = 1, w = 47, lineDur = 5.3, items = "", screen = "" }) {
  const lines = [0, 1, 2]
    .map((i) => `<rect class="wf-ln" x="21.5" y="${-34.5 + i * 3}" width="${[11, 8, 12][i]}" height="1.2" fill="${c.teal}" style="animation-duration:${r(lineDur + i * 1.7)}s;animation-delay:${r(-i * 1.3)}s"/>`)
    .join("")
  return `<g transform="translate(${x},${FY}) scale(${dir * S},${S})">
<rect x="${w - 17}" y="-17" width="12" height="17" rx="1" fill="${c.line}"/><rect x="${w - 15}" y="-13" width="8" height="1" fill="${c.muted}"/><rect x="${w - 15}" y="-8" width="8" height="1" fill="${c.muted}"/>
<rect x="9" y="-17" width="1.6" height="17" fill="${c.ink}"/><rect x="8" y="-19" width="${w - 8}" height="2.2" rx="1" fill="${c.ink}"/>
<rect x="10" y="-20.3" width="9" height="1.3" rx=".6" fill="${c.muted}"/>
<rect x="27" y="-23.5" width="2" height="4.5" fill="${c.ink}"/><rect x="19" y="-38" width="18" height="15" rx="1.6" fill="${c.ink}"/>
<rect x="20.3" y="-36.7" width="15.4" height="12.4" rx=".8" fill="${c.tealSoft}"/>${lines}${screen}${items}</g>`
}
export const armAt = (who, deg) => `<g transform="rotate(${deg} 0 -25)"><g class="wf-wag"><rect x="-1.6" y="-25" width="3.2" height="11" rx="1.6" fill="${who.shirt}" stroke="rgba(51,49,44,.28)" stroke-width=".6"/></g></g>`
export const sitWave = (who, cls) => `<g class="${cls}"><g transform="rotate(150 -1 -25)"><g class="wf-wag2"><rect x="-2.6" y="-25" width="3.2" height="11" rx="1.6" fill="${who.shirt}"/></g></g></g>`
