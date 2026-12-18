import type { ReactNode } from "react"

import { vars } from "@/components/tryout-library/css-vars"
import { bird, hill, layer, many, r1, rng, streak, wave } from "./kit"

// Write a Public Notice: a lighthouse on a green headland at sunset.

const DUSK_INK = "#1f4b47"
const TOP = "M346 452C366 392 408 366 442 334C474 304 524 292 582 290C680 286 780 276 860 268"
const xl = (y: number) => 540 + (7 * (292 - y)) / 132
const xr = (y: number) => 580 - (7 * (292 - y)) / 132
const stripe = (a: number, b: number) => (
  <path fill="#e4573d" d={`M${r1(xl(a))} ${a}H${r1(xr(a))}L${r1(xr(b))} ${b}H${r1(xl(b))}Z`} />
)

const LIGHTHOUSE = (
  <>
    <path fill="#fffbed" d="M540 292L547 160H573L580 292Z" />
    <path fill="#e9dfc6" d="M563 160H573L580 292H568Z" />
    {stripe(186, 210)}
    {stripe(238, 264)}
    <rect x="538" y="154" width="44" height="7" fill="#203633" />
    <circle className="lamp" cx="560" cy="141" r="16" fill="#fff3c4" />
    <rect x="549" y="128" width="22" height="26" fill="#ffe9a8" />
    <path d="M556.3 128v26M563.7 128v26" stroke="#203633" strokeWidth="1.4" />
    <path fill="#203633" d="M545 129L560 110L575 129Z" />
    <path d="M560 110v-9" stroke="#203633" strokeWidth="2" />
    <rect x="555" y="272" width="10" height="20" rx="5" fill="#203633" />
    <rect x="557.5" y="218" width="5" height="9" fill="#203633" />
    <rect x="590" y="262" width="46" height="29" fill="#fffbed" />
    <rect x="620" y="262" width="16" height="29" fill="#e9dfc6" />
    <path fill="#e4573d" d="M585 263L613 244L641 263Z" />
    <rect x="625" y="244" width="6" height="12" fill="#203633" />
    <rect className="glow" x="598" y="270" width="9" height="9" fill="#ffd261" />
    <rect x="616" y="273" width="8" height="18" fill="#203633" />
  </>
)

export function dusk(): ReactNode {
  const r = rng(311)
  const fg = wave(464, [[9, 180, 1], [4, 60, 0]])
  const glints = many(26, (i) => {
    const y = 352 + i * 5
    const w = 8 + r() * (24 + i * 1.8)
    const x = 255 + (r() - 0.5) * (22 + i * 2.6) - w / 2
    return <rect className="glint" style={vars({ "--j": i })} x={r1(x)} y={r1(y)} width={r1(w)} height="2.2" rx="1.1" fill={i % 3 ? "#f9d3b0" : "#f59a72"} />
  })
  return (
    <>
      {layer(0, <rect x="-60" y="-60" width="920" height="680" fill="#fbe3ca" />)}
      {layer(
        0.04,
        <g className="sunset">
          <circle cx="255" cy="340" r="176" fill="#f9d3b0" />
          <circle cx="255" cy="340" r="116" fill="#f7c09a" />
          <circle cx="255" cy="340" r="58" fill="#f2683f" />
        </g>,
      )}
      {layer(
        0.08,
        <>
          {streak(80, 212, 150, "#f7c09a", 90)}
          {streak(336, 150, 120, "#fff3e2", 70)}
          {streak(606, 206, 110, "#f7c09a", 100)}
          {streak(470, 96, 90, "#fff3e2", 60)}
          <g className="dstars" fill="#fffaf0">
            {many(9, () => <circle cx={r1(430 + r() * 370)} cy={r1(18 + r() * 110)} r={r1(1 + r() * 1.1)} />)}
          </g>
        </>,
      )}
      {layer(0.12, <g className="fly">{bird(384, 202, 0.8, DUSK_INK, 0)}{bird(416, 184, 0.65, DUSK_INK, 4)}</g>)}
      {layer(
        0.2,
        <>
          <rect x="-60" y="340" width="920" height="290" fill="#4e8085" />
          <rect x="-60" y="340" width="920" height="9" fill="#7ba59e" />
          <path fill="#c88d76" d="M-60 341V318C0 306 70 312 130 328L172 341Z" />
          {glints}
          <g className="bob" style={vars({ "--dur": "3s", "--amp": "1.4px" })}>
            <path fill={DUSK_INK} d="M104 346h31l-5 7h-21Z" />
            <path fill="#fff3e2" d="M119 318v26h-14Z" />
            <path fill="#f7c09a" d="M122 323v21h10Z" />
          </g>
        </>,
      )}
      {layer(
        0.5,
        <>
          <g className="beam">
            <path fill="#fff3c4" opacity=".5" d="M560 141L-90 52V196Z" />
            <path fill="#fff3c4" opacity=".34" d="M560 141L870 96V178Z" />
          </g>
          <path d={TOP} fill="none" stroke="#3b7f6c" strokeWidth="8" />
          <path fill={DUSK_INK} transform="translate(0 4)" d={"M318 640L" + TOP.slice(1) + "V640Z"} />
          {many(3, (i) => (
            <path className="glint" style={vars({ "--j": i * 3 })} d={`M${318 + i * 16} ${462 + i * 14}q9-8 18 0t18 0`} stroke="#e9f3ee" strokeWidth="3" fill="none" strokeLinecap="round" />
          ))}
          {LIGHTHOUSE}
        </>,
      )}
      {layer(
        1,
        <>
          {hill(fg, "#143a36")}
          {many(46, () => {
            const x = -50 + r() * 900
            const h = 10 + r() * 22
            const y = fg(x) + 3
            const t = (r() - 0.5) * 10
            return <path fill="#143a36" d={`M${r1(x - 3)} ${r1(y)}L${r1(x + t)} ${r1(y - h)}L${r1(x + 3)} ${r1(y)}Z`} />
          })}
        </>,
      )}
    </>
  )
}
