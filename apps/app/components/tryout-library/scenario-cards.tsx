import { ArrowUpRight, Clock } from "lucide-react"
import type { PointerEvent, ReactNode } from "react"

import { Button } from "@/components/ui/button"
import { viewBox, type Crop } from "@/components/tryout-library/art/crop"
import type { Scenario, ScenarioKey } from "@/components/tryout-library/content"
import { vars } from "@/components/tryout-library/css-vars"

export function Picture({ scenarioKey, crop, body, extra, className }: { scenarioKey: ScenarioKey; crop: Crop; body: ReactNode; extra?: ReactNode; className: string }) {
  return (
    <span className={className}>
      <svg className="scene" viewBox={viewBox(scenarioKey, crop)} preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">
        {body}
        {extra}
      </svg>
    </span>
  )
}

export function TypeLabel({ scenario }: { scenario: Scenario }) {
  return <span className="lab">{scenario.type}</span>
}

export function Time({ scenario }: { scenario: Scenario }) {
  return (
    <span className="time">
      <Clock aria-hidden="true" size={15} strokeWidth={1.8} />
      {scenario.time}
    </span>
  )
}

export function Skills({ scenario }: { scenario: Scenario }) {
  return (
    <span className="chips">
      {scenario.skills.map((skill) => (
        <span key={skill} className="chip">
          {skill}
        </span>
      ))}
    </span>
  )
}

const Arrow = () => (
  <span className="arrow" aria-hidden="true">
    <ArrowUpRight size={17} strokeWidth={1.8} />
  </span>
)

// Pointer parallax: the scene layers shift by their depth (library.css reads --mx and --my).
// The values go on each layer, not on the card: library.css registers them as not
// inherited, so a pointer move restyles about a dozen layers instead of every shape.
function setTilt(card: HTMLButtonElement, mx: string, my: string) {
  for (const layer of card.querySelectorAll<SVGGElement>(".L")) {
    layer.style.setProperty("--mx", mx)
    layer.style.setProperty("--my", my)
  }
}

function tilt(event: PointerEvent<HTMLButtonElement>) {
  const card = event.currentTarget
  const box = card.getBoundingClientRect()
  setTilt(card, (((event.clientX - box.left) / box.width) * 2 - 1).toFixed(3), (((event.clientY - box.top) / box.height) * 2 - 1).toFixed(3))
}

function untilt(event: PointerEvent<HTMLButtonElement>) {
  setTilt(event.currentTarget, "0", "0")
}

type CardProps = {
  scenario: Scenario
  body: ReactNode
  /** Seconds before the card's load motion starts. */
  at: number
  onOpen: (key: ScenarioKey, card: HTMLButtonElement) => void
}

export function FeatureCard({ scenario, body, wedge, at, onOpen }: CardProps & { wedge: ReactNode }) {
  return (
    <Button
      variant="quiet"
      className="card feature"
      aria-haspopup="dialog"
      data-scenario={scenario.key}
      style={vars({ "--at": at + "s" })}
      onClick={(event) => onOpen(scenario.key, event.currentTarget)}
      onPointerMove={tilt}
      onPointerLeave={untilt}
    >
      <Picture className="pic" scenarioKey={scenario.key} crop="wide" body={body} extra={wedge} />
      <span className="txt">
        <TypeLabel scenario={scenario} />
        <strong className="ttl">{scenario.title}</strong>
        <span className="desc">{scenario.description}</span>
        <span className="meta">
          <Time scenario={scenario} />
          <Skills scenario={scenario} />
        </span>
      </span>
      <Arrow />
    </Button>
  )
}

export function Tile({ scenario, body, at, onOpen }: CardProps) {
  return (
    <Button
      variant="quiet"
      className="card tile"
      aria-haspopup="dialog"
      data-scenario={scenario.key}
      style={vars({ "--at": at + "s" })}
      onClick={(event) => onOpen(scenario.key, event.currentTarget)}
      onPointerMove={tilt}
      onPointerLeave={untilt}
    >
      <Picture className="pic" scenarioKey={scenario.key} crop="tile" body={body} />
      <Arrow />
      <span className="txt">
        <span className="row">
          <TypeLabel scenario={scenario} />
          <Time scenario={scenario} />
        </span>
        <strong className="ttl">{scenario.title}</strong>
        <span className="desc">{scenario.description}</span>
        <Skills scenario={scenario} />
      </span>
    </Button>
  )
}
