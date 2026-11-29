// The film clock and the shared drawing values for the wait films.
// Run `node scripts/wait-films/build.mjs` from apps/app to write the films.
export const W = 608
export const H = 342
export const L = 13 // seconds per scene
export const COUNT = 8
export const T = L * COUNT // film loop
export const S = 2.6 // figure scale
export const FY = 322 // feet line
export const WALL = 300 // wall meets floor

export const c = {
  ink: "#33312c", label: "#4a443b", body: "#6b655b", muted: "#a49f92", paper: "#fffdf8", canvas: "#f7f4ec",
  subtle: "#f2ede2", line: "#d9d2c2", floor: "#e9e2d3", teal: "#155E56", tealMid: "#4f8a82", tealSoft: "#cfe1dd",
  ochre: "#d9a441", ochreSoft: "#f1dba6", clay: "#c8694a", claySoft: "#ecc0ad", box: "#d9b98a", green: "#45b07c",
}
const SKIN = ["#f0cfae", "#c99772", "#8d5f45", "#e2b58e"]
export const cast = {
  N: { shirt: c.teal, skin: SKIN[3], hair: "#b5562f", tail: true }, // the new person
  A: { shirt: c.ochre, skin: SKIN[2], hair: "#3d2c22" },
  B: { shirt: "#5c5f8a", skin: SKIN[0], hair: "#8a8377" },
  C: { shirt: "#8a4f6d", skin: SKIN[1], hair: "#2b2622" },
  M: { shirt: "#444e6b", skin: SKIN[2], hair: "#cfc8bb" },
  R: { shirt: "#3f6fa3", skin: SKIN[0], hair: "#e0b44c" },
}
export const r = (n) => Math.round(n * 10) / 10
const r3 = (n) => Math.round(n * 1000) / 1000
export function rng(seed) {
  let a = seed
  return () => {
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}
export const R = (x, y, w, h, fill, more = "") => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" ${more}/>`

// ---- film clock ---------------------------------------------------------------
// Every class runs on the film clock. Its own value is the value at second 0.
export const rules = []
let seq = 0
export const id = (stem) => `wf-${stem}${++seq}`
export function anim(name, frames, ease = "linear") {
  const f = frames.slice().sort((a, b) => a[0] - b[0])
  if (f[0][0] > 0) f.unshift([0, f[0][1]])
  if (f[f.length - 1][0] < T) f.push([T, f[f.length - 1][1]])
  rules.push(`.${name}{${f[0][1]};animation:${name} ${T}s ${ease} infinite}`)
  rules.push(`@keyframes ${name}{${f.map(([t, d]) => `${r3((t / T) * 100)}%{${d}}`).join("")}}`)
  return name
}
let K = 0 // the scene now being drawn
export const setScene = (k) => (K = k)
// One process builds several films: each film starts from an empty rule list.
export function reset() {
  rules.length = 0
  seq = 0
  K = 0
}
// Scene-local frames [second in the scene, declaration]. After the scene leaves
// the frame, the value goes back to its start, ready for the next loop.
export function sanim(stem, frames, ease = "linear") {
  const f = frames.map(([t, d]) => [Math.max(0, Math.min(T, K * L + t)), d])
  const end = K * L + L + 0.2
  if (end < T - 0.2) f.push([end, f[f.length - 1][1]], [end + 0.03, f[0][1]])
  return anim(id(stem), f, ease)
}
export function show(a, b = L + 1, fade = 0.3) {
  const fr = a <= 0 ? [[0, "opacity:1"]] : [[0, "opacity:0"], [a - fade, "opacity:0"], [a, "opacity:1"]]
  if (b < L) fr.push([b - fade, "opacity:1"], [b, "opacity:0"])
  return sanim("w", fr)
}
// A mover: [second, x, facing, opacity].
export const mover = (pts) => sanim("t", pts.map(([t, x, f = 1, o = 1]) => [t, `transform:translateX(${x}px) scaleX(${f});opacity:${o}`]))
// Pops up from nothing at second t (use with class wf-o).
export const pop = (t) => `${sanim("p", [[0, "transform:scale(0)"], [t, "transform:scale(0)"], [t + 0.22, "transform:scale(1.18)"], [t + 0.4, "transform:scale(1)"]])} wf-o`
export const jump = (stem, steps, decl) => sanim(stem, steps.flatMap(([t, v], i) => (i ? [[t - 0.03, decl(steps[i - 1][1])], [t, decl(v)]] : [[t, decl(v)]])))
