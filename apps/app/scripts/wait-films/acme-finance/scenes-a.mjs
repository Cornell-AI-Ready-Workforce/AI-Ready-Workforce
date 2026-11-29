// Acme finance wait film, scenes 1 to 4: one box goes from the dock to a shop.
import { W, H, L, c, cast, R, setScene, sanim, show, mover, pop, jump, hardHat, vest, person, armAt, pendants, cloud, plant, steam, sun, bubble, forklift } from "../lib.mjs"
import { apron, bigTruck, cap, car, check, crate, dolly, heroBox, tablet } from "./parts.mjs"

const { B, C } = cast
const at = (x) => `transform:translateX(${x}px)`

// ---- 1. Dawn: the box is loaded and the truck leaves the dock -------------------------
export function yard() {
  setScene(0)
  const dim = sanim("k", [[0, "opacity:.3"], [9, "opacity:0"]])
  const rise = sanim("u", [[0, "transform:translateY(48px)"], [11.5, "transform:translateY(0)"]])
  const lampOn = sanim("l", [[0, "opacity:1"], [7.4, "opacity:1"], [7.7, "opacity:0"]])
  const drive = sanim("t", [[0, at(0)], [5.4, at(0)], [6.6, at(22)], [8, at(118)], [10.6, at(480)]])
  const birds = [0, 1, 2].map((i) => `<path class="wf-bob" style="animation-duration:${0.3 + i * 0.07}s" d="M${i * 22},${i % 2 ? 12 : 0}q5,-6 9,0q4,-6 9,0" fill="none" stroke="${c.label}" stroke-width="1.6" stroke-linecap="round"/>`).join("")
  const carried = `<g class="${show(0, 3.5, 0.25)}"><g transform="translate(22,-8)">${heroBox()}</g></g>`
  return `<linearGradient id="wf-fin-dawn" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#c7d5e4"/><stop offset=".8" stop-color="#f8d7ad"/></linearGradient>
${R(0, 0, W, H, "url(#wf-fin-dawn)")}<g class="${rise}"><circle cx="452" cy="228" r="46" fill="#ffe7b0" opacity=".5"/><circle cx="452" cy="228" r="30" fill="#ffd27a"/></g>
<path d="M236,268q96,-52 190,-14t182,-20v70h-372z" fill="#b5c6b3"/><path d="M236,286q130,-30 250,-8t122,-12v40h-372z" fill="#98b09b"/>
<g transform="translate(0,84)"><g class="${mover([[0.5, 640, 1, 1], [11.5, 250, 1, 1]])}">${birds}</g></g>
${R(0, 300, W, 42, "#cfcabd")}${R(0, 300, W, 4, "#b9b2a3")}
<g transform="translate(456,312) scale(.62)">${bigTruck({ spin: false })}</g>
${R(0, 118, 236, 182, "#e3dccd")}${R(0, 108, 246, 12, c.ink, 'rx="2"')}${R(20, 150, 46, 34, "#ffe9a8", `stroke="${c.ink}" stroke-width="2"`)}<line x1="43" y1="150" x2="43" y2="184" stroke="${c.ink}" stroke-width="2"/>
${R(90, 168, 138, 132, c.ink, 'rx="3"')}${R(96, 174, 126, 126, "#f6e3b6")}${crate(102, 300, 30, 40)}${crate(136, 300, 26, 30, c.ochreSoft)}${crate(106, 260, 24, 26, c.claySoft)}${crate(168, 300, 30, 24)}${R(90, 162, 138, 12, c.body, 'rx="2"')}
<path d="M236,146h16" stroke="${c.ink}" stroke-width="3" stroke-linecap="round"/><g class="${lampOn}"><path d="M252,150l-34,150h76z" fill="#ffe08a" opacity=".28"/><circle cx="252" cy="150" r="6" fill="#ffe08a"/></g>
<g transform="translate(262,318)"><g class="${drive}"><g transform="scale(.8)">${bigTruck({ spin: false })}</g></g></g>
<g class="${show(4.4, 6.6)}">${steam(446, 222)}</g>
<g transform="translate(0,318)"><g class="${mover([[0, 100, 1, 1], [3.2, 208, 1, 1], [3.7, 208, 1, 1], [6, 132, 1, 1], [10.4, 132, 1, 1], [12.6, 44, 1, 1]])}">${forklift(carried)}</g></g>
<rect class="${dim}" width="${W}" height="${H}" fill="#3d4a6e" pointer-events="none"/>`
}

// ---- 2. Morning: on the highway ---------------------------------------------------------
export function highway() {
  setScene(1)
  const far = sanim("s", [[-1, at(0)], [L + 0.2, at(-150)]])
  const light = jump("l", [[0, c.clay], [8.3, c.green]], (v) => `fill:${v}`)
  const gantry = sanim("g", [[0, at(760)], [6.5, at(760)], [11.5, at(-200)]])
  const tree = (x, k) => `${R(x - 3, 232, 6, 32, "#8a6f52")}<circle cx="${x}" cy="${222 - k * 8}" r="${20 + k * 6}" fill="${k ? "#7fa58a" : "#6f9a80"}"/><circle cx="${x + 14}" cy="${232 - k * 4}" r="${13 + k * 3}" fill="#8fb39a"/>`
  const trees = [70, 250, 410, 540].map((x, i) => tree(x, i % 2)).join("")
  let dashes = ""
  for (let x = -80; x < 720; x += 80) dashes += R(x, 302, 40, 4, c.subtle)
  const post = (x) => `${R(x, 240, 5, 26, c.label)}<circle cx="${x + 2.5}" cy="246" r="2.6" fill="${c.clay}"/>`
  return `${R(0, 0, W, H, "#bfe0ec")}${sun(524, 62)}${cloud("wf-cloud-a", 54, 0.8)}${cloud("wf-cloud-b", 96, 0.6)}
<g class="${far}"><path d="M-20,240q110,-76 230,-20t240,-30t250,12t220,-22v100h-940z" fill="#b7cdb0"/></g>${R(0, 250, W, 20, "#a3bf9e")}
<g class="wf-fin-mid">${trees}<g transform="translate(608,0)">${trees}</g></g>
${R(0, 264, W, 78, "#77736b")}${R(0, 264, W, 3, c.subtle, 'opacity=".7"')}<g class="wf-fin-road">${dashes}</g>
<g class="${gantry}">${R(0, 92, 8, 174, c.ink)}${R(-8, 92, 82, 10, c.ink, 'rx="3"')}${R(8, 108, 58, 34, c.teal, 'rx="4"')}${R(16, 117, 30, 5, c.paper, 'rx="2"')}${R(16, 127, 42, 5, c.tealSoft, 'rx="2"')}<circle class="${light}" cx="37" cy="80" r="8" stroke="${c.ink}" stroke-width="2.4"/></g>
<g class="wf-fin-near">${[40, 344, 648, 952].map(post).join("")}</g>${R(0, 256, W, 4, c.muted)}
<g transform="translate(140,302)"><g class="wf-bob" style="animation-duration:.5s">${bigTruck()}</g></g>
<g transform="translate(0,334)"><g class="${mover([[1.2, -100, 1, 1], [7.2, 690, 1, 1]])}"><g transform="scale(1.25)">${car(c.ochre)}</g></g></g>`
}

// ---- 3. Late morning: the cross-dock scans the box -------------------------------------
export function crossdock() {
  setScene(2)
  const scan = jump("l", [[0, c.clay], [4.9, c.green], [6.6, c.clay]], (v) => `fill:${v}`)
  const door = (x, open) =>
    `${R(x, 92, 116, 156, c.ink, 'rx="3"')}${open ? `${R(x + 6, 98, 104, 150, "#f6f3ea")}${R(x + 6, 158, 104, 14, c.teal)}${R(x + 6, 176, 104, 3, c.tealMid)}${crate(x + 14, 248, 30, 34)}${crate(x + 50, 248, 26, 26, c.ochreSoft)}` : `${R(x + 6, 98, 104, 150, "#c9cfd3")}${[128, 158, 188, 218].map((y) => R(x + 6, y, 104, 2, "#aab3b8")).join("")}`}
<circle ${open ? 'class="wf-blink"' : ""} cx="${x + 58}" cy="78" r="5" fill="${open ? c.green : c.muted}"/>`
  let belt = ""
  for (let x = -120; x < 760; x += 120) belt += crate(x, 268, 26, 22) + crate(x + 60, 268, 20, 16, c.ochreSoft)
  let legs = ""
  for (let x = 20; x < W; x += 80) legs += R(x, 276, 4, 24, c.body)
  const load = `${crate(24, -8, 22, 20, c.claySoft)}${crate(26, -28, 18, 14, c.ochreSoft)}`
  return `${R(0, 0, W, H, "#e6ebee")}${R(0, 290, W, 52, "#d5d2c8")}${pendants([110, 304, 498], 10)}
${door(30, false)}${door(176, true)}${door(322, false)}${door(468, false)}
<g transform="translate(0,292)"><g class="${mover([[1.5, 700, -1, 1], [9.5, -90, -1, 1]])}">${forklift(load)}</g></g>
${legs}${R(0, 268, W, 8, c.ink)}<g class="wf-fin-belt">${belt}</g>
<g transform="translate(0,268)"><g class="${sanim("h", [[0, at(-30)], [L + 0.2, at(-30 + 60 * (L + 0.2))]])}">${heroBox()}</g></g>
${R(266, 192, 6, 76, c.ink)}${R(322, 192, 6, 76, c.ink)}${R(258, 184, 78, 11, c.ink, 'rx="4"')}<circle class="${scan}" cx="297" cy="172" r="8" stroke="${c.ink}" stroke-width="2.4"/>
<rect class="${show(4.7, 5.9, 0.1)}" x="276" y="200" width="42" height="2.4" fill="${c.clay}"/>
${R(0, 300, W, 42, "#cfcabd")}${R(0, 300, W, 4, "#f2c230")}
${person({ x: 452, dir: -1, who: C, arm: "hold", inHand: tablet, extra: `${vest}<g class="${show(6.2, 9.4)}">${armAt(C, 150)}</g>`, top: hardHat })}
${bubble(388, 150, check, pop(5.4))}`
}

// ---- 4. Midday: the box reaches the shop --------------------------------------------------
export function delivery() {
  setScene(3)
  const win = (x, y, w = 26, h = 30) => R(x, y, w, h, c.tealSoft, `stroke="${c.ink}" stroke-width="1.6"`)
  const awning = [0, 1, 2, 3, 4, 5, 6].map((i) => `<path d="M${312 + i * 24},150h24v16a12,8 0 0 1 -24,0z" fill="${i % 2 ? c.paper : c.clay}"/>`).join("")
  const driver = { who: B, top: cap }
  return `${R(0, 0, W, H, "#cfe6ee")}${cloud("wf-cloud-a", 44, 0.7)}${cloud("wf-cloud-b", 78, 0.5)}
${R(120, 64, 182, 236, "#ecd9c2")}${[140, 190, 240].map((x) => win(x, 86) + win(x, 138) + win(x, 190)).join("")}${R(120, 56, 182, 10, c.label)}
${R(490, 42, 118, 258, "#d6e1da")}${[504, 548].map((x) => win(x, 64) + win(x, 116) + win(x, 168) + win(x, 220)).join("")}${R(490, 34, 118, 10, c.label)}
${R(300, 96, 190, 204, "#f5ecdb")}${R(300, 88, 190, 10, c.ink)}${R(322, 110, 146, 26, c.teal, 'rx="5"')}${R(338, 119, 54, 8, c.paper, 'rx="3"')}<circle class="wf-twinkle" cx="448" cy="123" r="5" fill="${c.ochre}"/>
${R(312, 144, 168, 8, c.ink, 'rx="2"')}${awning}
${R(320, 186, 74, 86, c.tealSoft, `stroke="${c.ink}" stroke-width="2.4"`)}${crate(328, 270, 20, 20, c.ochreSoft)}${crate(352, 270, 16, 30, c.claySoft)}${crate(372, 270, 16, 14)}
${R(408, 184, 58, 116, c.ink, 'rx="2"')}${R(413, 189, 48, 111, "#5b5448")}
${R(0, 300, W, 42, "#d9d5c8")}${R(0, 300, W, 4, c.muted)}${plant(498, 316, 2.2)}
<g transform="translate(250,320) scale(-.8,.8)">${bigTruck({ spin: false })}</g>
${person({ x: 446, fy: 318, dir: -1, who: cast.R, arm: "wave", extra: apron, move: show(3.4, 6.3) })}${person({ x: 446, fy: 318, dir: -1, who: cast.R, extra: apron, move: show(6.2) })}
<g class="${show(4.6)}"><g transform="translate(404,322)">${heroBox(27, 25)}</g>${crate(408, 297, 20, 17, c.ochreSoft)}</g>
${person({ x: 0, ...driver, walking: true, arm: "hold", extra: dolly(true), move: mover([[0.5, 262, 1, 0], [0.8, 262, 1, 1], [4.4, 376, 1, 1], [4.6, 376, 1, 0]]) })}
${person({ x: 376, ...driver, extra: dolly(false), move: show(4.5, 8.6) })}
${person({ x: 0, ...driver, walking: true, arm: "hold", extra: dolly(false), move: mover([[8.3, 376, -1, 0], [8.6, 376, -1, 1], [12.3, 262, -1, 1], [12.5, 262, -1, 0]]) })}
${bubble(470, 190, check, pop(7))}`
}
