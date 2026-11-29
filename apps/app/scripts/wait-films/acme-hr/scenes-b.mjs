// Acme HR wait film, scenes 5 to 8.
import { W, H, L, S, WALL, c, cast, r, rng, R, id, setScene, sanim, show, mover, jump, lanyard, hardHat, vest, person, chair, sitter, sitLanyard, desk, room, pendants, skyline, flakes, view, cloud, plant, steam, confetti, sill, sun, forklift } from "../lib.mjs"

const { N, A, B, C, M } = cast

// ---- 5. Day 9: a tour of the warehouse -------------------------------------------
export function tour() {
  setScene(4)
  const q = rng(9)
  const scroll = (dist) => sanim("s", [[-1, "transform:translateX(0)"], [L + 0.2, `transform:translateX(${-dist}px)`]])
  let racks = ""
  for (let i = 0; i < 8; i++) {
    const x = 30 + i * 150
    racks += `${R(x, 70, 5, 230, c.teal)}${R(x + 110, 70, 5, 230, c.teal)}`
    for (const y of [120, 180, 240, 300]) {
      if (y < 300) racks += R(x, y, 115, 5, c.teal)
      for (let bx = x + 8; bx < x + 92; ) {
        const w = 20 + q() * 18
        const h = 18 + q() * 22
        racks += R(r(bx), r(y - h), r(w), r(h), [c.box, c.ochreSoft, c.claySoft, "#c9a877"][Math.floor(q() * 4)], `stroke="${c.body}" stroke-width=".8"`)
        bx += w + 4 + q() * 10
      }
    }
    racks += `<line x1="${x + 135}" y1="0" x2="${x + 135}" y2="26" stroke="${c.ink}" stroke-width="1.6"/><path d="M${x + 121},40a14,14 0 0 1 28,0z" fill="${c.ink}"/>`
  }
  let belt = ""
  for (let x = -120; x < 1240; x += 120) belt += R(x, 246, 26, 22, c.box, `stroke="${c.body}" stroke-width=".8"`) + R(x + 60, 252, 20, 16, c.ochreSoft, `stroke="${c.body}" stroke-width=".8"`)
  let legs = ""
  for (let x = 20; x < 1240; x += 80) legs += R(x, 276, 4, 24, c.body)
  let posts = ""
  for (let x = 20; x < 1500; x += 76) posts += R(x, 262, 4, 40, c.ink)
  const kit = (who, more = "") => ({ who, walking: true, step: 0.6, extra: vest + more, top: hardHat })
  return `${R(0, 0, W, H, "#e6ebee")}${R(0, 290, W, 52, "#d5d2c8")}
<g class="${scroll(430)}">${racks}<g transform="translate(0,300)"><g class="${mover([[-1, 1010, -1, 1], [L + 0.2, 470, -1, 1]])}">${forklift(R(24, -34, 22, 26, c.box, `stroke="${c.body}" stroke-width=".8"`))}</g></g>${legs}${R(0, 268, 1240, 8, c.ink)}<g class="wf-roll">${belt}</g></g>
${R(0, 300, W, 42, "#cfcabd")}${R(0, 300, W, 4, "#f2c230")}<g class="${scroll(860)}">${posts}</g>${R(0, 258, W, 5, c.ink)}${R(0, 280, W, 3, c.body)}
${person({ x: 250, ...kit(N, lanyard), arm: "swing" })}${person({ x: 356, ...kit(C), arm: "point" })}`
}

// ---- 6. Day 15: the year-end peak ------------------------------------------------
function pile(x, counts) {
  const cid = id("clip")
  const fills = [c.ochreSoft, c.paper, c.claySoft, c.tealSoft, c.paper, c.ochreSoft, c.tealSoft, c.claySoft, c.paper]
  const cls = jump("pile", counts, (n) => `transform:translateY(${r((9 - n) * 5.5)}px)`)
  return `<clipPath id="${cid}"><rect x="${x - 6}" y="190" width="48" height="60"/></clipPath><g clip-path="url(#${cid})"><g class="${cls}">${fills.map((f, i) => R(x + [0, 2, -1, 1, -2, 2, 0, -1, 1][i], 250 - (i + 1) * 5.5, 36, 4.7, f, `rx="1" stroke="${c.body}" stroke-width=".8"`)).join("")}</g></g>`
}
export function peak() {
  setScene(5)
  const storm = `<g fill="#7d8990"><ellipse cx="230" cy="40" rx="70" ry="20"/><ellipse cx="340" cy="34" rx="80" ry="22"/><ellipse cx="450" cy="44" rx="70" ry="20"/></g>${skyline(196, 468, 180, 15, "#8399a0")}${flakes(190, 560, 34, 160, 42, 1.4, 2.6, -90, 21)}`
  const phone = `<g class="wf-ring" style="transform-origin:42.5px -19px">${R(39.5, -23, 6, 4, c.ink, 'rx="1"')}${R(39, -25, 7, 2, c.ink, 'rx="1"')}</g><g class="wf-blink" fill="none" stroke="${c.clay}" stroke-width="1" stroke-linecap="round"><path d="M37,-27q-2,-2 0,-4"/><path d="M48,-27q2,-2 0,-4"/></g>`
  const cart = `<path d="M7,-3.4v-15" stroke="${c.ink}" stroke-width="1" stroke-linecap="round"/><rect x="7" y="-4.4" width="20" height="1.8" rx=".8" fill="${c.ink}"/><circle cx="11" cy="-1.5" r="1.5" fill="${c.ink}"/><circle cx="24" cy="-1.5" r="1.5" fill="${c.ink}"/>
<rect x="9.5" y="-14" width="15" height="9.6" fill="${c.ochreSoft}" stroke="${c.body}" stroke-width=".5"/><rect x="12" y="-21" width="10" height="7" fill="${c.claySoft}" stroke="${c.body}" stroke-width=".5"/>`
  const folders = [0, 1, 2].map((i) => `<rect x="3" y="${-22 - i * 2.2}" width="10" height="1.9" rx=".5" fill="${[c.ochreSoft, c.paper, c.claySoft][i]}" stroke="${c.body}" stroke-width=".4"/>`).join("")
  const sheet = (delay) => `<rect class="wf-fly" style="animation-delay:${delay}s" x="366" y="198" width="12" height="3" fill="#fff" stroke="${c.muted}" stroke-width=".6"/>`
  return `${room("#eeeae0")}${view(196, 34, 468, 180, "#a3adb3", storm, [287, 377])}${sill(196, 468, 180)}
<circle cx="108" cy="92" r="27" fill="${c.paper}" stroke="${c.ink}" stroke-width="3"/><rect class="wf-spin" style="animation-duration:14.4s" x="106.4" y="78" width="3.2" height="14" fill="${c.ink}"/><rect class="wf-spin" style="animation-duration:1.2s" x="106.9" y="70" width="2.2" height="22" fill="${c.clay}"/>
${R(344, 254, 112, 46, c.line)}<line x1="400" y1="256" x2="400" y2="${WALL}" stroke="${c.muted}" stroke-width="1"/>${R(340, 250, 120, 5, c.ink, 'rx="1.5"')}
${pile(352, [[0, 3], [1.5, 5], [3, 7], [4.5, 9], [7.5, 8], [8.5, 6], [9.5, 4], [10.5, 2], [11.5, 1]])}${pile(412, [[0, 0], [7.5, 1], [8.5, 3], [9.5, 5], [10.5, 7], [11.5, 8]])}
<g class="${show(7.4, 12, 0.2)}">${sheet(0)}${sheet(-0.65)}</g>${pendants([150, 330, 540])}
${chair(548, -1)}${desk({ x: 548, dir: -1, lineDur: 2.1, items: phone })}${sitter({ x: 548, dir: -1, who: A, mode: "fast" })}
${chair(150)}${desk({ x: 150, w: 62, lineDur: 1.9, items: `${R(39.5, -23.5, 4.5, 4.5, c.ochre, 'rx=".8"')}${R(46, -27, 12, 2, c.paper, `stroke="${c.body}" stroke-width=".4"`)}${R(47, -25, 12, 2, c.claySoft, `stroke="${c.body}" stroke-width=".4"`)}${R(46, -23, 12, 2, c.ochreSoft, `stroke="${c.body}" stroke-width=".4"`)}${R(47, -21, 12, 2, c.paper, `stroke="${c.body}" stroke-width=".4"`)}` })}
${sitter({ x: 150, who: N, mode: "fast", extra: sitLanyard })}
${person({ x: 0, who: B, walking: true, step: 0.34, arm: "hold", extra: cart, move: mover([[1.2, -60, 1, 1], [6.2, 670, 1, 1]]) })}
${person({ x: 0, who: C, walking: true, step: 0.36, arm: "hold", inHand: folders, move: mover([[6.4, 670, -1, 1], [11.4, -60, -1, 1]]) })}
${[150, 330, 540].map((x) => `<circle cx="${x}" cy="30" r="24" fill="${c.ochreSoft}" opacity=".5"/>`).join("")}${R(0, 0, W, H, "rgba(70,80,95,.13)", 'pointer-events="none"')}`
}

// ---- 7. Day 22: lunch with the team ----------------------------------------------
export function lunch() {
  setScene(6)
  const lamp = (x) => `<line x1="${x}" y1="0" x2="${x}" y2="30" stroke="${c.ink}" stroke-width="1.6"/><circle cx="${x}" cy="46" r="17" fill="${c.ochreSoft}" stroke="${c.ochre}" stroke-width="2"/>`
  const board = (x) => `${R(x, 62, 40, 54, c.ink, 'rx="3"')}${R(x + 6, 72, 28, 4, c.ochreSoft)}${R(x + 6, 82, 22, 3, c.muted)}${R(x + 6, 90, 26, 3, c.muted)}${R(x + 6, 98, 18, 3, c.muted)}`
  const plate = (x, bowl) => `<ellipse cx="${x}" cy="270" rx="11" ry="3" fill="${c.paper}" stroke="${c.body}" stroke-width="1"/>${bowl ? `<path d="M${x - 8},262h16a8,7 0 0 1 -16,0z" fill="${c.tealSoft}" stroke="${c.body}" stroke-width="1"/>${steam(x - 2, 258, 0.5)}` : `<ellipse cx="${x}" cy="267" rx="7" ry="2.6" fill="${c.ochre}"/>`}`
  const fork = `<rect x="11.4" y="-29" width="1.2" height="5.4" fill="${c.ink}"/>`
  const ha = (x, delay) => `<g class="wf-ha" style="animation-delay:${delay}s" stroke="${c.clay}" stroke-width="2.4" stroke-linecap="round"><path d="M${x - 9},206l-4,-7M${x},203v-8M${x + 9},206l4,-7"/></g>`
  const chef = { shirt: "#fff", skin: cast.R.skin, hair: "#3d2c22" }
  const tray = `<rect x="2" y="-22" width="14" height="1.6" rx=".8" fill="${c.ink}"/><rect x="4" y="-25" width="4" height="3" fill="${c.ochre}"/><rect x="10" y="-26" width="3.4" height="4" fill="${c.paper}" stroke="${c.body}" stroke-width=".4"/>`
  return `${room("#f6e7c3", "#e6d6b4")}${view(30, 44, 230, 190, "#bfe0ec", `${sun(190, 84)}${cloud("wf-cloud-b", 90, 0.7)}${skyline(30, 230, 190, 31, "#93b0ac")}`, [130])}${sill(30, 230, 190)}
${lamp(290)}${lamp(400)}${board(470)}${board(516)}${board(562)}
${person({ x: 548, fy: 318, dir: -1, who: chef, arm: "hold", top: `<rect x="-4.2" y="-42" width="8.4" height="7" rx="2.4" fill="#fff" stroke="${c.line}" stroke-width=".6"/>` })}
${R(470, 222, 138, 40, "rgba(255,255,255,.4)", `stroke="${c.ink}" stroke-width="1.5"`)}${R(480, 246, 34, 16, c.ink, 'rx="3"')}${steam(490, 242)}${R(566, 248, 30, 14, c.body, 'rx="3"')}${steam(574, 244)}
${R(470, 268, 138, 54, c.line)}${R(470, 300, 138, 6, c.ochre)}${R(464, 262, 144, 7, c.ink, 'rx="2"')}
${person({ x: 0, fy: 308, s: 2.4, who: M, walking: true, step: 0.6, arm: "hold", inHand: tray, move: mover([[2, 670, -1, 1], [9.5, -60, -1, 1]]) })}
${chair(96, 1, c.clay)}${chair(166, 1, c.clay)}${chair(348, -1, c.clay)}${chair(418, -1, c.clay)}
${sitter({ x: 96, who: A, mode: "eat", hand: fork })}${sitter({ x: 166, who: N, mode: "eat", extra: sitLanyard, delay: -1.2, hand: fork })}
${sitter({ x: 348, dir: -1, who: B, mode: "eat", delay: -2.1, hand: fork })}${sitter({ x: 418, dir: -1, who: C, mode: "eat", delay: -0.6, hand: fork })}
${R(186, 270, 150, 9, c.clay, 'rx="2"')}${[0, 1, 2, 3, 4].map((i) => R(196 + i * 30, 270, 14, 9, c.paper, 'opacity=".55"')).join("")}${R(256, 279, 10, 40, c.ink)}${R(232, 317, 58, 5, c.ink, 'rx="2"')}
${plate(206, true)}${plate(236, false)}${plate(288, true)}${plate(318, false)}${R(256, 248, 11, 21, c.tealSoft, `rx="2" stroke="${c.body}" stroke-width="1"`)}
${ha(162, -0.4)}${ha(352, -2.1)}${ha(92, -1.3)}`
}

// ---- 8. Day 30: the small celebration ------------------------------------------------
export function party() {
  setScene(7)
  const flags = Array.from({ length: 15 }, (_, i) => {
    const x = 20 + i * 40.5
    const y = 8 + Math.sin((i / 14) * Math.PI) * 14
    return `<path class="wf-swing2" style="animation-delay:${r(-i * 0.3)}s" d="M${r(x - 9)},${r(y)}h18l-9,17z" fill="${[c.ochre, c.clay, c.tealMid, c.paper][i % 4]}" stroke="${c.ink}" stroke-width=".6"/>`
  }).join("")
  const cake = `${R(10, -25.4, 9.4, 6.4, c.claySoft, `stroke="${c.clay}" stroke-width=".4"`)}${R(10, -26.6, 9.4, 2, c.paper, 'rx="1"')}<line x1="14.7" y1="-26.6" x2="14.7" y2="-30" stroke="${c.ochre}" stroke-width=".8"/><circle class="wf-flame" cx="14.7" cy="-30.8" r="1" fill="#f6a23c"/>`
  const cakeInHand = `<g transform="translate(-4,3)">${cake}</g>`
  const balloon = (x, y, fill) => `<path d="M${x},${y + 13}L0,0" stroke="${c.body}" stroke-width=".4" fill="none"/><ellipse cx="${x}" cy="${y}" rx="5" ry="6.2" fill="${fill}"/>`
  const balloons = `<g transform="translate(8,-26)">${balloon(-5, -24, c.clay)}${balloon(3, -30, c.ochre)}${balloon(9, -22, c.tealMid)}</g>`
  const items = `${R(39.5, -23.5, 4.5, 4.5, c.ochre, 'rx=".8"')}${R(54, -23, 5, 4, c.clay, 'rx=".8"')}<g class="wf-sway" style="transform-origin:56.5px -23px"><path d="M56.5,-23q-9,-6 -7,-17q7,5 7,17zM56.5,-23q9,-8 7,-18q-7,6 -7,18zM56.5,-23q-2,-13 1,-23q4,11 -1,23z" fill="${c.tealMid}"/><circle cx="57.6" cy="-46" r="2" fill="${c.clay}"/></g>
<rect x="45.5" y="-26" width="5.6" height="6.6" fill="${c.paper}" stroke="${c.ink}" stroke-width=".7"/><circle cx="47.6" cy="-23.4" r="1.1" fill="${c.clay}"/>${R(37.4, -36.5, 3.2, 3.2, c.ochreSoft)}${R(37.4, -32.4, 3.2, 3.2, c.claySoft)}<g class="${show(4.3)}">${cake}</g>`
  return `${room(c.canvas)}${view(196, 34, 468, 180, "#b9e2f0", `${sun(420, 72)}${cloud("wf-cloud-a", 60, 0.8)}${skyline(196, 468, 180, 15, "#93b0ac")}`, [287, 377])}${sill(196, 468, 180)}
<path d="M0,6q304,40 608,0" fill="none" stroke="${c.ink}" stroke-width="1"/>${flags}${plant(590)}
${chair(150)}${desk({ x: 150, w: 62, items })}${sitter({ x: 150, who: N, mode: "slow", vis: show(0, 4.9), extra: sitLanyard })}
${person({ x: 140, who: N, arm: "cheer", extra: lanyard, move: show(4.7) })}
${person({ x: 0, who: C, walking: true, step: 0.5, arm: "swing", move: mover([[2.6, -60, 1, 1], [5.1, 60, 1, 1], [5.3, 60, 1, 0]]) })}${person({ x: 60, who: C, arm: "cheer", move: show(5.2) })}
${person({ x: 0, who: B, walking: true, step: 0.5, arm: "hold", inHand: cakeInHand, move: mover([[0.6, 670, -1, 1], [4.1, 344, -1, 1], [4.3, 344, -1, 0]]) })}${person({ x: 344, dir: -1, who: B, arm: "cheer", move: show(4.2) })}
${person({ x: 0, who: A, walking: true, step: 0.5, arm: "hold", inHand: balloons, move: mover([[1.8, 670, -1, 1], [5.4, 452, -1, 1], [5.6, 452, -1, 0]]) })}${person({ x: 452, dir: -1, who: A, arm: "cheer", move: show(5.5) })}
<g class="${show(5.5)}"><g class="wf-float"><g transform="translate(445,304) scale(${S})">${balloons}</g></g></g>
<g class="${show(4.6)}">${confetti(28)}</g>`
}
