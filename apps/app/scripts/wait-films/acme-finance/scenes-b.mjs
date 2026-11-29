// Acme finance wait film, scenes 5 to 8: the numbers reach the finance team; the trucks drive on.
import { W, H, c, cast, r, rng, R, setScene, sanim, show, mover, pop, jump, person, sitWave, chair, sitter, desk, room, pendants, skyline, view, cloud, plant, sill, bubble, dots } from "../lib.mjs"
import { bag, bigTruck, check, sheets } from "./parts.mjs"

const { N, A, B, C, M } = cast
const draw = (from, to) => sanim("s", [[0, "stroke-dashoffset:1"], [from, "stroke-dashoffset:1"], [to, "stroke-dashoffset:0"]])
const line = (cls, d, stroke, width = 3) => `<path class="${cls}" d="${d}" pathLength="1" style="stroke-dasharray:1" fill="none" stroke="${stroke}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round"/>`

// ---- 5. Afternoon: the reports reach the analyst ---------------------------------------
export function finance() {
  setScene(4)
  const win = view(34, 40, 214, 190, "#cfe6ee", `<circle cx="176" cy="76" r="14" fill="#fff0b8"/>${cloud("wf-cloud-a", 70, 0.7)}${skyline(34, 214, 190, 23, "#93b0ac")}`, [124])
  const nodes = [[344, 150], [388, 92], [436, 132], [470, 74], [520, 110], [548, 158]]
  const routes = [[0, 1], [1, 2], [2, 3], [3, 4], [4, 5], [2, 5]]
  const map = `${R(300, 34, 284, 164, c.ink, 'rx="6"')}${R(308, 42, 268, 148, c.paper)}
<path d="M324,150q-6,-50 34,-66t64,-22t70,-10t70,40t-10,66t-90,16t-88,-4t-50,-20z" fill="${c.tealSoft}"/>
${routes.map(([a, b], i) => line(draw(1.4 + i * 1.2, 2.4 + i * 1.2), `M${nodes[a].join(",")}L${nodes[b].join(",")}`, c.teal, 2.6)).join("")}
${nodes.map(([x, y], i) => `<circle class="wf-twinkle" style="animation-delay:${-i * 0.3}s" cx="${x}" cy="${y}" r="5.5" fill="${i === 3 ? c.clay : c.ochre}" stroke="${c.ink}" stroke-width="1.4"/>`).join("")}`
  const stack = `<g class="${pop(4.1)}">${[0, 1, 2, 3].map((i) => R(45 + (i % 2), -21.4 - i * 2.1, 13, 1.8, [c.paper, c.tealSoft, c.paper, c.ochreSoft][i], `rx=".5" stroke="${c.body}" stroke-width=".4"`)).join("")}</g>${R(39.5, -23.5, 4.5, 4.5, c.ochre, 'rx=".8"')}`
  const spark = [[196, 206], [258, 204], [228, 196]].map(([x, y], i) => `<path class="wf-twinkle" style="animation-duration:.4s;animation-delay:${-i * 0.13}s" d="M${x},${y - 8}l2,6l6,2l-6,2l-2,6l-2,-6l-6,-2l6,-2z" fill="${c.ochre}"/>`).join("")
  return `${room("#edf0ec")}${win}${sill(34, 214, 190)}${map}${pendants([262], 12)}${plant(586)}
${chair(150)}${desk({ x: 150, w: 62, lineDur: 3.1, items: stack })}
${sitter({ x: 150, who: N, mode: "slow", vis: show(0, 4.4) })}${sitter({ x: 150, who: N, mode: "fast", vis: show(4.3, 9.7) })}${sitter({ x: 150, who: N, mode: "cheer", vis: show(9.6) })}
<g class="${show(9.5, 11.2, 0.2)}">${spark}</g>
${person({ x: 0, who: A, walking: true, step: 0.5, arm: "hold", inHand: sheets, move: mover([[0.6, 670, -1, 1], [3.6, 344, -1, 1], [3.8, 344, -1, 0]]) })}
${person({ x: 344, dir: -1, who: A, arm: "wave", move: show(3.7, 6.5) })}
${person({ x: 0, who: A, walking: true, step: 0.5, arm: "swing", move: mover([[6.2, 344, 1, 0], [6.5, 344, 1, 1], [9.4, 670, 1, 1]]) })}
${bubble(214, 188, check, pop(9.4))}`
}

// ---- 6. Late afternoon: the call with the leaders -----------------------------------------
export function call() {
  setScene(5)
  const win = view(470, 44, 590, 184, "#f5cfa6", `<circle cx="548" cy="150" r="20" fill="#ffb86b"/>${skyline(470, 590, 184, 37, "#a9879a")}`, [530])
  const tile = (x, y, who, live) => `${R(x, y, 58, 46, live ? c.tealSoft : c.subtle, `rx="4" stroke="${live ? c.teal : c.line}" stroke-width="${live ? 2.4 : 1.2}"`)}<circle cx="${x + 29}" cy="${y + 19}" r="9" fill="${who.skin}"/><path d="M${x + 20},${y + 18}a9,9 0 0 1 18,0z" fill="${who.hair}"/><path d="M${x + 13},${y + 46}a16,14 0 0 1 32,0z" fill="${who.shirt}"/>`
  const bars = [26, 40, 34, 52].map((h, i) => `<rect class="${sanim("b", [[0, "transform:scaleY(0)"], [1 + i * 0.5, "transform:scaleY(0)"], [1.6 + i * 0.5, "transform:scaleY(1)"]])} wf-o" x="${228 + i * 30}" y="${156 - h}" width="19" height="${h}" rx="2" fill="${i === 3 ? c.ochre : c.tealMid}"/>`).join("")
  const screen = `${R(56, 30, 344, 150, c.ink, 'rx="6"')}${R(64, 38, 328, 134, c.paper)}
${tile(74, 48, B, false)}${tile(138, 48, cast.R, true)}${tile(74, 102, C, false)}${tile(138, 102, A, false)}
${R(218, 156, 160, 2, c.muted)}${bars}${line(draw(3.4, 5.2), "M237,112L267,96L297,104L327,74L366,56", c.clay, 3.4)}<g class="${pop(5.3)}"><circle cx="366" cy="56" r="6" fill="${c.clay}"/></g>`
  const cup = (x) => R(x, 263, 9, 9, c.paper, `rx="1.5" stroke="${c.ink}" stroke-width="1"`)
  const laptop = (x) => `${R(x, 252, 26, 17, c.body, 'rx="2"')}${R(x - 4, 269, 34, 3, c.label, 'rx="1"')}`
  return `${room("#efe6da", "#ddd3c2")}${win}${sill(470, 590, 184)}${screen}${pendants([430], 12)}
${chair(232)}${chair(312)}${chair(486, -1)}
${sitter({ x: 232, who: B, mode: "rest", delay: -1, extra: sitWave(B, show(10, 12.6)) })}${sitter({ x: 312, who: C, mode: "rest", delay: -3 })}
${sitter({ x: 486, dir: -1, who: M, mode: "rest", delay: -2 })}
${R(196, 272, 330, 7, c.ink, 'rx="2"')}${R(208, 279, 5, 43, c.ink)}${R(509, 279, 5, 43, c.ink)}${laptop(350)}${cup(268)}${cup(420)}
${person({ x: 104, who: N, arm: "point" })}
${bubble(506, 202, dots, show(5.6, 8, 0.2))}${bubble(150, 196, `${R(-12, -14, 6, 12, c.tealMid)}${R(-3, -18, 6, 16, c.teal)}${R(6, -22, 6, 20, c.ochre)}`, pop(7.6))}${bubble(506, 202, check, pop(9.4))}`
}

// ---- 7. Dusk: the office empties and a truck passes --------------------------------------
export function dusk() {
  setScene(6)
  const q = rng(41)
  const set = sanim("u", [[0, "transform:translateY(0)"], [12, "transform:translateY(64px)"]])
  const dim = sanim("k", [[0, "opacity:0"], [12, "opacity:.3"]])
  const lampOn = jump("l", [[0, 0], [5, 1]], (v) => `opacity:${v}`)
  let panes = ""
  for (let row = 0; row < 5; row++)
    for (let col = 0; col < 7; col++) {
      const x = 76 + col * 36
      const y = 76 + row * 36
      const kind = q()
      panes += R(x, y, 26, 24, "#767d99")
      if (kind < 0.3) panes += R(x, y, 26, 24, "#ffe08a")
      else if (kind < 0.62) panes += `<rect class="${jump("w", [[0, 1], [r(1 + q() * 10), 0]], (v) => `opacity:${v}`)}" x="${x}" y="${y}" width="26" height="24" fill="#ffe08a"/>`
    }
  let dashes = ""
  for (let x = 10; x < W; x += 80) dashes += R(x, 309, 40, 3, c.subtle, 'opacity=".8"')
  const walker = { who: N, fy: 340, s: 2.9, walking: true, step: 0.56, arm: "swing", inHand: bag }
  return `<linearGradient id="wf-fin-dusk" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8ea2c6"/><stop offset=".75" stop-color="#f7bd8c"/></linearGradient>
${R(0, 0, W, H, "url(#wf-fin-dusk)")}<g class="${set}"><circle cx="480" cy="212" r="52" fill="#ffd9a0" opacity=".5"/><circle cx="480" cy="212" r="34" fill="#ffb36b"/></g>
${skyline(340, 620, 296, 53, "#8d86a6")}${R(60, 56, 264, 240, "#596080")}${R(52, 48, 280, 10, "#3f4560")}${panes}
${R(166, 256, 52, 40, "#ffe9a8")}${R(190, 256, 3, 40, "#596080")}${R(154, 248, 76, 8, "#3f4560", 'rx="2"')}
${R(0, 290, W, 8, "#bdb7a8")}${R(0, 298, W, 26, "#77736b")}${dashes}
${R(456, 150, 5, 142, c.ink)}<path d="M458,152q0,-14 22,-14" fill="none" stroke="${c.ink}" stroke-width="4" stroke-linecap="round"/><g class="${lampOn}"><path d="M482,142l-40,150h86z" fill="#ffe08a" opacity=".3"/><circle cx="482" cy="140" r="7" fill="#ffe08a"/></g>
<g transform="translate(0,322)"><g class="${mover([[4, -330, 1, 1], [8.6, 640, 1, 1]])}"><g transform="scale(.8)">${bigTruck({ lights: true })}</g></g></g>
${R(0, 322, W, 20, "#c9c3b4")}${R(0, 322, W, 3, "#aaa497")}
${person({ x: 0, ...walker, move: mover([[0.4, -40, 1, 1], [4.6, 286, 1, 1], [4.8, 286, 1, 0]]) })}
${person({ x: 286, who: N, fy: 340, s: 2.9, arm: "wave", inHand: bag, move: show(4.7, 8.4) })}
${person({ x: 0, ...walker, move: mover([[8.1, 286, 1, 0], [8.4, 286, 1, 1], [12.6, 670, 1, 1]]) })}
<rect class="${dim}" width="${W}" height="${H}" fill="#2b3350" pointer-events="none"/>`
}

// ---- 8. Night: the trucks cross the bridge -------------------------------------------------
export function night() {
  setScene(7)
  const q = rng(77)
  const dark = "#141a30"
  let stars = ""
  for (let i = 0; i < 46; i++) stars += `<circle class="wf-twinkle" style="animation-duration:${r(1.1 + q() * 2.2)}s;animation-delay:${r(-q() * 3)}s" cx="${r(q() * W)}" cy="${r(q() * 150)}" r="${r(0.8 + q() * 1.2)}" fill="#fff"/>`
  let lit = ""
  for (let i = 0; i < 34; i++) lit += `<rect ${i % 3 ? "" : 'class="wf-twinkle" style="animation-duration:3.3s"'} x="${r(10 + q() * 588)}" y="${r(196 + q() * 34)}" width="3" height="4" fill="#ffe08a"/>`
  const glow = sanim("k", [[0, "opacity:0"], [9.5, "opacity:0"], [12.6, "opacity:.5"]])
  const star = sanim("z", [[0, "opacity:0;transform:translate(0,0)"], [5.9, "opacity:0;transform:translate(0,0)"], [6, "opacity:1;transform:translate(0,0)"], [6.8, "opacity:0;transform:translate(-110px,56px)"]])
  const tower = (x) => `${R(x - 5, 70, 10, 120, dark)}${R(x - 10, 196, 20, 146, dark)}<circle class="wf-blink" cx="${x}" cy="66" r="3" fill="${c.clay}"/>`
  const cable = (x0, x1) => `<path d="M${x0},74q${(x1 - x0) / 2},150 ${x1 - x0},0" fill="none" stroke="${dark}" stroke-width="2.4"/>${[0.25, 0.5, 0.75].map((k) => `<line x1="${x0 + (x1 - x0) * k}" y1="${k === 0.5 ? 149 : 131}" x2="${x0 + (x1 - x0) * k}" y2="188" stroke="${dark}" stroke-width="1.4"/>`).join("")}`
  const ripples = [0, 1, 2, 3, 4, 5].map((i) => `<rect class="wf-twinkle" style="animation-duration:${1.3 + i * 0.3}s" x="${r(452 - (i % 2) * 8 - i * 2)}" y="${250 + i * 14}" width="${36 + i * 6}" height="3" rx="1.5" fill="#f6efd8" opacity=".5"/>`).join("")
  const lorry = (pts) => `<g transform="translate(0,190)"><g class="${mover(pts)}"><g transform="scale(.34)">${bigTruck({ lights: true })}</g></g></g>`
  return `${R(0, 0, W, H, "#27304d")}${stars}<circle cx="470" cy="74" r="46" fill="#f6efd8" opacity=".1"/><circle cx="470" cy="74" r="27" fill="#f6efd8"/><circle cx="460" cy="66" r="5" fill="#e6dcc0"/><circle cx="480" cy="84" r="3.6" fill="#e6dcc0"/>
<path class="${star}" d="M330,44l18,-9" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/>
<linearGradient id="wf-fin-glow" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f6b98a" stop-opacity="0"/><stop offset="1" stop-color="#f6b98a"/></linearGradient>
<rect class="${glow}" x="0" y="96" width="${W}" height="140" fill="url(#wf-fin-glow)"/>
${skyline(0, 620, 236, 61, "#1b2240")}${lit}${R(0, 236, W, 106, "#1f2a45")}${ripples}
${cable(-80, 120)}${cable(120, 320)}${cable(320, 520)}${cable(520, 720)}
${lorry([[-1, -110, 1, 1], [6.5, 640, 1, 1]])}${lorry([[3, -110, 1, 1], [10.5, 640, 1, 1]])}${lorry([[7.5, -110, 1, 1], [15, 640, 1, 1]])}
${R(0, 190, W, 10, dark)}${R(0, 180, W, 2.4, dark)}${tower(120)}${tower(320)}${tower(520)}`
}
