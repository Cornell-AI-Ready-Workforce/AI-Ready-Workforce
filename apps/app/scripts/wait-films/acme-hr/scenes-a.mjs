// Acme HR wait film, scenes 1 to 4: a new person's first 30 days at work.
import { W, H, WALL, c, cast, R, id, setScene, sanim, show, mover, pop, lanyard, coat, person, chair, sitter, sitLanyard, desk, armAt, sitWave, room, pendants, skyline, flakes, view, cloud, truck, plant, steam, sill, bubble, dots, boxInHand } from "../lib.mjs"

const { N, A, B, C, M } = cast

// ---- 1. Day 1: the entrance -------------------------------------------------------
export function entrance() {
  setScene(0)
  const slideDoor = (dx) => sanim("d", [[0, `transform:translateX(${dx}px)`], [2.3, `transform:translateX(${dx}px)`], [3.1, "transform:translateX(0)"]])
  const pane = (x, cls = "") => `<rect class="${cls}" x="${x}" y="70" width="42" height="${WALL - 70}" fill="rgba(255,255,255,.3)" stroke="${c.ink}" stroke-width="2"/>`
  const street = view(28, 64, 196, WALL, "#d9e8e4", `${cloud("wf-cloud-a", 96, 0.7)}${skyline(28, 196, 262, 11, "#93b0ac")}${R(28, 262, 168, 38, "#c9c4b6")}${truck("wf-truck", 286)}${flakes(20, 230, 64, 240, 18, 5, 9, -16)}`)
  const bag = `<rect x="-3.6" y="-15.5" width="7.6" height="6.4" rx="1.2" fill="${c.label}"/>`
  const arrive = { who: N, shirt: c.clay, extra: coat }
  return `${room(c.canvas)}${street}${pane(28)}${pane(154)}${pane(70, slideDoor(-40))}${pane(112, slideDoor(40))}${R(22, 58, 180, 8, c.ink)}${R(58, 302, 108, 7, c.clay, 'rx="3"')}
<circle cx="278" cy="118" r="24" fill="${c.paper}" stroke="${c.ink}" stroke-width="3"/><rect class="wf-spin" style="animation-duration:60s" x="276.8" y="100" width="2.4" height="18" fill="${c.ink}"/><line x1="278" y1="118" x2="289" y2="124" stroke="${c.ink}" stroke-width="3" stroke-linecap="round"/>
${R(424, 78, 150, 104, c.paper, `stroke="${c.ink}" stroke-width="2"`)}<circle cx="462" cy="122" r="22" fill="${c.claySoft}"/><path d="M430,176l40,-46l30,30l22,-18l46,34z" fill="${c.tealSoft}"/><circle cx="540" cy="104" r="9" fill="${c.ochre}"/>
${pendants([250, 380, 510])}${R(222, 262, 104, 34, c.tealMid, 'rx="8"')}${R(214, 284, 120, 22, c.teal, 'rx="8"')}${R(224, 306, 5, 16, c.ink)}${R(319, 306, 5, 16, c.ink)}${plant(374)}
${person({ x: 500, fy: 318, dir: -1, who: cast.R, extra: `<g class="${show(4, 8.2)}">${armAt(cast.R, -150)}</g><g class="${show(8.4, 12.4)}">${armAt(cast.R, 118)}</g>` })}
${R(408, 284, 176, 38, c.line)}${R(408, 306, 176, 6, c.tealMid)}${R(402, 278, 188, 7, c.ink, 'rx="2"')}${R(432, 254, 34, 22, c.ink, 'rx="3"')}${R(446, 276, 6, 3, c.ink)}
${person({ x: 0, ...arrive, walking: true, step: 0.66, arm: "swing", inHand: bag, move: mover([[0, 112, 1, 1], [0.5, 112, 1, 1], [5.3, 356, 1, 1], [5.6, 356, 1, 0]]) })}
${person({ x: 356, ...arrive, arm: "wave", move: show(5.5, 9.4) })}
${person({ x: 0, ...arrive, walking: true, step: 0.5, arm: "swing", inHand: bag, move: mover([[9.1, 356, 1, 0], [9.4, 356, 1, 1], [12.4, 670, 1, 1]]) })}`
}

// ---- 2. Day 1: the access card ---------------------------------------------------
export function badge() {
  setScene(1)
  const burst = sanim("f", [[0, "opacity:0"], [1.95, "opacity:0"], [2, "opacity:1"], [2.4, "opacity:0"], [3.25, "opacity:0"], [3.3, "opacity:1"], [3.7, "opacity:0"]])
  const wash = sanim("f", [[0, "opacity:0"], [1.95, "opacity:0"], [2, "opacity:.7"], [2.5, "opacity:0"], [3.25, "opacity:0"], [3.3, "opacity:.6"], [3.8, "opacity:0"]])
  const rise = sanim("c", [[0, "transform:translateY(26px)"], [4.4, "transform:translateY(26px)"], [5.8, "transform:translateY(0)"], [6, "transform:translateY(0)"], [6.05, "transform:translateY(26px)"]])
  const big = sanim("c", [[0, "transform:scale(0);opacity:1"], [5.9, "transform:scale(0);opacity:1"], [6.2, "transform:scale(1.1);opacity:1"], [6.35, "transform:scale(1);opacity:1"], [7, "transform:scale(1);opacity:1"], [7.5, "transform:translate(-282px,132px) scale(.08);opacity:0"]])
  const light = sanim("l", [[0, `fill:${c.clay}`], [9.8, `fill:${c.clay}`], [9.83, `fill:${c.green}`]])
  const gate = sanim("g", [[0, "transform:rotate(0deg)"], [9.9, "transform:rotate(0deg)"], [10.3, "transform:rotate(82deg)"]])
  const cid = id("clip")
  const face = `<circle cx="-36.5" cy="-2.6" r="4.4" fill="${N.hair}"/><circle cx="-32" cy="-4" r="9" fill="${N.skin}"/><path d="M-41,-5a9,9 0 0 1 18,0z" fill="${N.hair}"/><path d="M-48,26a16,15 0 0 1 32,0z" fill="${N.shirt}"/>`
  const lanyards = [0, 1, 2, 3].map((i) => `<g class="wf-swing2" style="animation-delay:${-i * 0.5}s"><line x1="${534 + i * 15}" y1="84" x2="${534 + i * 15}" y2="122" stroke="${[c.ochre, c.teal, c.clay, c.ochre][i]}" stroke-width="2"/>${R(528 + i * 15, 122, 12, 16, c.paper, `rx="2" stroke="${c.ink}" stroke-width="1"`)}</g>`).join("")
  return `${room("#f3ead9", "#e3d9c4")}${pendants([300, 460])}
${R(52, 70, 6, 252, c.ink)}${R(202, 70, 6, 252, c.ink)}${R(56, 76, 148, 224, c.tealSoft)}${R(48, 64, 164, 12, c.ink, 'rx="6"')}<path d="M114,330l32,-8M114,322l32,8" stroke="${c.clay}" stroke-width="3" stroke-linecap="round"/>
${R(520, 72, 76, 98, c.paper, `stroke="${c.ink}" stroke-width="2"`)}${R(526, 80, 64, 4, c.ink)}${lanyards}
${person({ x: 314, dir: -1, who: C, arm: "hold", extra: `<g class="${show(4, 6.6)}">${armAt(C, 150)}</g>` })}
<path d="M270,240l-18,82M270,240v82M270,240l18,82" stroke="${c.ink}" stroke-width="3" stroke-linecap="round"/>${R(252, 214, 36, 26, c.ink, 'rx="4"')}<circle cx="250" cy="227" r="8.5" fill="${c.ink}"/><circle cx="248" cy="227" r="4.4" fill="${c.tealMid}"/>${R(262, 203, 16, 11, c.body, 'rx="2"')}
<circle class="${burst}" cx="262" cy="204" r="30" fill="#fff"/>
${R(336, 240, 170, 82, c.line)}<line x1="421" y1="244" x2="421" y2="322" stroke="${c.muted}" stroke-width="1"/>${R(330, 234, 182, 7, c.ink, 'rx="2"')}
<clipPath id="${cid}"><rect x="386" y="150" width="52" height="40"/></clipPath><g clip-path="url(#${cid})"><g class="${rise}">${R(398, 164, 28, 22, c.paper, `rx="2" stroke="${c.ink}" stroke-width="1.2"`)}${R(402, 169, 8, 12, c.tealSoft)}${R(413, 170, 9, 2, c.muted)}${R(413, 175, 7, 2, c.muted)}</g></g>
${R(366, 190, 92, 44, c.ink, 'rx="5"')}${R(392, 188, 40, 4, "#000")}${R(380, 214, 50, 6, c.body, 'rx="2"')}<circle class="wf-blink" cx="446" cy="204" r="3" fill="${c.green}"/>
${person({ x: 130, who: N, move: show(0, 7.5) })}
<g transform="translate(412,104)"><g class="${big}">${R(-62, -40, 124, 80, c.paper, `rx="7" stroke="${c.ink}" stroke-width="1.6"`)}${R(-12, -35, 24, 5, c.line, 'rx="2.5"')}${R(-52, -24, 40, 50, c.tealSoft, 'rx="4"')}${face}${R(-4, -20, 52, 7, c.label, 'rx="2"')}${R(-4, -6, 40, 5, c.muted, 'rx="2"')}${R(-4, 5, 46, 5, c.muted, 'rx="2"')}${R(-4, 18, 20, 8, c.teal, 'rx="2"')}</g></g>
${person({ x: 0, who: N, walking: true, step: 0.5, arm: "swing", extra: lanyard, move: mover([[7.2, 130, 1, 0], [7.5, 130, 1, 1], [12.3, 670, 1, 1]]) })}
<g transform="translate(544,284)"><g class="${gate}">${R(-68, -3, 68, 6, c.clay, 'rx="3"')}</g></g>${R(540, 258, 30, 64, c.ink, 'rx="4"')}<circle class="${light}" cx="555" cy="249" r="7" stroke="${c.ink}" stroke-width="2"/>
<rect class="${wash}" width="${W}" height="${H}" fill="#fff" pointer-events="none"/>`
}

// ---- 3. Day 2: the desk is set up ------------------------------------------------
export function setup() {
  setScene(2)
  const win = view(300, 40, 584, 196, "#bfe0ec", `<circle cx="540" cy="78" r="15" fill="#fff0b8"/>${cloud("wf-cloud-a", 74, 0.8)}${cloud("wf-cloud-b", 112, 0.6)}${skyline(300, 584, 196, 5, "#93b0ac")}`, [394, 490])
  const items = `<g class="${show(3.4, 5.4, 0.2)}">${R(45, -30, 14, 11, c.box, `stroke="${c.body}" stroke-width=".5"`)}<path d="M45,-30l3,-3h14l-3,3z" fill="${c.ochreSoft}" stroke="${c.body}" stroke-width=".5"/></g>
<g class="${pop(5.5)}">${R(39.5, -23.5, 4.5, 4.5, c.ochre, 'rx=".8"')}</g>
<g class="${pop(6.4)}">${R(54, -23, 5, 4, c.clay, 'rx=".8"')}<path d="M56.5,-23q-7,-5 -5,-13q5,4 5,13zM56.5,-23q7,-6 5,-14q-5,5 -5,14zM56.5,-23q-1.5,-10 1,-18q3.5,9 -1,18z" fill="${c.tealMid}"/></g>
<g class="${pop(7.2)}"><rect x="45.5" y="-26" width="5.6" height="6.6" fill="${c.paper}" stroke="${c.ink}" stroke-width=".7"/><circle cx="47.6" cy="-23.4" r="1.1" fill="${c.clay}"/><circle cx="49.5" cy="-22.6" r="1" fill="${c.teal}"/></g>
<g class="${pop(8)}">${R(37.4, -36.5, 3.2, 3.2, c.ochreSoft, `stroke="${c.ochre}" stroke-width=".3"`)}</g><g class="${pop(8.6)}">${R(37.4, -32.4, 3.2, 3.2, c.claySoft, `stroke="${c.clay}" stroke-width=".3"`)}</g>`
  const dark = `<rect class="${show(0, 4.5)}" x="20.3" y="-36.7" width="15.4" height="12.4" rx=".8" fill="${c.ink}"/>`
  const spark = [[192, 214], [254, 212], [224, 204]].map(([x, y], i) => `<path class="wf-twinkle" style="animation-duration:.4s;animation-delay:${-i * 0.13}s" d="M${x},${y - 8}l2,6l6,2l-6,2l-2,6l-2,-6l-6,-2l6,-2z" fill="${c.ochre}"/>`).join("")
  return `${room(c.canvas)}${win}${sill(300, 584, 196)}${pendants([120, 250])}${R(40, 86, 70, 54, c.paper, `stroke="${c.ink}" stroke-width="2"`)}<circle cx="62" cy="110" r="12" fill="${c.claySoft}"/>${R(72, 104, 28, 26, c.tealSoft)}
${chair(540, -1)}${desk({ x: 540, dir: -1, lineDur: 6.7 })}${sitter({ x: 540, dir: -1, who: A, extra: sitWave(A, show(9.6, 12.6)) })}
${chair(150)}${desk({ x: 150, w: 62, items, screen: dark })}
${sitter({ x: 150, who: N, mode: "new", vis: show(0, 5.2), extra: sitLanyard })}${sitter({ x: 150, who: N, mode: "slow", vis: show(5.1), extra: sitLanyard })}
<g class="${show(4.4, 5.8, 0.2)}">${spark}</g>
${person({ x: 0, who: B, walking: true, step: 0.5, arm: "hold", inHand: boxInHand, move: mover([[0.3, 670, -1, 1], [3.3, 336, -1, 1], [3.5, 336, -1, 0]]) })}
${person({ x: 336, dir: -1, who: B, arm: "wave", move: show(3.4, 7.2) })}
${person({ x: 0, who: B, walking: true, step: 0.5, arm: "swing", move: mover([[6.9, 336, 1, 0], [7.2, 336, 1, 1], [10, 670, 1, 1]]) })}`
}

// ---- 4. Day 5: the team meeting -----------------------------------------------------
export function meeting() {
  setScene(3)
  const heights = [34, 52, 44, 70, 88]
  const bars = heights.map((h, i) => `<rect class="${sanim("b", [[0, "transform:scaleY(0)"], [1.2 + i * 0.7, "transform:scaleY(0)"], [1.9 + i * 0.7, "transform:scaleY(1)"]])} wf-o" x="${176 + i * 34}" y="${150 - h}" width="22" height="${h}" rx="2" fill="${[c.tealMid, c.teal, c.tealMid, c.teal, c.ochre][i]}"/>`).join("")
  const draw = sanim("s", [[0, "stroke-dashoffset:1"], [5.4, "stroke-dashoffset:1"], [7.4, "stroke-dashoffset:0"]])
  const cup = (x) => `${R(x, 263, 9, 9, c.paper, `rx="1.5" stroke="${c.ink}" stroke-width="1"`)}${steam(x + 2, 259, 0.5)}`
  return `${room("#e3ebe7", "#d9d5c8")}${pendants([80, 470, 570], 10)}
${R(150, 34, 252, 140, c.ink, 'rx="6"')}${R(158, 42, 236, 124, c.paper)}${R(168, 150, 180, 2, c.muted)}${bars}
<path class="${draw}" d="M187,104L221,86L255,94L289,68L323,50" pathLength="1" style="stroke-dasharray:1" fill="none" stroke="${c.clay}" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"/>
<g class="${pop(7.5)}"><path d="M362,52l4,11l11,1l-9,7l3,11l-9,-6l-9,6l3,-11l-9,-7l11,-1z" fill="${c.ochre}"/></g>${R(352, 102, 34, 5, c.line)}${R(352, 114, 26, 5, c.line)}${R(352, 126, 30, 5, c.line)}
${R(30, 150, 56, 150, c.line, `stroke="${c.muted}" stroke-width="1.2"`)}<circle cx="76" cy="230" r="2.6" fill="${c.body}"/>${plant(590)}
${chair(96)}${chair(166)}${chair(348, -1)}${chair(418, -1)}
${sitter({ x: 96, who: B, mode: "rest", delay: -1 })}${sitter({ x: 166, who: N, mode: "rest", extra: sitLanyard, delay: -3 })}
${sitter({ x: 348, dir: -1, who: A, mode: "rest", delay: -2 })}${sitter({ x: 418, dir: -1, who: C, mode: "rest", delay: -4 })}
${R(186, 272, 150, 7, c.ink, 'rx="2"')}${R(196, 279, 5, 43, c.ink)}${R(321, 279, 5, 43, c.ink)}${cup(214)}${cup(298)}${R(244, 266, 30, 6, c.body, 'rx="1"')}
${person({ x: 520, dir: -1, who: M, arm: "point" })}
${bubble(190, 192, dots, pop(8.4))}${bubble(486, 204, `<path d="M-9,-9l6,6l12,-13" fill="none" stroke="${c.green}" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>`, pop(10.4))}`
}
