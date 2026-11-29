// Recovery Day wait film, scenes 1 to 4: the working day from dawn to the opening talk.
import { W, H, L, FY, WALL, c, cast, R, setScene, sanim, show, pop, jump, lanyard, person, chair, sitter, armAt, room, pendants, skyline, view, cloud, plant, steam, sill } from "../lib.mjs"
import { route, shown, handArm, heldBadge, remote, urnBox, tray, cart, parked, switchPlate, glows, tree, roadPic } from "./kit.mjs"

const { N, A, B, C, M } = cast
const apron = `<rect x="-3.6" y="-24" width="7.2" height="12.5" rx="2" fill="${c.paper}"/>`

// ---- 1. 7:00 The empty hall is set up ------------------------------------------------
export function setUp() {
  setScene(0)
  const dawn = view(150, 44, 380, 176, "#f6dcc4", `<circle cx="318" cy="134" r="14" fill="#ffe3a0"/>${cloud("wf-cloud-a", 84, 0.7)}${skyline(150, 380, 206, 13, "#c4b4a6")}`, [265])
  const flip = jump("sw", [[0, 0], [2, 1]], (v) => `transform:translateY(${v ? -5 : 0}px)`)
  const spots = [170, 240, 310]
  const at = (x) => 2.6 + (x + 22 - 104) / 40
  const hide = spots.map((x) => show(0, at(x), 0.05))
  const dim = sanim("dim", [[0, "opacity:1"], [2, "opacity:1"], [2.6, "opacity:0"]])
  const signal = `<g class="${show(9.8, 10.6, 0.1)}" fill="none" stroke="${c.clay}" stroke-width="1.6" stroke-linecap="round"><path d="M402,262q4,-5 0,-10"/><path d="M408,265q7,-8 0,-16"/></g>`
  return `${room("#f3ebdd")}${dawn}${sill(150, 380, 176)}${pendants([250, 500])}<g class="${show(2.1, L + 1, 0.4)}">${glows([250, 500])}</g>
${R(22, 128, 64, 172, c.line, `stroke="${c.muted}" stroke-width="1.4"`)}${R(30, 138, 48, 70, c.subtle)}<circle cx="74" cy="226" r="3" fill="${c.body}"/>${switchPlate(123, 234, flip)}
${R(410, 56, 180, 118, c.ink, 'rx="6"')}${R(418, 64, 164, 102, "#3d434b")}<g class="${show(10.2, L + 1, 0.5)}">${roadPic(418, 64, 164, 102)}</g>${R(494, 174, 12, 8, c.ink)}${plant(588)}
${spots.map((x) => `<g class="${pop(at(x) + 0.1)}">${chair(x)}</g>`).join("")}
${parked(104, ["", "", ""], show(0, 2.6, 0.25))}${parked(360, [], show(9))}
${route({ who: N }, [
  [0, 1.4, 40, 104, 1, { step: 0.56 }],
  [1.4, 2.6, 104, 104, 1, { arm: "point" }],
  [2.6, 9, 104, 360, 1, { arm: "hold", step: 0.62, extra: cart(hide) }],
  [9, L, 360, 360, 1, { arm: "hold", inHand: remote }],
])}${signal}
<rect class="${dim}" width="${W}" height="${H}" fill="rgba(44,52,78,.24)" pointer-events="none"/>`
}

// ---- 2. 8:00 The coffee and the food arrive -------------------------------------------
function van() {
  const tx = (x) => `transform:translateX(${x}px)`
  const move = sanim("van", [[0, tx(-280)], [2.4, tx(30)], [10.4, tx(30)], [13, tx(690)]], "ease-in-out")
  const deg = (d) => `transform:rotate(${d}deg)`
  const spin = sanim("wh", [[0, deg(0)], [2.4, deg(560)], [10.4, deg(560)], [13, deg(1300)]], "ease-in-out")
  const wheel = (x) => `<circle cx="${x}" cy="-12" r="12" fill="${c.ink}"/><rect class="${spin}" style="transform-box:fill-box;transform-origin:50% 50%" x="${x - 1.2}" y="-21" width="2.4" height="18" fill="${c.muted}"/><circle cx="${x}" cy="-12" r="3.4" fill="${c.muted}"/>`
  const open = `<g class="${show(2.6, 9.4)}">${R(2, -82, 24, 66, c.label)}<g class="${show(0, 2.9, 0.1)}">${R(6, -38, 15, 14, c.box, `stroke="${c.body}" stroke-width=".8"`)}</g><g class="${show(0, 4.4, 0.1)}">${R(6, -56, 15, 16, c.box, `stroke="${c.body}" stroke-width=".8"`)}</g>${R(6, -24, 15, 8, c.ochreSoft)}</g>`
  return `<g transform="translate(0,${FY})"><g class="${move}"><g transform="scale(1.35)">${R(0, -86, 126, 72, c.clay, 'rx="6"')}<path d="M124,-72h22l20,28v30h-42z" fill="${c.clay}"/><path d="M130,-66h14l14,20h-28z" fill="${c.tealSoft}"/>
${R(6, -46, 112, 6, c.paper, 'opacity=".75"')}${R(2, -84, 1.6, 68, "rgba(51,49,44,.35)")}${open}${R(-4, -18, 8, 6, c.ink, 'rx="2"')}${R(160, -20, 8, 6, c.ink, 'rx="2"')}<circle cx="162" cy="-36" r="3" fill="${c.ochreSoft}"/>${wheel(30)}${wheel(138)}</g></g></g>`
}
export function delivery() {
  setScene(1)
  const tx = (x) => `transform:translateX(${x}px)`
  const slide = (dx) => sanim("d", [[0, tx(0)], [3, tx(0)], [3.6, tx(dx)], [10, tx(dx)], [10.6, tx(0)]])
  const pane = (x, dx) => `<rect class="${slide(dx)}" x="${x}" y="156" width="48" height="144" fill="rgba(207,230,238,.72)" stroke="${c.ink}" stroke-width="2"/>`
  const door = view(430, 156, 526, WALL, c.label, `${R(440, 230, 76, 70, c.body)}${pane(430, -48)}${pane(478, 48)}`)
  const awning = [0, 1, 2, 3, 4, 5].map((i) => `<path d="M${420 + i * 19.3},148h19.3l-3,-20h-13.3z" fill="${i % 2 ? c.paper : c.clay}"/>`).join("")
  const win = (x) => `${R(x, 80, 70, 58, c.tealSoft, `stroke="${c.ink}" stroke-width="3"`)}<line x1="${x + 35}" y1="80" x2="${x + 35}" y2="138" stroke="${c.ink}" stroke-width="2"/>${R(x - 4, 138, 78, 4, c.ink)}`
  return `${R(0, 0, W, WALL, "#cfe6ee")}${cloud("wf-cloud-a", 60, 0.9)}${cloud("wf-cloud-b", 96, 0.6)}${skyline(0, 300, 300, 17, "#b5cbcf")}
${tree(56, WALL, 1.25)}${tree(168, WALL, 1.55, -2)}${tree(262, WALL, 1.05, -4)}
${R(300, 40, 320, 260, "#efe5d3")}${R(296, 32, 320, 10, c.ink)}${win(330)}${win(536)}${door}${R(424, 150, 108, 6, c.ink)}${awning}
${R(0, WALL, W, H - WALL, "#dcd6c9")}<line x1="0" y1="${WALL}" x2="${W}" y2="${WALL}" stroke="${c.muted}" stroke-width="1"/>${plant(404, FY - 6, 2.2)}${plant(596, FY - 6, 2.2)}
${van()}
${route({ who: A, extra: apron }, [[2.9, 6.6, 46, 478, 1, { arm: "hold", inHand: urnBox, step: 0.46 }]])}
${route({ who: C, extra: apron }, [[4.4, 8.4, 46, 478, 1, { arm: "hold", inHand: tray, step: 0.48 }]])}
${route({ who: N, extra: lanyard }, [
  [0, 1.8, 550, 550, -1],
  [1.8, 3.2, 550, 550, -1, { arm: "wave" }],
  [3.2, 8.8, 550, 550, -1, { arm: "point" }],
  [8.8, 9.7, 550, 486, -1],
])}`
}

// ---- 3. 9:00 Name badges at the welcome table ---------------------------------------
export function welcome() {
  setScene(2)
  const glass = view(20, 120, 100, WALL, "#cfe6ee", tree(60, WALL, 1, -1), [60])
  const badges = [330, 348, 366, 384, 402].map((x, i) => `<g class="${[show(0, 2.9, 0.1), show(0, 6.3, 0.1), show(0, 9.7, 0.1), "", ""][i]}"><path d="M${x + 1},275q4,-7 8,0" fill="none" stroke="${c.ochre}" stroke-width="1.4"/>${R(x, 268, 10, 8, c.paper, `rx="1" stroke="${c.ink}" stroke-width="1"`)}</g>`).join("")
  const getsBadge = (t) => `<g class="${show(t, L + 1, 0.15)}">${lanyard}</g>`
  const art = `${R(250, 70, 150, 96, c.paper, `stroke="${c.ink}" stroke-width="2"`)}<circle cx="292" cy="108" r="20" fill="${c.tealSoft}"/><path d="M256,160l42,-36l26,22l26,-30l46,44z" fill="${c.claySoft}"/><circle cx="370" cy="94" r="8" fill="${c.ochre}"/>`
  const urn = `${R(484, 196, 30, 50, c.body, 'rx="5"')}${R(486, 190, 26, 7, c.ink, 'rx="3"')}${R(512, 228, 8, 3, c.ink)}${steam(493, 186, 0.8)}`
  const cups = `${R(530, 232, 10, 14, c.paper, `rx="1.5" stroke="${c.ink}" stroke-width="1"`)}${R(531, 222, 10, 11, c.paper, `rx="1.5" stroke="${c.ink}" stroke-width="1"`)}<ellipse cx="566" cy="244" rx="14" ry="3" fill="${c.paper}" stroke="${c.body}" stroke-width="1"/>${[558, 566, 574].map((x) => `<ellipse cx="${x}" cy="240" rx="4" ry="2.6" fill="${c.ochre}"/>`).join("")}`
  return `${room("#f1e7d8", "#e3d9c4")}${glass}${R(14, 114, 92, 8, c.ink)}${art}${pendants([220, 420])}
${R(462, 246, 124, 6, c.ink, 'rx="2"')}${R(472, 252, 4, 70, c.ink)}${R(572, 252, 4, 70, c.ink)}${urn}${cups}
${person({ x: 300, dir: -1, who: N, extra: `${handArm(N, -100, heldBadge, shown([[2.9, 4], [6.3, 7.4], [9.7, 10.8]]))}<g class="${show(11.7, L + 1, 0.2)}">${armAt(N, -125)}</g>` })}
${R(244, 276, 182, 7, c.ink, 'rx="2"')}${R(250, 283, 170, 41, c.tealSoft)}${R(250, 312, 170, 5, c.teal)}${badges}
${route({ who: A }, [[0.2, 2.4, 60, 210, 1, { step: 0.6 }], [2.4, 5, 210, 210, 1, { extra: getsBadge(4) }], [5, 9.4, 210, 670, 1, { extra: lanyard }]])}
${route({ who: B }, [[1, 3.2, 60, 140, 1, { step: 0.6 }], [3.2, 5, 140], [5, 5.9, 140, 210], [5.9, 8.4, 210, 210, 1, { extra: getsBadge(7.4) }], [8.4, 12.6, 210, 670, 1, { extra: lanyard }]])}
${route({ who: C }, [[3.6, 5.6, 60, 140, 1, { step: 0.6 }], [5.6, 8.4, 140], [8.4, 9.3, 140, 210], [9.3, L, 210, 210, 1, { extra: `${getsBadge(10.8)}<g class="${show(11.4, L + 1, 0.2)}">${armAt(C, -125)}</g>` }]])}`
}

// ---- 4. 10:00 The opening talk at the screen --------------------------------------
export function talk() {
  setScene(3)
  const rings = [[90, 120, c.tealSoft], [139, 100, c.claySoft], [188, 120, c.ochreSoft]].map(([x, y, f]) => `<circle cx="${x}" cy="${y}" r="27" fill="${f}" stroke="${c.ink}" stroke-width="1.4" opacity=".9"/><circle cx="${x}" cy="${y - 5}" r="5" fill="${c.body}"/><path d="M${x - 9},${y + 13}a9,8 0 0 1 18,0z" fill="${c.body}"/>`).join("")
  const bulb = `<circle cx="139" cy="104" r="28" fill="${c.ochreSoft}" stroke="${c.ochre}" stroke-width="3"/>${R(127, 132, 24, 8, c.body, 'rx="2"')}${R(130, 142, 18, 6, c.body, 'rx="2"')}<path d="M131,112l8,-14l8,14" fill="none" stroke="${c.ochre}" stroke-width="2.4"/>
${[-60, -30, 0, 30, 60].map((d, i) => `<line class="wf-twinkle" style="animation-delay:${-i * 0.3}s" x1="139" y1="64" x2="139" y2="56" transform="rotate(${d} 139 104)" stroke="${c.ochre}" stroke-width="2.6" stroke-linecap="round"/>`).join("")}`
  const slides = `<g class="${show(0, 4.4, 0.2)}">${roadPic(32, 54, 214, 124)}</g><g class="${show(4.4, 8.6, 0.2)}">${R(32, 54, 214, 124, c.paper)}${rings}</g><g class="${show(8.6, L + 1, 0.2)}">${R(32, 54, 214, 124, c.paper)}${bulb}</g>`
  const crowd = [[360, A], [430, B], [500, M], [570, C]]
  const ask = handArm(B, -150, "", shown([[8.8, 10.8]]), -1)
  return `${room(c.subtle, "#ddd6c6")}${pendants([340, 470, 580])}${R(24, 46, 230, 140, c.ink, 'rx="6"')}${slides}${R(134, 186, 10, 10, c.ink)}
${R(56, 262, 120, 6, c.ink, 'rx="2"')}${R(66, 268, 4, 54, c.ink)}${R(162, 268, 4, 54, c.ink)}${R(82, 236, 14, 26, c.tealSoft, `rx="2" stroke="${c.body}" stroke-width="1"`)}${R(106, 248, 9, 14, c.paper, `rx="1.5" stroke="${c.ink}" stroke-width="1"`)}${R(122, 248, 9, 14, c.paper, `rx="1.5" stroke="${c.ink}" stroke-width="1"`)}
${person({ x: 268, who: N, extra: `${lanyard}<g class="${shown([[1, 3.8], [5, 7.6]])}">${armAt(N, 100)}</g><g class="${shown([[9.2, 12.4]])}">${armAt(N, -80)}</g>` })}
<path d="M290,322h22l-4,-54h-14z" fill="${c.body}"/>${R(284, 318, 34, 4, c.ink, 'rx="2"')}<path d="M274,270L324,258l2,8l-50,12z" fill="${c.label}"/>
${crowd.map(([x]) => chair(x, -1)).join("")}
${crowd.map(([x, who], i) => sitter({ x, dir: -1, who, mode: "rest", vis: show(0, 11.2, 0.15), delay: -i * 1.3, extra: who === B ? ask : "" })).join("")}
${crowd.map(([x, who], i) => sitter({ x, dir: -1, who, mode: "cheer", vis: show(11.1, L + 1, 0.15), delay: -i })).join("")}`
}
