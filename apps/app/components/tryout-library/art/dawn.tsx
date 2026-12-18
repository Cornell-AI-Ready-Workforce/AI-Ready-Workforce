import { Fragment, type ReactNode } from "react"

import { vars } from "@/components/tryout-library/css-vars"
import { INK, bird, fir, firs, hill, layer, litCloud, many, r1, rng, streak, wave, type Curve } from "./kit"

// Recovery Day: sunrise over a river city, with Mt Hood, an arch bridge and firs.

const TOWERS: [number, number, number, "f" | "s" | "p" | "r"][] = [
  [268, 14, 30, "f"], [284, 10, 44, "s"], [296, 16, 26, "r"], [314, 12, 62, "p"], [328, 18, 40, "f"], [348, 11, 52, "s"],
  [361, 20, 34, "f"], [383, 13, 70, "p"], [398, 17, 46, "r"], [417, 12, 58, "s"], [431, 22, 36, "f"], [455, 13, 50, "p"],
  [470, 18, 30, "f"], [490, 11, 42, "s"], [503, 16, 24, "r"], [521, 12, 34, "f"],
]
const BANDS: [string, number][] = [["#f2c79c", -60], ["#f5d1a4", 40], ["#f8dba8", 110], ["#f9e2b5", 190], ["#fbe9c6", 270]]
const FLOCK = [[0, 0], [-14, -9], [14, -9], [-27, -17], [27, -17], [-39, -24], [39, -24]]
const LEFT_FIRS: [number[], number[]] = [[-24, 8, 44, 80, 114, 150, 178, 206, 238], [300, 262, 284, 232, 250, 196, 150, 118, 84]]
const RIGHT_FIRS: [number[], number[]] = [[824, 792, 756, 722, 690, 652, 624, 596, 566], [214, 246, 198, 230, 186, 170, 140, 112, 86]]

function skyline(r: () => number) {
  const base = 352
  const windows: { x: number; y: number }[] = []
  const towers = TOWERS.map(([x, wd, h, top], i) => {
    const y = base - h
    for (let yy = y + 5; yy < base - 6; yy += 7)
      for (let xx = x + 2.5; xx < x + wd * 0.62; xx += 4.5) if (r() < 0.42) windows.push({ x: r1(xx), y: yy })
    return (
      <Fragment key={i}>
        <rect x={x} y={y} width={wd} height={h} fill="#3f7a74" />
        <rect x={x + wd * 0.68} y={y} width={r1(wd * 0.32)} height={h} fill="#86ad9d" />
        {top === "s" ? <rect x={r1(x + wd * 0.2)} y={y - 6} width={r1(wd * 0.6)} height="6" fill="#3f7a74" /> : null}
        {top === "p" ? <path fill="#3f7a74" d={`M${r1(x + wd * 0.3)} ${y}L${r1(x + wd / 2)} ${y - 16}L${r1(x + wd * 0.7)} ${y}Z`} /> : null}
        {top === "r" ? <path fill="#3f7a74" d={`M${x} ${y}L${x + wd} ${y - 7}V${y}Z`} /> : null}
      </Fragment>
    )
  })
  return (
    <>
      {towers}
      <g className="wins">
        {windows.map((w, k) => (
          <rect key={k} className="win" style={vars({ "--j": k })} x={w.x} y={w.y} width="2" height="3" fill="#ffd98a" />
        ))}
      </g>
    </>
  )
}

function fringe(r: () => number, f: Curve, fill: string, n: number, a: number, b: number) {
  return many(n, (i) => {
    const x = -50 + i * (900 / n) + r() * 6
    const h = a + r() * (b - a)
    const y = f(x) + 2
    return <path fill={fill} d={`M${r1(x - h * 0.3)} ${r1(y)}L${r1(x)} ${r1(y - h)}L${r1(x + h * 0.3)} ${r1(y)}Z`} />
  })
}

function mist(y: number, x: number, w: number, fill: string, dur: number, opacity: number) {
  return (
    <g className="drift mist" style={vars({ "--dur": dur + "s" })}>
      <rect x={x} y={y} width={w} height="7" rx="3.5" fill={fill} opacity={opacity} />
    </g>
  )
}

const yArch = (x: number) => {
  const t = (x - 240) / 320
  return 352 - 312 * t * (1 - t)
}

function bridge() {
  return (
    <g fill="#144944" stroke="#144944">
      <rect x="96" y="349" width="608" height="5" stroke="none" />
      <path d="M240 352Q400 196 560 352" fill="none" strokeWidth="5" />
      <path d="M252 346Q400 210 548 346" fill="none" strokeWidth="1.6" />
      {many(25, (i) => {
        const x = 252 + i * 12.33
        return <path d={`M${r1(x)} ${r1(yArch(x))}V350`} strokeWidth="1.2" />
      })}
      {[236, 556].map((x) => <rect key={x} x={x} y="338" width="9" height="40" stroke="none" />)}
      {[150, 644].map((x) => <rect key={x} x={x} y="352" width="6" height="20" stroke="none" />)}
    </g>
  )
}

const TRAM = (
  <g className="tram">
    <rect x="0" y="339" width="30" height="10" rx="2.5" fill="#f68552" />
    <rect x="3" y="341.5" width="24" height="3.2" rx="1" fill="#fff1d8" />
    <rect x="0" y="346.5" width="30" height="1.6" fill="#b9725f" />
    <path d="M15 339V334M9 334H21" stroke="#144944" strokeWidth="1" />
  </g>
)

const BOAT = (
  <g className="sail">
    <g className="bob" style={vars({ "--dur": "3.4s", "--amp": "1.3px" })}>
      <path fill={INK} d="M486 404h30l-5 6h-20Z" />
      <path fill="#fff4dc" d="M500 370v32h-16Z" />
      <path fill="#f6a071" d="M503 376v26h12Z" />
      <path d="M501 369v35" stroke={INK} strokeWidth="1.2" />
    </g>
  </g>
)

function ridgePath(ridge: Curve) {
  let d = "M-60 " + r1(ridge(-60))
  for (let x = -50; x <= 380; x += 10) d += "L" + x + " " + r1(ridge(x) - Math.max(0, 60 - Math.abs(x - 150) * 0.4))
  return d + "L420 330V620H-60Z"
}

/** The scene, and the dark fir wedge that the feature card puts its text on. */
export function dawn(): { body: ReactNode; wedge: ReactNode } {
  const r = rng(158)
  const ridge = wave(300, [[10, 200, 1.8], [5, 70, 0.3]])
  const far = wave(306, [[9, 330, 0.6], [4, 90, 2]])
  const m1 = wave(324, [[8, 260, 2.4], [3, 70, 0.4]])
  const m2 = wave(340, [[7, 210, 4], [3, 60, 1]])
  const fg = wave(452, [[12, 300, 1]])
  // The order of the r() calls fixes the picture; keep it.
  const glints = many(30, (i) => {
    const y = 364 + i * 4.6
    const w = 10 + r() * (28 + i * 1.7)
    const x = 400 + (r() - 0.5) * (26 + i * 2.4) - w / 2
    return <rect className="glint" style={vars({ "--j": i })} x={r1(x)} y={r1(y)} width={r1(w)} height="2.2" rx="1.1" fill={i % 4 ? "#fbe7c0" : "#f6a071"} />
  })
  const wedge = layer(
    1.15,
    <>
      <path fill={INK} d="M-60 -60H176L196 160L222 400L240 620H-60Z" />
      {many(15, (i) => {
        const y = -50 + i * 44 + r() * 14
        const x = 176 + (y + 60) * 0.094
        return fir(r1(x - 4 + r() * 10), y + 80, 64 + r() * 84, INK)
      })}
    </>,
  )
  const body = (
    <>
      {layer(0, BANDS.map(([c, y]) => <rect key={y} x="-60" y={y} width="920" height={640 - y} fill={c} />))}
      {layer(0.02, <path fill="#fff7e6" opacity=".9" d="M676 52a17 17 0 1 0 15 25a13.5 13.5 0 1 1-15-25Z" />)}
      {layer(
        0.04,
        <g className="sun">
          <circle cx="400" cy="246" r="160" fill="#fae3b6" opacity=".75" />
          <circle cx="400" cy="246" r="108" fill="#fcecca" />
          <circle cx="400" cy="246" r="60" fill="#f68552" />
        </g>,
      )}
      {layer(
        0.07,
        <>
          {litCloud(300, 118, 0.8, 90)}
          {litCloud(560, 92, 0.7, 70)}
          {streak(330, 66, 110, "#fff3d4", 110)}
          {litCloud(650, 212, 0.55, 60)}
          {streak(470, 206, 80, "#fff3d4", 85)}
        </>,
      )}
      {layer(0.1, <path fill="#e3ad8f" d={ridgePath(ridge)} />)}
      {layer(
        0.14,
        <>
          <path fill="#dc957c" d="M418 334L498 262L528 242L552 196L574 158L588 140L604 160L630 205L668 248L748 334Z" />
          <path fill="#b9725f" d="M588 140L604 160L630 205L668 248L748 334H604L594 250L582 200Z" />
          <path fill="#fff4dc" d="M588 140L604 160L622 194L610 186L604 206L594 184L586 208L578 186L566 202L561 181L574 158Z" />
          <path fill="#fbd9b8" d="M574 158L588 140L582 200L594 250L548 262L560 220Z" opacity=".35" />
          {hill(far, "#c98c78")}
        </>,
      )}
      {layer(0.12, <g className="fly">{FLOCK.map(([dx, dy], i) => <Fragment key={dx + "," + dy}>{bird(r1(500 + dx), r1(176 + dy), i ? 0.66 : 0.78, INK, i)}</Fragment>)}</g>)}
      {layer(0.18, <>{mist(300, 40, 320, "#fdf0d8", 48, 0.7)}{mist(312, 470, 260, "#fdf0d8", 62, 0.6)}</>)}
      {layer(0.22, <>{hill(m1, "#8aa893")}{fringe(r, m1, "#8aa893", 120, 5, 11)}</>)}
      {layer(0.26, <>{mist(330, -20, 260, "#f3ead2", 54, 0.65)}{mist(326, 520, 300, "#f3ead2", 44, 0.55)}</>)}
      {layer(0.3, <>{hill(m2, "#5d8a7b")}{fringe(r, m2, "#5d8a7b", 110, 7, 15)}{skyline(r)}</>)}
      {layer(
        0.36,
        <>
          <rect x="-60" y="356" width="920" height="270" fill="#a9c8b0" />
          <rect x="-60" y="352" width="920" height="6" fill="#2b6a60" />
          <path d="M244 360Q400 498 556 360" fill="none" stroke="#86ad9d" strokeWidth="4" opacity=".55" />
          <path d="M256 360Q400 482 544 360" fill="none" stroke="#86ad9d" strokeWidth="1.4" opacity=".5" />
          {glints}
          {BOAT}
          {bridge()}
          {TRAM}
        </>,
      )}
      {layer(
        0.55,
        <>
          <path fill="#1d5a52" d="M-60 322C40 318 150 338 232 374L262 404L-60 440Z" />
          <path fill="#1d5a52" d="M860 318C770 316 660 338 572 374L540 404L860 440Z" />
          {many(9, (i) => (
            <>
              {fir(-34 + i * 27, 330 + i * 4.4, 38 + r() * 50, "#1d5a52", "#3f7a6a", 1)}
              {fir(834 - i * 27, 326 + i * 4.6, 38 + r() * 50, "#1d5a52", "#3f7a6a", -1)}
            </>
          ))}
        </>,
      )}
      {layer(
        1,
        <>
          {hill(fg, INK)}
          {firs(LEFT_FIRS[0], LEFT_FIRS[1], fg, INK, "#1d5a52", 1)}
          {firs(RIGHT_FIRS[0], RIGHT_FIRS[1], fg, INK, "#1d5a52", -1)}
        </>,
      )}
    </>
  )
  return { body, wedge }
}
