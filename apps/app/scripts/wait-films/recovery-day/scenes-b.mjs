// Recovery Day wait film, scenes 5 to 8: group work, lunch, one plan, and the close at dusk.
import { W, H, L, FY, WALL, c, cast, r, rng, R, setScene, sanim, show, pop, jump, lanyard, coat, person, chair, sitter, armAt, room, pendants, skyline, view, cloud, steam, sill, sun } from "../lib.mjs"
import { route, shown, handArm, heldNote, plate, rolled, pad, biteArm, parked, switchPlate, glows, tree, note, noteFills, bird } from "./kit.mjs"

const { N, A, B, C, M } = cast
const tx = (x) => `transform:translateX(${x}px)`
const star = (x, y) => `<path d="M${x},${y - 11}l4,11l11,1l-9,7l3,11l-9,-6l-9,6l3,-11l-9,-7l11,-1z" fill="${c.ochre}"/>`
const draw = (t, d = 0.6) => sanim("s", [[0, "stroke-dashoffset:1"], [t, "stroke-dashoffset:1"], [t + d, "stroke-dashoffset:0"]])

// ---- 5. 11:00 Small groups: a table and a board of notes ---------------------------
export function groups() {
  setScene(4)
  const win = view(36, 44, 236, 170, "#bfe0ec", `${cloud("wf-cloud-a", 74, 0.7)}${tree(84, 170, 0.85, -1)}${tree(176, 170, 1.05, -3)}`, [136])
  const q = rng(5)
  let board = ""
  for (const y of [128, 152, 176, 200]) for (let x = 394; x < 552; x += 22) if (q() > 0.3) board += note(x + r(q() * 3), y, noteFills[Math.floor(q() * 4)])
  const placed = [[389, 1.5], [551, 2.2], [415, 3.2], [525, 4], [441, 5], [499, 5.8], [467, 11.4]]
  board += placed.map(([x, t], i) => note(x, 232, noteFills[(i + 1) % 4], `class="${pop(t)}"`)).join("")
  const point = { arm: "point" }
  const handOver = handArm(M, 150, heldNote(c.claySoft), shown([[7, 8.4]]), -1)
  return `${room("#e8efe8", "#dcd7c8")}${win}${sill(36, 236, 170)}${pendants([170, 300])}
${R(384, 118, 186, 132, c.paper, `rx="3" stroke="${c.ink}" stroke-width="2.4"`)}${board}${R(380, 250, 194, 5, c.ink, 'rx="2"')}${R(394, 255, 4, 63, c.ink)}${R(556, 255, 4, 63, c.ink)}${R(382, 318, 28, 4, c.ink, 'rx="2"')}${R(544, 318, 28, 4, c.ink, 'rx="2"')}
${chair(90)}${chair(280, -1)}${sitter({ x: 90, who: A, mode: "slow" })}${sitter({ x: 280, dir: -1, who: M, mode: "slow", delay: -2, extra: handOver })}
${R(110, 272, 150, 7, c.ink, 'rx="2"')}${R(120, 279, 5, 43, c.ink)}${R(245, 279, 5, 43, c.ink)}${R(140, 266, 14, 6, c.ochreSoft, `stroke="${c.body}" stroke-width=".6"`)}${R(212, 266, 14, 6, c.claySoft, `stroke="${c.body}" stroke-width=".6"`)}${R(176, 262, 9, 10, c.paper, `rx="1.5" stroke="${c.ink}" stroke-width="1"`)}${steam(178, 258, 0.5)}
${route({ who: B }, [[0, 1.6, 584, 584, -1], [1.6, 2.8, 584, 584, -1, point], [2.8, 3.4, 584, 558, -1], [3.4, 4.6, 558, 558, -1, point], [4.6, 5.2, 558, 532, -1], [5.2, 6.4, 532, 532, -1, point], [6.4, L, 532, 532, -1]])}
${route({ who: N, extra: lanyard }, [
  [0, 1, 372], [1, 2, 372, 372, 1, point], [2, 2.6, 372, 398], [2.6, 3.8, 398, 398, 1, point], [3.8, 4.4, 398, 424], [4.4, 5.6, 424, 424, 1, point], [5.6, 6, 424],
  [6, 7.8, 424, 336, -1], [7.8, 8.4, 336, 336, -1], [8.4, 9.2, 336, 336, -1, { extra: lanyard + handArm(N, -110, heldNote(c.claySoft)) }],
  [9.2, 10.8, 336, 450, 1, { arm: "hold", inHand: pad(c.claySoft) }], [10.8, 12, 450, 450, 1, point], [12, L, 450],
])}`
}

// ---- 6. 13:00 Lunch on the terrace ---------------------------------------------------
export function lunch() {
  setScene(5)
  const flock = sanim("bd", [[0, tx(-40)], [L, tx(660)]])
  const ha = (x, delay) => `<g class="wf-ha" style="animation-delay:${delay}s" stroke="${c.clay}" stroke-width="2.4" stroke-linecap="round"><path d="M${x - 9},206l-4,-7M${x},203v-8M${x + 9},206l4,-7"/></g>`
  let rail = ""
  for (let x = 12; x < W; x += 24) rail += R(x, 249, 2.4, 48, c.ink, 'opacity=".75"')
  let planks = ""
  for (let y = 310; y < H; y += 11) planks += `<line x1="0" y1="${y}" x2="${W}" y2="${y}" stroke="#cdb894" stroke-width="1"/>`
  const canopy = [0, 1, 2, 3, 4, 5].map((i) => `<path d="M${r(330 + i * 30.7)},146q15.3,10 30.7,0z" fill="${i % 2 ? c.paper : c.clay}"/>`).join("")
  const food = `<g class="${pop(2.6)}"><ellipse cx="9" cy="-23" rx="2.4" ry="1.3" fill="${c.ochre}"/></g><g class="${pop(3.2)}"><ellipse cx="13" cy="-23" rx="2.2" ry="1.3" fill="${c.tealMid}"/></g>`
  const full = `<ellipse cx="9" cy="-23" rx="2.4" ry="1.3" fill="${c.ochre}"/><ellipse cx="13" cy="-23" rx="2.2" ry="1.3" fill="${c.tealMid}"/>`
  const plates = [0, 1, 2, 3].map((i) => `<g class="${i === 3 ? show(0, 1.9, 0.1) : ""}"><ellipse cx="180" cy="${259 - i * 2.4}" rx="11" ry="2.6" fill="${c.paper}" stroke="${c.body}" stroke-width="1"/></g>`).join("")
  const buffet = `${R(24, 262, 176, 6, c.ink, 'rx="2"')}${R(28, 268, 168, 40, c.paper)}${R(28, 296, 168, 5, c.ochre)}${R(34, 308, 4, 14, c.ink)}${R(186, 308, 4, 14, c.ink)}
<path d="M38,248h28a14,12 0 0 1 -28,0z" fill="${c.claySoft}" stroke="${c.body}" stroke-width="1"/>${steam(46, 244, 0.7)}${R(80, 252, 34, 10, c.box, `rx="3" stroke="${c.body}" stroke-width="1"`)}${[86, 96, 106].map((x) => `<ellipse cx="${x}" cy="251" rx="5" ry="3.4" fill="${c.ochre}"/>`).join("")}
<path d="M126,250h30a15,12 0 0 1 -30,0z" fill="${c.tealSoft}" stroke="${c.body}" stroke-width="1"/>${[132, 141, 150].map((x) => `<circle cx="${x}" cy="248" r="4" fill="${c.tealMid}"/>`).join("")}${plates}`
  return `${R(0, 0, W, WALL, "#bfe0ec")}${sun(530, 62)}${cloud("wf-cloud-a", 54, 0.8)}${cloud("wf-cloud-b", 92, 0.6)}<g class="${flock}">${bird("", 70, 1.4)}<g transform="translate(24,0)">${bird("", 86, 1.1)}</g></g>
<ellipse cx="120" cy="252" rx="230" ry="62" fill="#c3dccd"/><ellipse cx="470" cy="258" rx="260" ry="72" fill="#b2d1bf"/>${tree(66, 246, 1.3)}${tree(290, 246, 0.95, -2)}${tree(566, 246, 1.35, -4)}
${R(0, 244, W, 5, c.ink)}${rail}${R(0, WALL - 4, W, 4, c.ink)}${R(0, WALL, W, H - WALL, "#e2cfae")}${planks}
<path d="M330,146Q422,80 514,146z" fill="${c.clay}"/>${canopy}${R(420, 112, 3, 146, c.ink)}${buffet}
${R(380, 258, 84, 6, c.ink, 'rx="2"')}${R(419, 264, 6, 54, c.ink)}${R(404, 318, 36, 4, c.ink, 'rx="2"')}<ellipse cx="400" cy="256" rx="9" ry="2" fill="${c.paper}" stroke="${c.body}" stroke-width=".8"/>${R(438, 244, 7, 14, c.tealSoft, `rx="1.5" stroke="${c.body}" stroke-width="1"`)}
${person({ x: 372, who: B, arm: "hold", inHand: plate(full), extra: biteArm(B, -1.1) })}${person({ x: 500, dir: -1, who: M, arm: "hold", inHand: plate(full), extra: biteArm(M, -2.3) })}
${route({ who: N, extra: lanyard }, [
  [0, 1.6, -40, 116, 1, { step: 0.5 }],
  [1.6, 3.8, 116, 116, 1, { arm: "hold", inHand: `<g class="${show(1.9, L + 1, 0.1)}">${plate(food)}</g>` }],
  [3.8, 6.4, 116, 304, 1, { arm: "hold", inHand: plate(full), step: 0.54 }],
  [6.4, L, 304, 304, 1, { arm: "hold", inHand: plate(full), extra: `${lanyard}<g class="${show(8.4, L + 1, 0.2)}">${biteArm(N)}</g>` }],
])}
<g class="${show(8, L + 1, 0.3)}">${ha(372, -0.4)}${ha(500, -2)}${ha(304, -1.2)}</g>`
}

// ---- 7. 15:00 The notes become one plan ----------------------------------------------
export function plan() {
  setScene(6)
  const q = rng(27)
  const cols = [168, 280, 392, 504]
  const rows = [158, 182, 206]
  let notes = ""
  cols.forEach((x, i) =>
    rows.forEach((y, j) => {
      const sx = Math.max(136, Math.min(552, x + (q() - 0.5) * 130))
      const sy = Math.max(150, Math.min(222, y + (q() - 0.5) * 70))
      const from = `transform:translate(${r(sx - x)}px,${r(sy - y)}px) rotate(${r((q() - 0.5) * 28)}deg)`
      const t = 1.96 + i * 1.98 + j * 0.25
      const cls = sanim("n", [[0, from], [t, from], [t + 0.9, "transform:translate(0px,0px) rotate(0deg)"]], "ease-in-out")
      notes += note(x, y, noteFills[(i + j) % 4], `class="${cls}" style="transform-box:fill-box;transform-origin:50% 50%"`, 22, 16)
    }),
  )
  const arrows = [0, 1, 2].map((i) => `<path class="${draw(9.2 + i * 0.6)}" pathLength="1" style="stroke-dasharray:1" d="M${cols[i] + 28},190H${cols[i + 1] - 6}m-6,-5l6,5l-6,5" fill="none" stroke="${c.teal}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>`).join("")
  const frame = `<path class="${draw(11, 1.2)}" pathLength="1" style="stroke-dasharray:1" d="M166,150H528a10,10 0 0 1 10,10V220a10,10 0 0 1 -10,10H166a10,10 0 0 1 -10,-10V160a10,10 0 0 1 10,-10z" fill="none" stroke="${c.clay}" stroke-width="2.4"/>`
  const pins = [[136, 152], [574, 152], [136, 256], [574, 256]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="3" fill="${c.clay}"/>`).join("")
  const cup = `<rect x="9" y="-25" width="4.4" height="5.4" rx=".8" fill="${c.paper}" stroke="${c.ink}" stroke-width=".5"/>`
  return `${room("#f4e6cf", "#e6d6b6")}${view(20, 50, 110, 200, "#f6d9a8", `<circle cx="70" cy="152" r="16" fill="#ffd27a"/>${skyline(20, 110, 200, 9, "#d6b48c")}`)}${sill(20, 110, 200)}
${R(130, 146, 450, 116, c.paper, `stroke="${c.line}" stroke-width="1.4"`)}${pins}${notes}${arrows}${frame}<g class="${pop(12.2)}">${star(548, 152)}</g>
<path d="M110,60L330,${FY}H190L110,200z" fill="#fff4dc" opacity=".45"/>
${person({ x: 48, who: A, arm: "hold", inHand: cup })}${steam(78, 254, 0.5)}
${person({ x: 586, dir: -1, who: C, extra: `<g class="${show(11.4, L + 1, 0.2)}">${armAt(C, -125)}</g>` })}
${route({ who: N, extra: lanyard }, [[0, 1.6, 120, 120, 1], [1.6, 8.8, 120, 520, 1, { arm: "point", step: 0.6 }], [8.8, L, 520, 520, -1, { arm: "point" }]])}`
}

// ---- 8. 18:00 The close at dusk: people leave, the plan is rolled up ----------------
export function close() {
  setScene(7)
  const darken = sanim("k", [[0, "opacity:0"], [L, "opacity:.45"]])
  const stars = [[58, 58], [108, 50], [204, 64], [160, 74]].map(([x, y], i) => `<circle class="wf-twinkle" style="animation-delay:${-i * 0.4}s" cx="${x}" cy="${y}" r="1.4" fill="#fff"/>`).join("")
  const lit = [[46, 180], [92, 176], [150, 182], [196, 178]].map(([x, y], i) => `<rect class="wf-twinkle" style="animation-delay:${-i * 0.5}s" x="${x}" y="${y}" width="4" height="5" fill="${c.ochreSoft}"/>`).join("")
  const dusk = `${R(30, 44, 200, 48, "#8f8fb3")}${R(30, 92, 200, 48, "#c99aa8")}${R(30, 140, 200, 50, "#f0b48a")}<circle cx="170" cy="160" r="18" fill="#f7c46c"/>${skyline(30, 230, 222, 23, "#6f6a7d")}${lit}${stars}<rect class="${darken}" x="30" y="44" width="200" height="146" fill="#2f3358"/>`
  const mini = [266, 318, 370, 422].map((x, i) => [156, 176, 196].map((y, j) => R(x, y, 14, 11, noteFills[(i + j) % 4], `stroke="${c.body}" stroke-width=".5"`)).join("") + (i < 3 ? `<path d="M${x + 18},181.5h28" stroke="${c.teal}" stroke-width="1.8"/>` : "")).join("")
  const shrink = sanim("r", [[0, "transform:scaleX(1)"], [7, "transform:scaleX(1)"], [9.4, "transform:scaleX(0)"]])
  const roll = sanim("rl", [[0, tx(470)], [7, tx(470)], [9.4, tx(250)]])
  const flip = jump("sw", [[0, 1], [11.6, 0]], (v) => `transform:translateY(${v ? -5 : 0}px)`)
  const out = sanim("dim", [[0, "opacity:0"], [11.6, "opacity:0"], [12.1, "opacity:1"]])
    const wave = { arm: "wave", step: 0.5 }
  return `${room("#e9dfd0")}${view(30, 44, 230, 190, "#8f8fb3", dusk, [130])}${sill(30, 230, 190)}${pendants([330, 470])}<g class="${show(0, 11.6, 0.3)}">${glows([330, 470])}</g>
<g class="${shrink}" style="transform-box:fill-box;transform-origin:0 50%">${R(250, 140, 220, 100, c.paper, `stroke="${c.line}" stroke-width="1.4"`)}${mini}${R(258, 148, 204, 64, "none", `rx="6" stroke="${c.clay}" stroke-width="1.4"`)}</g>
<g class="${roll}"><g class="${show(7, 9.8, 0.1)}">${R(-4, 138, 8, 104, c.paper, `rx="3" stroke="${c.muted}" stroke-width="1.2"`)}</g></g>
${switchPlate(492, 234, flip)}${R(516, 130, 72, 170, c.label)}${R(510, 124, 84, 8, c.ink)}${R(588, 132, 10, 168, c.line, `stroke="${c.muted}" stroke-width="1"`)}${parked(0, ["", "", ""])}
${route({ who: N, extra: lanyard }, [
  [0, 1, 340, 340, 1], [1, 5.4, 340, 340, 1, { arm: "wave" }], [5.4, 6.8, 340, 497, 1],
  [6.8, 7, 497, 497, -1, { arm: "hold" }], [7, 9.4, 497, 277, -1, { arm: "hold", step: 0.56 }],
  [9.4, 10, 277, 277, -1, { arm: "hold", inHand: `<g class="${show(9.8, L + 1, 0.1)}">${rolled}</g>` }],
  [10, 11.2, 277, 476, 1, { arm: "hold", inHand: rolled }], [11.2, 12, 476, 476, 1, { arm: "point" }], [12, 12.8, 476, 552, 1, { arm: "hold", inHand: rolled }],
])}
${route({ who: A, extra: coat }, [[0, 0.6, 260, 260, 1], [0.6, 4, 260, 552, 1, wave]])}
${route({ who: B }, [[0, 1.6, 200, 200, 1], [1.6, 5.4, 200, 552, 1, wave]])}
${route({ who: C }, [[0, 2.6, 140, 140, 1], [2.6, 6.6, 140, 552, 1, wave]])}
<rect class="${out}" width="${W}" height="${H}" fill="rgba(30,36,64,.34)" pointer-events="none"/>`
}
