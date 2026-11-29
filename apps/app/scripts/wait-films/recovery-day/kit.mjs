// Recovery Day wait film: walks, held things and props that only this film uses.
import { FY, L, S, c, R, id, r, sanim, show, mover, person } from "../lib.mjs"

// Film-only loops. `build` adds them after `reset()`.
export const rdCss = `.wf-rd-bite{transform-origin:0 -25px;animation:wf-rd-bite 3.4s ease-in-out infinite}
@keyframes wf-rd-bite{0%,40%,100%{transform:rotate(0)}55%,75%{transform:rotate(-62deg)}}
.wf-rd-flap{transform-box:fill-box;transform-origin:50% 100%;animation:wf-rd-flap .45s ease-in-out infinite alternate}
@keyframes wf-rd-flap{from{transform:scaleY(1)}to{transform:scaleY(-.5)}}`

// One figure's path through a scene. Each leg is [from, to, x0, x1, facing, more]:
// x1 equal to x0 is a stand, any other x1 is a walk. Legs cross-fade where they meet.
export function route(base, legs) {
  return legs
    .map(([a, b, x0, x1 = x0, f = 1, more = {}]) => {
      const end = b >= L
      if (x1 === x0) return person({ ...base, ...more, x: x0, dir: f, move: show(a, end ? L + 1 : b, 0.25) })
      const pts = a > 0 ? [[a - 0.25, x0, f, 0]] : []
      pts.push([a, x0, f, 1], [b, x1, f, 1])
      if (!end) pts.push([b + 0.25, x1, f, 0])
      return person({ step: 0.5, arm: "swing", ...base, ...more, walking: true, x: 0, move: mover(pts) })
    })
    .join("")
}

// Visible only inside the given [from, to] windows.
export const shown = (pairs, fade = 0.15) =>
  sanim("w", [[0, "opacity:0"], ...pairs.flatMap(([a, b]) => [[a - fade, "opacity:0"], [a, "opacity:1"], [b - fade, "opacity:1"], [b, "opacity:0"]])])

// An extra arm turned to `deg` that holds a thing upright at the hand (0,-14).
// ox = -1 fits a sitter's shoulder.
export const handArm = (who, deg, thing = "", cls = "", ox = 0) =>
  `<g class="${cls}"><g transform="rotate(${deg} ${ox} -25)"><rect x="${ox - 1.6}" y="-25" width="3.2" height="11" rx="1.6" fill="${who.shirt}" stroke="rgba(51,49,44,.28)" stroke-width=".6"/><g transform="translate(${ox},0) rotate(${-deg} 0 -14)">${thing}</g></g></g>`

// Things held at the hand point (0,-14) of handArm.
export const heldBadge = `<path d="M-1.4,-14.4l1.4,3l1.4,-3" fill="none" stroke="${c.ochre}" stroke-width=".7"/><rect x="-1.7" y="-11.6" width="3.4" height="4.4" rx=".5" fill="${c.paper}" stroke="${c.ink}" stroke-width=".4"/>`
export const heldNote = (fill) => `<rect x="-3" y="-19" width="6" height="5" fill="${fill}" stroke="${c.body}" stroke-width=".3"/>`

// Things held in the "hold" hand of person() (hand near 10,-21).
export const remote = `<rect x="8.5" y="-23" width="6.5" height="2.6" rx=".9" fill="${c.ink}"/><circle cx="14" cy="-21.7" r=".5" fill="${c.clay}"/>`
export const urnBox = `<rect x="3" y="-28" width="11" height="11" fill="${c.box}" stroke="${c.body}" stroke-width=".5"/><path d="M5.5,-28v-2h6v2" fill="none" stroke="${c.body}" stroke-width=".6"/><rect x="5" y="-25" width="7" height="3" fill="${c.paper}" opacity=".7"/>`
export const tray = `<rect x="2" y="-22" width="14" height="1.6" rx=".8" fill="${c.ink}"/>${[5, 9, 13].map((x) => `<ellipse cx="${x}" cy="-23.4" rx="1.8" ry="1.3" fill="${c.ochre}"/>`).join("")}`
export const plate = (food = "") => `<ellipse cx="11" cy="-21.6" rx="5" ry="1.2" fill="${c.paper}" stroke="${c.body}" stroke-width=".4"/>${food}`
export const rolled = `<rect x="-2" y="-24" width="26" height="3.6" rx="1.8" fill="${c.paper}" stroke="${c.muted}" stroke-width=".5"/>`
export const pad = (fill) => `<rect x="8.5" y="-25" width="5" height="4.4" fill="${fill}" stroke="${c.body}" stroke-width=".3"/>`

// A standing arm that lifts a fork to the mouth.
export const biteArm = (who, delay = 0) =>
  `<g transform="rotate(-70 0 -25)"><g class="wf-rd-bite" style="animation-delay:${delay}s"><rect x="-1.6" y="-25" width="3.2" height="11" rx="1.6" fill="${who.shirt}" stroke="rgba(51,49,44,.28)" stroke-width=".6"/><rect x="-.5" y="-14.5" width="1" height="4.6" fill="${c.ink}"/></g></g>`

// A folding-chair cart pushed in front of a person (person units). One class per chair.
export const cart = (chairs) => `<path d="M7,-3.4v-16" stroke="${c.ink}" stroke-width="1" stroke-linecap="round"/><rect x="7" y="-4.4" width="21" height="1.8" rx=".8" fill="${c.ink}"/><circle cx="11" cy="-1.5" r="1.5" fill="${c.ink}"/><circle cx="25" cy="-1.5" r="1.5" fill="${c.ink}"/>
${chairs.map((cls, i) => `<g class="${cls}"><rect x="${10 + i * 5.4}" y="-22" width="3" height="17.6" rx="1.2" fill="${c.body}"/><rect x="${9.4 + i * 5.4}" y="-15" width="4.2" height="1.4" rx=".6" fill="${c.muted}"/></g>`).join("")}`
export const parked = (x, chairs, cls = "") => `<g class="${cls}"><g transform="translate(${x},${FY}) scale(${S})">${cart(chairs)}</g></g>`

// Light switch on the wall; `flip` moves the lever.
export const switchPlate = (x, y, flip) => `${R(x, y, 12, 18, c.paper, `rx="2" stroke="${c.ink}" stroke-width="1.4"`)}<rect class="${flip}" x="${x + 3.5}" y="${y + 9}" width="5" height="5" rx="1" fill="${c.ink}"/>`
export const glows = (xs) => xs.map((x) => `<circle cx="${x}" cy="30" r="24" fill="${c.ochreSoft}" opacity=".5"/>`).join("")

export const tree = (x, y, k = 1, delay = 0) =>
  `<g transform="translate(${x},${y}) scale(${k})">${R(-3, -42, 6, 42, c.body)}<g class="wf-sway" style="transform-origin:0px -42px;animation-delay:${delay}s"><ellipse cx="0" cy="-66" rx="26" ry="29" fill="${c.tealMid}"/><ellipse cx="-9" cy="-56" rx="15" ry="13" fill="${c.teal}" opacity=".45"/></g></g>`

// A sticky note with a plain bar for writing.
export const note = (x, y, fill, more = "", w = 16, h = 12) => `<g ${more}>${R(x, y, w, h, fill, `stroke="${c.body}" stroke-width=".6"`)}${R(x + 3, y + h * 0.4, w - 6, 1.6, c.muted)}</g>`
export const noteFills = [c.ochreSoft, c.claySoft, c.tealSoft, c.paper]

// A picture for a screen: hills and a road to a flag.
export function roadPic(x, y, w, h) {
  const cid = id("clip")
  const fx = r(x + w * 0.7)
  const fy = r(y + h * 0.42)
  return `<clipPath id="${cid}"><rect x="${x}" y="${y}" width="${w}" height="${h}"/></clipPath><g clip-path="url(#${cid})">${R(x, y, w, h, "#eaf3ef")}
<ellipse cx="${r(x + w * 0.25)}" cy="${y + h}" rx="${r(w * 0.5)}" ry="${r(h * 0.45)}" fill="${c.tealSoft}"/><ellipse cx="${r(x + w * 0.82)}" cy="${y + h}" rx="${r(w * 0.42)}" ry="${r(h * 0.6)}" fill="#b5d3cb"/>
<path d="M${r(x + w * 0.2)},${y + h}C${r(x + w * 0.55)},${r(y + h * 0.8)} ${r(x + w * 0.3)},${r(y + h * 0.6)} ${fx},${fy}" fill="none" stroke="${c.ochreSoft}" stroke-width="${r(w * 0.045)}" stroke-linecap="round"/>
<line x1="${fx}" y1="${fy}" x2="${fx}" y2="${r(fy - h * 0.32)}" stroke="${c.ink}" stroke-width="${r(w * 0.012)}"/><path d="M${fx},${r(fy - h * 0.32)}l${r(w * 0.09)},${r(h * 0.07)}l${r(-w * 0.09)},${r(h * 0.07)}z" fill="${c.clay}"/></g>`
}

// A small bird crossing the sky.
export const bird = (cls, y, k = 1) => `<g class="${cls}"><g transform="translate(0,${y}) scale(${k})"><path class="wf-rd-flap" d="M-8,0q4,-5 8,0q4,-5 8,0" fill="none" stroke="${c.ink}" stroke-width="1.6" stroke-linecap="round"/></g></g>`
