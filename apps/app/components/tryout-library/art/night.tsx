import type { ReactNode } from "react"

import { vars } from "@/components/tryout-library/css-vars"
import { firs, hill, layer, many, r1, rng, wave } from "./kit"

// Review Customer Complaints: an observatory under a night sky with a constellation.

const SKY = "#252246"
const NIGHT_INK = "#1a1736"
const RING = Array.from({ length: 7 }, (_, k) => {
  const a = ((-90 + (k * 360) / 7) * Math.PI) / 180
  return [r1(330 + 52 * Math.cos(a)), r1(176 + 52 * Math.sin(a))]
})
const HANDLE = [[384, 258], [410, 288]]

export function night(): ReactNode {
  const r = rng(912)
  const far = wave(328, [[14, 260, 1], [5, 80, 0]])
  const mid = wave(352, [[16, 300, 2.5]])
  const near = wave(408, [[14, 220, 0.8]])
  const star = (x: number, y: number, rad: number) => (
    <circle className="star" style={vars({ "--t": r1(2 + r() * 3.2) + "s", "--dl": "-" + r1(r() * 5) + "s" })} cx={x} cy={y} r={rad} />
  )
  const stars = many(48, () => {
    let x: number
    let y: number
    do {
      x = -30 + r() * 860
      y = -30 + r() * 320
    } while (Math.hypot(x - 606, y - 140) < 46 || Math.hypot(x - 330, y - 176) < 70)
    return star(r1(x), r1(y), r1(0.8 + r() * 1.3))
  })
  const extra = [star(318, 168, 1.5), star(344, 188, 1.2), star(326, 196, 1)]
  const t = r1(mid(520) + 4) - 44
  return (
    <>
      {layer(
        0,
        <>
          <rect x="-60" y="-60" width="920" height="680" fill={SKY} />
          <ellipse cx="400" cy="372" rx="560" ry="150" fill="#2e2a57" />
          <ellipse cx="400" cy="372" rx="430" ry="92" fill="#3a356d" />
        </>,
      )}
      {layer(
        0.03,
        <>
          <g fill="#fff3c4">
            {stars}
            {extra[0]}
            {extra[1]}
            {extra[2]}
          </g>
          <path className="shoot" pathLength="1" d="M430 40L548 92" fill="none" stroke="#fff3c4" strokeWidth="2" strokeLinecap="round" />
        </>,
      )}
      {layer(
        0.06,
        <>
          <circle cx="606" cy="140" r="30" fill="#f7e7b8" />
          <circle cx="619" cy="131" r="27" fill={SKY} />
        </>,
      )}
      {layer(
        0.1,
        <g className="cst">
          <path className="pl draw" pathLength="1" fill="none" stroke="#ffd261" strokeWidth="1.5" strokeLinejoin="round" d={"M" + RING.map((p) => p.join(" ")).join("L") + "Z"} />
          <path className="pl draw" style={vars({ "--j": 30 })} pathLength="1" fill="none" stroke="#ffd261" strokeWidth="1.5" d={`M${RING[3].join(" ")}L${HANDLE[0].join(" ")}L${HANDLE[1].join(" ")}`} />
          {[...RING, ...HANDLE].map((p, i) => <circle key={i} className="cstar" cx={p[0]} cy={p[1]} r="2.9" fill="#ffd261" />)}
        </g>,
      )}
      {layer(0.2, hill(far, "#3d3872"))}
      {layer(
        0.4,
        <>
          {hill(mid, "#2c2856")}
          <rect x="-4" y="-58" width="8" height="42" rx="2" transform={`translate(520 ${t}) rotate(-42)`} fill="#f7e7b8" />
          <path fill="#e6e0f8" d={`M478 ${t}a42 42 0 0 1 84 0Z`} />
          <path fill="#cdc4ee" d={`M520 ${t - 42}a42 42 0 0 1 42 42H520Z`} />
          <path d="M-6 0V-42H6V0Z" transform={`translate(520 ${t}) rotate(-42)`} fill={SKY} />
          <rect x="480" y={t} width="80" height="46" fill="#cfc7ef" />
          <rect x="524" y={t} width="36" height="46" fill="#b5aae2" />
          <rect x="476" y={t - 2} width="88" height="6" fill="#9d90d6" />
          <path className="glow" fill="#ffd261" d={`M513 ${t + 46}v-15a7 7 0 0 1 14 0v15Z`} />
          <rect className="glow" x="492" y={t + 16} width="8" height="10" fill="#ffd261" />
          <rect x="540" y={t + 16} width="8" height="10" fill="#f0bd4a" />
        </>,
      )}
      {layer(
        1,
        <>
          {hill(near, NIGHT_INK)}
          {firs([-22, 18, 58, 98, 134, 170, 200, 232, 262], [224, 262, 204, 244, 184, 150, 112, 170, 92], near, NIGHT_INK)}
          {firs([640, 668, 700, 735, 770, 805], [122, 162, 104, 222, 252, 204], near, NIGHT_INK)}
        </>,
      )}
    </>
  )
}
