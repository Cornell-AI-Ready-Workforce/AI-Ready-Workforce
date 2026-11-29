// Rooms, views and small props for the wait films.
import { H, S, FY, W, WALL, c, cast, id, r, rng, R } from "./clock.mjs"

// ---- rooms and views ------------------------------------------------------------
export const room = (wall, floor = c.floor) => `${R(0, 0, W, H, wall)}${R(0, WALL, W, H - WALL, floor)}<line x1="0" y1="${WALL}" x2="${W}" y2="${WALL}" stroke="${c.muted}" stroke-width="1"/>`
export const pendants = (xs, len = 16) => xs.map((x) => `<line x1="${x}" y1="0" x2="${x}" y2="${len}" stroke="${c.ink}" stroke-width="1.6"/><path d="M${x - 11},${len + 11}a11,11 0 0 1 22,0z" fill="${c.ink}"/>`).join("")
export function skyline(x0, x1, base, seed, fill) {
  const q = rng(seed)
  let out = ""
  for (let x = x0; x < x1; x += 20 + q() * 14) out += R(r(x), r(base - 26 - q() * 56), r(15 + q() * 16), 90, fill)
  return out
}
export function flakes(x0, x1, y0, fall, n, minDur, maxDur, drift, seed = 7) {
  const q = rng(seed)
  let out = ""
  for (let i = 0; i < n; i++) {
    const dur = minDur + q() * (maxDur - minDur)
    out += `<circle class="wf-flake" cx="${r(x0 + q() * (x1 - x0))}" cy="${y0 - 4}" r="${r(1.2 + q())}" fill="#fff" style="animation-duration:${r(dur)}s;animation-delay:${r(-q() * dur)}s;--wf-drift:${r(drift * (0.6 + q() * 0.8))}px;--wf-fall:${fall}px"/>`
  }
  return out
}
// A framed view (window, glass wall): sky plus whatever is outside.
export function view(x0, y0, x1, y1, sky, inner, mullions = []) {
  const cid = id("clip")
  return `<clipPath id="${cid}"><rect x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}"/></clipPath><g clip-path="url(#${cid})">${R(x0, y0, x1 - x0, y1 - y0, sky)}${inner}</g>
<rect x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}" fill="none" stroke="${c.ink}" stroke-width="3.2"/>${mullions.map((x) => `<line x1="${x}" y1="${y0}" x2="${x}" y2="${y1}" stroke="${c.ink}" stroke-width="2"/>`).join("")}`
}
export const cloud = (cls, y, k = 1) => `<g class="${cls}" fill="#fff" opacity=".85"><ellipse cx="0" cy="${y}" rx="${26 * k}" ry="${9 * k}"/><ellipse cx="${18 * k}" cy="${y - 6 * k}" rx="${17 * k}" ry="${9 * k}"/><ellipse cx="${-17 * k}" cy="${y - 4 * k}" rx="${14 * k}" ry="${7 * k}"/></g>`
export const truck = (cls, y) => `<g class="${cls}"><g transform="translate(0,${y})"><rect x="0" y="-15" width="26" height="12" rx="1.5" fill="${c.teal}"/><path d="M27,-11h6l3.5,4v4h-9.5z" fill="${c.ink}"/><circle cx="7" cy="-2.5" r="2.8" fill="${c.ink}"/><circle cx="21" cy="-2.5" r="2.8" fill="${c.ink}"/><circle cx="32" cy="-2.5" r="2.8" fill="${c.ink}"/></g></g>`
export const plant = (x, y = FY - 6, s = S) => `<g transform="translate(${x},${y}) scale(${s})"><path d="M-5,-10h10l-1.5,10h-7z" fill="${c.clay}"/><g class="wf-sway" style="transform-origin:0px -10px">
<path d="M0,-10q-10,-6 -8,-18q7,6 8,18zM0,-10q10,-8 7,-20q-7,8 -7,20zM0,-10q-2,-12 1,-24q4,12 -1,24z" fill="${c.tealMid}"/><path d="M0,-10q-6,-3 -11,-9q8,1 11,9z" fill="${c.teal}"/></g></g>`
export const steam = (x, y, k = 1) => `<g fill="none" stroke="${c.muted}" stroke-width="${1.6 * k}" stroke-linecap="round"><path class="wf-steam" d="M${x},${y}q${4 * k},${-5 * k} 0,${-10 * k}t0,${-9 * k}"/><path class="wf-steam" style="animation-delay:-1.9s" d="M${x + 6 * k},${y}q${-4 * k},${-5 * k} 0,${-10 * k}t0,${-9 * k}"/></g>`
export function confetti(n, seed = 3) {
  const q = rng(seed)
  let out = ""
  for (let i = 0; i < n; i++) {
    const dur = 2 + q() * 1.6
    out += `<rect class="wf-confetti" x="${r(40 + q() * 530)}" y="-8" width="5" height="7" rx="1" fill="${[c.ochre, c.clay, c.tealMid, "#fff", c.ochreSoft][i % 5]}" style="animation-duration:${r(dur)}s;animation-delay:${r(-q() * dur)}s;--wf-drift:${r(-30 + q() * 60)}px"/>`
  }
  return out
}
export const sill = (x0, x1, y) => R(x0 - 6, y, x1 - x0 + 12, 5, c.ink, 'rx="1"')
export const sun = (x, y) => `<g transform="translate(${x},${y})"><g class="wf-rays">${Array.from({ length: 8 }, (_, i) => `<line x1="0" y1="-19" x2="0" y2="-25" transform="rotate(${i * 45})" stroke="#ffd766" stroke-width="2.4" stroke-linecap="round"/>`).join("")}</g><circle r="14" fill="#ffe08a"/></g>`
export const bubble = (x, y, inner, cls) => `<g class="${cls}"><g transform="translate(${x},${y})"><path d="M-22,-14a8,8 0 0 1 8,-8h28a8,8 0 0 1 8,8v12a8,8 0 0 1 -8,8h-18l-8,9l1,-9h-3a8,8 0 0 1 -8,-8z" fill="${c.paper}" stroke="${c.ink}" stroke-width="1.6"/>${inner}</g></g>`
export const dots = [-10, 0, 10].map((x, i) => `<circle class="wf-twinkle" style="animation-duration:.6s;animation-delay:${-i * 0.2}s" cx="${x}" cy="-8" r="2.6" fill="${c.ink}"/>`).join("")
export const boxInHand = `<rect x="3" y="-25" width="11" height="9" fill="${c.box}" stroke="${c.body}" stroke-width=".5"/><path d="M3,-21h11" stroke="${c.body}" stroke-width=".5"/>`
// A forklift that faces right, origin on the ground under its body; `load` sits on the forks.
export const forklift = (load = "") => `${R(-30, -30, 44, 22, c.clay, 'rx="4"')}<path d="M-22,-30v-26h26l6,26" fill="none" stroke="${c.ink}" stroke-width="3"/><circle cx="-8" cy="-40" r="6" fill="${cast.A.skin}"/>${R(18, -62, 4, 62, c.ink)}${R(22, -8, 26, 3, c.ink)}${load}<circle cx="-18" cy="-6" r="8" fill="${c.ink}"/><circle cx="8" cy="-6" r="7" fill="${c.ink}"/>`
