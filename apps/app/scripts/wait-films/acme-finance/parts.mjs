// Drawings that only the Acme finance wait film uses: the trucks and their loads.
import { c, cast, r, R } from "../lib.mjs"

// Loops of this film. film.mjs adds them to the rule list after reset().
export const finCss = `.wf-fin-wheel{transform-box:fill-box;transform-origin:50% 50%;animation:wf-spin .7s linear infinite}
.wf-fin-road{animation:wf-fin-road .45s linear infinite}
.wf-fin-near{animation:wf-fin-near 1.9s linear infinite}
.wf-fin-mid{animation:wf-fin-mid 9s linear infinite}
.wf-fin-belt{animation:wf-fin-belt 2s linear infinite}
@keyframes wf-fin-road{to{transform:translateX(-80px)}}
@keyframes wf-fin-near{to{transform:translateX(-304px)}}
@keyframes wf-fin-mid{to{transform:translateX(-608px)}}
@keyframes wf-fin-belt{to{transform:translateX(120px)}}`

const EDGE = `stroke="${c.body}" stroke-width=".8"`

export function wheel(x, y, rad = 13, spin = true) {
  const hub = r(rad * 0.46)
  const spokes = `<circle r="${hub}" fill="${c.muted}"/><path d="M0,${-hub}v${hub * 2}M${-hub},0h${hub * 2}" stroke="${c.ink}" stroke-width="${r(rad / 8)}"/>`
  return `<g transform="translate(${x},${y})"><circle r="${rad}" fill="${c.ink}"/>${spin ? `<g class="wf-fin-wheel">${spokes}</g>` : spokes}</g>`
}

// A tractor and trailer that face right, 308 long. Origin: on the road, under the trailer's rear end.
export function bigTruck({ spin = true, lights = false } = {}) {
  const beam = lights ? `<path d="M306,-40l76,-16v44z" fill="#ffe08a" opacity=".4"/><circle cx="305" cy="-40" r="3.4" fill="#ffe08a"/>` : ""
  return `${beam}${R(0, -104, 220, 80, c.paper, `rx="3" stroke="${c.ink}" stroke-width="2"`)}${R(1, -62, 218, 12, c.teal)}${R(1, -46, 218, 3, c.tealMid)}
${R(8, -24, 204, 6, c.ink)}${R(214, -30, 16, 6, c.ink)}${R(229, -116, 5, 28, c.ink)}
<path d="M226,-24v-58a8,8 0 0 1 8,-8h28a6,6 0 0 1 5,3l12,27h13a8,8 0 0 1 8,8v28z" fill="${c.clay}"/>
<path d="M246,-82h15l10,22h-25z" fill="${c.tealSoft}"/><circle cx="254" cy="-67" r="5.5" fill="${cast.A.skin}"/>${R(300, -32, 8, 9, c.ink, 'rx="2"')}
${[30, 60, 240, 284].map((x) => wheel(x, -13, 13, spin)).join("")}`
}

// The box the film follows from the dock to the shop: plain, with one teal band.
export const heroBox = (w = 28, h = 24) => `${R(0, -h, w, h, c.box, EDGE)}${R(0, r(-h * 0.64), w, r(h * 0.28), c.teal)}`
export const crate = (x, y, w, h, fill = c.box) => R(x, y - h, w, h, fill, EDGE)

export function car(fill) {
  return `<path d="M0,-6v-8a6,6 0 0 1 6,-6h8l9,-13h26l11,13h4a6,6 0 0 1 6,6v8z" fill="${fill}"/><path d="M19,-21l6,-9h9v9zM37,-30h9l8,9h-17z" fill="${c.tealSoft}"/>${wheel(16, -5, 7)}${wheel(55, -5, 7)}`
}

// Person-local drawings (1x, the person faces right).
export const dolly = (loaded) => `<path d="M8,-2.4v-20.6" stroke="${c.ink}" stroke-width="1.1" stroke-linecap="round"/>${R(8, -3.2, 12, 1.5, c.ink, 'rx=".7"')}<circle cx="9.6" cy="-1.5" r="1.5" fill="${c.ink}"/>
${loaded ? `${R(9.6, -12.8, 10, 9.6, c.box, `stroke="${c.body}" stroke-width=".5"`)}${R(9.6, -9.4, 10, 2.8, c.teal)}${R(10.6, -19.8, 8, 7, c.ochreSoft, `stroke="${c.body}" stroke-width=".5"`)}` : ""}`
export const cap = `<path d="M-4.9,-33a4.9,4.7 0 0 1 9.8,0z" fill="${c.teal}"/><rect x="0" y="-33.7" width="8" height="1.4" rx=".7" fill="${c.teal}"/>`
export const apron = `<rect x="-4" y="-22.5" width="8" height="12" rx="1.5" fill="${c.paper}"/>`
export const bag = `<rect x="-3.6" y="-15.5" width="7.6" height="6.4" rx="1.2" fill="${c.label}"/>`
export const tablet = `<rect x="3" y="-25.5" width="9" height="7" rx="1" fill="${c.ink}"/><rect x="4" y="-24.5" width="7" height="5" fill="${c.tealSoft}"/>`
export const sheets = [0, 1, 2].map((i) => `<rect x="3" y="${-22 - i * 2.2}" width="10" height="1.9" rx=".5" fill="${[c.paper, c.tealSoft, c.paper][i]}" stroke="${c.body}" stroke-width=".4"/>`).join("")
export const check = `<path d="M-9,-9l6,6l12,-13" fill="none" stroke="${c.green}" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>`
