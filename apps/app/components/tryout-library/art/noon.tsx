import { Fragment, type ReactNode } from "react"

import { vars } from "@/components/tryout-library/css-vars"
import { INK, bird, cloud, hill, layer, many, r1, rng, wave, type Curve } from "./kit"

// Write a Customer FAQ: a question balloon and an answer balloon over green hills.

function frond(x: number, y: number, len: number, ang: number, fill: string, j: number) {
  const n = 14
  const rad = (a: number) => (a * Math.PI) / 180
  const bend = ang >= 0 ? 4.4 : -4.4
  let px = x
  let py = y
  let a = ang
  const pts: [number, number, number][] = [[x, y, ang]]
  for (let i = 0; i < n; i++) {
    a += bend
    px += (Math.sin(rad(a)) * len) / n
    py -= (Math.cos(rad(a)) * len) / n
    pts.push([px, py, a])
  }
  return (
    <g className="sway" style={vars({ "--ox": `${x}px ${y}px`, "--j": j })}>
      <path d={"M" + pts.map((p) => r1(p[0]) + " " + r1(p[1])).join("L")} fill="none" stroke={fill} strokeWidth="3" strokeLinecap="round" />
      {pts.slice(1).map(([qx, qy, qa], i) => {
        const s = (1 - i / n) * len * 0.17 + 3
        return [-1, 1].map((side) => (
          <ellipse
            key={i + ":" + side}
            cx={r1(qx)}
            cy={r1(qy)}
            rx={r1(s)}
            ry={r1(s * 0.3)}
            transform={`rotate(${r1(qa - 90 + side * 60)} ${r1(qx)} ${r1(qy)}) translate(${r1(s * 0.9)} 0)`}
            fill={fill}
          />
        ))
      })}
    </g>
  )
}

type Balloon = { x: number; y: number; w: number; h: number; rx: number; c1: string; c2: string; face: ReactNode; dur: number; amp: number }

function balloon({ x, y, w, h, rx, c1, c2, face, dur, amp }: Balloon) {
  const cx = x + w / 2
  const by = y + h + h * 0.44
  const bw = w * 0.2
  const bh = w * 0.14
  return (
    <g className="lift">
      <g className="bob" style={vars({ "--dur": dur + "s", "--amp": amp + "px" })}>
        <path
          stroke="#203633"
          strokeWidth="1.5"
          fill="none"
          d={`M${r1(x + w * 0.2)} ${r1(y + h - 5)}L${r1(cx - bw / 2 + 3)} ${r1(by)}M${r1(x + w * 0.8)} ${r1(y + h - 5)}L${r1(cx + bw / 2 - 3)} ${r1(by)}`}
        />
        <rect x={x} y={y} width={w} height={h} rx={rx} fill={c2} />
        <rect x={x} y={y} width={r1(w * 0.76)} height={h} rx={rx} fill={c1} />
        <path fill={c1} d={`M${r1(cx - w * 0.14)} ${r1(y + h - 2)}L${r1(cx - w * 0.03)} ${r1(y + h + h * 0.2)}L${r1(cx + w * 0.1)} ${r1(y + h - 2)}Z`} />
        {face}
        <rect x={r1(cx - bw / 2)} y={r1(by)} width={r1(bw)} height={r1(bh)} rx="3" fill="#8c5a3a" />
        <rect x={r1(cx - bw / 2 - 2)} y={r1(by - 2)} width={r1(bw + 4)} height="4.5" rx="2" fill="#6e4329" />
      </g>
    </g>
  )
}

const QUESTION = (
  <>
    <path d="M278 146c0-26 42-26 42 0 0 18-21 15-21 31" fill="none" stroke="#fffbed" strokeWidth="11" strokeLinecap="round" />
    <circle cx="299" cy="197" r="6.5" fill="#fffbed" />
  </>
)
const ANSWER = <path d="M474 224h56M474 240h56M474 256h34" stroke="#203633" strokeWidth="5.5" strokeLinecap="round" />
const FRONDS: [number, number, number[], number[]][] = [
  [176, 528, [-30, -13, 4, 21, 38], [150, 196, 214, 186, 140]],
  [628, 532, [-38, -21, -4, 13, 30], [140, 188, 212, 194, 150]],
  [30, 524, [-16, 6, 28], [190, 220, 170]],
  [776, 528, [-28, -6, 16], [170, 216, 190]],
]

export function noon(): ReactNode {
  const r = rng(77)
  const f1 = wave(322, [[16, 420, 0.4], [5, 110, 2]])
  const f2 = wave(344, [[12, 300, 2.2], [4, 90, 0]])
  const f3 = wave(370, [[13, 340, 1.2], [3, 80, 2]])
  const f4 = wave(402, [[10, 260, 3]])
  const f5 = wave(446, [[12, 320, 0.5]])
  const trees = (f: Curve, c: string, n: number, s: number) =>
    many(n, () => {
      const x = -40 + r() * 880
      const k = s * (0.7 + r() * 0.6)
      const y = f(x) + 2
      return (
        <>
          <rect x={r1(x - 1)} y={r1(y - k)} width="2" height={r1(k)} fill={c} />
          <circle cx={r1(x)} cy={r1(y - k * 1.3)} r={r1(k * 0.78)} fill={c} />
        </>
      )
    })
  return (
    <>
      {layer(0, <rect x="-60" y="-60" width="920" height="680" fill="#cfe2f7" />)}
      {layer(
        0.05,
        <>
          {cloud(60, 172, 1.15, "#fffdf8", 80)}
          {cloud(520, 96, 0.8, "#fffdf8", 60)}
          {cloud(610, 290, 0.9, "#eef5fc", 100)}
          {cloud(-40, 262, 0.7, "#eef5fc", 70)}
          {cloud(330, 300, 0.6, "#fffdf8", 90)}
        </>,
      )}
      {layer(0.1, balloon({ x: 622, y: 150, w: 46, h: 33, rx: 11, c1: "#fffdf8", c2: "#dfe8f2", face: null, dur: 9, amp: 4 }))}
      {layer(0.16, hill(f1, "#a9c6e8"))}
      {layer(0.22, <>{hill(f2, "#8fbdb3")}{trees(f2, "#8fbdb3", 26, 7)}</>)}
      {layer(0.3, <>{hill(f3, "#62a788")}{trees(f3, "#4f9a7c", 20, 10)}</>)}
      {layer(0.34, balloon({ x: 452, y: 200, w: 112, h: 80, rx: 27, c1: "#ffd261", c2: "#f0b537", face: ANSWER, dur: 8, amp: 7 }))}
      {layer(0.44, <>{hill(f4, "#3f8f70")}{trees(f4, "#2f7a60", 12, 14)}</>)}
      {layer(0.5, balloon({ x: 232, y: 106, w: 152, h: 112, rx: 38, c1: "#f77958", c2: "#e2553d", face: QUESTION, dur: 7, amp: 9 }))}
      {layer(0.12, <g className="fly">{bird(120, 120, 0.8, "#203633", 1)}{bird(150, 134, 0.65, "#203633", 4)}</g>)}
      {layer(0.7, hill(f5, "#155e56"))}
      {layer(
        1,
        FRONDS.map(([x, y, angles, lengths], k) => (
          <Fragment key={x + "," + y}>{angles.map((a, i) => <Fragment key={a + ":" + lengths[i]}>{frond(x + i * 5, y, lengths[i], a, INK, k + i * 0.7)}</Fragment>)}</Fragment>
        )),
      )}
    </>
  )
}
