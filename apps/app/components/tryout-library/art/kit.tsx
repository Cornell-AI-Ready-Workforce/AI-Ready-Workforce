import { Fragment, type CSSProperties, type ReactNode } from "react"

// Shared drawing helpers for the scenario pictures. The pictures are flat
// illustrations drawn in an 800 x 500 view box; each layer carries a depth
// (--d) that the page's load motion and pointer parallax read (library.css).

/** The dark fir green of the Recovery Day card. library.css repeats it as --tl-ink. */
export const INK = "#0f3d37"

export type Curve = (x: number) => number

export const many = (n: number, f: (i: number) => ReactNode): ReactNode[] =>
  Array.from({ length: n }, (_, i) => <Fragment key={i}>{f(i)}</Fragment>)

/** Seeded generator, so the server and every visit draw the same picture. */
export function rng(seed: number): () => number {
  let s = seed
  return () => (s = (s * 16807) % 2147483647) / 2147483647
}

export const r1 = (n: number) => Math.round(n * 10) / 10

export const wave = (y0: number, cs: [number, number, number][]): Curve => (x) =>
  y0 + cs.reduce((a, [amp, width, phase]) => a + amp * Math.sin((x / width) * 6.2832 + phase), 0)

/** CSS custom properties for motion depth and stagger (DESIGN.md, public library page). */
export const vars = (v: Record<string, string | number>) => v as CSSProperties

export function hill(f: Curve, fill: string) {
  let d = "M-60 " + r1(f(-60))
  for (let x = -50; x <= 860; x += 10) d += "L" + x + " " + r1(f(x))
  return <path fill={fill} d={d + "V620H-60Z"} />
}

export function layer(depth: number, body: ReactNode, cls = "") {
  return (
    <g className={cls ? "L " + cls : "L"} style={vars({ "--d": depth })}>
      {body}
    </g>
  )
}

/** A fir; with lit, the half that faces the sun (side 1 = right) gets the lit colour. */
export function fir(x: number, y: number, h: number, fill: string, lit?: string, side = 1) {
  const n = 6
  const w = h * 0.36
  const left: [number, number][] = []
  const right: [number, number][] = []
  for (let t = 1; t <= n; t++) {
    const yy = y - h + (h * 0.9 * t) / n
    const ww = (w * (0.22 + (0.78 * t) / n)) / 2
    const e = h * 0.03
    left.push([x - ww, yy], [x - ww * 0.42, yy - e])
    right.push([x + ww * 0.42, yy - e], [x + ww, yy])
  }
  const tw = Math.max(1.2, h * 0.022)
  const pts = (a: [number, number][]) => a.map((p) => "L" + r1(p[0]) + " " + r1(p[1])).join("")
  const rightUp: [number, number][] = []
  for (let i = right.length - 2; i >= 0; i -= 2) rightUp.push(right[i], right[i + 1])
  const top = "M" + r1(x) + " " + r1(y - h)
  const body =
    top + pts(left) + "L" + r1(x - tw) + " " + r1(y - h * 0.1) + "V" + r1(y) + "H" + r1(x + tw) + "V" + r1(y - h * 0.1) + pts(rightUp) + "Z"
  return (
    <>
      <path fill={fill} d={body} />
      {lit ? <path fill={lit} d={top + pts(side > 0 ? right : left) + "L" + r1(x) + " " + r1(y - h * 0.1) + "Z"} /> : null}
    </>
  )
}

export function firs(xs: number[], hs: number[], f: Curve, fill: string, lit?: string, side = 1) {
  return xs.map((x, i) => <Fragment key={x + ":" + hs[i]}>{fir(x, f(x) + 8, hs[i], fill, lit, side)}</Fragment>)
}

const CLOUD = "h150a14 14 0 0 0-14-16h-8a30 30 0 0 0-52-14a22 22 0 0 0-36 8a18 18 0 0 0-26 8a12 12 0 0 0-14 14Z"

export function cloud(x: number, y: number, s: number, fill: string, dur = 70) {
  return (
    <g className="drift" style={vars({ "--dur": dur + "s" })}>
      <path transform={`translate(${x} ${y}) scale(${s})`} fill={fill} d={"M0 0" + CLOUD} />
    </g>
  )
}

/** A cloud with a warm, sunlit underside. */
export function litCloud(x: number, y: number, s: number, dur: number) {
  return (
    <g className="drift" style={vars({ "--dur": dur + "s" })}>
      <g transform={`translate(${x} ${y}) scale(${s})`}>
        <path fill="#f6b48c" d="M-6 4h162a14 14 0 0 0-14-16h-8a30 30 0 0 0-52-14a22 22 0 0 0-36 8a18 18 0 0 0-26 8a12 12 0 0 0-14 14Z" />
        <path fill="#fff1d8" d={"M0 -2" + CLOUD} />
      </g>
    </g>
  )
}

export function streak(x: number, y: number, w: number, fill: string, dur = 80) {
  return (
    <g className="drift" style={vars({ "--dur": dur + "s" })}>
      <path fill={fill} d={`M${x} ${y}q${w / 2} ${-w * 0.12} ${w} 0q${-w / 2} ${w * 0.05} ${-w} 0Z`} />
    </g>
  )
}

export function bird(x: number, y: number, s: number, color: string, j: number) {
  return (
    <g transform={`translate(${x} ${y}) scale(${s})`}>
      <path
        className="flap"
        style={vars({ "--j": j })}
        d="M-10 0q5-8 10 0q5-8 10 0"
        fill="none"
        stroke={color}
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </g>
  )
}

