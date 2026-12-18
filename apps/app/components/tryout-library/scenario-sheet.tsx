"use client"

import { Check, Link2, X } from "lucide-react"
import { useRef, useState, type ReactNode } from "react"

import { Button } from "@/components/ui/button"
import { buttonVariants } from "@/components/ui/button-variants"
import { Picture, Skills, Time, TypeLabel } from "@/components/tryout-library/scenario-cards"
import { LIBRARY_TEXT, type Scenario } from "@/components/tryout-library/content"

type CopyState = { status: "idle" | "copied" } | { status: "failed"; link: string }

const initials = (name: string) => name.split(" ").map((word) => word[0]).join("")

export function ScenarioSheet({ scenario, body, onClose }: { scenario: Scenario; body: ReactNode; onClose: () => void }) {
  const [copy, setCopy] = useState<CopyState>({ status: "idle" })
  const reset = useRef<number | undefined>(undefined)
  const { sheet } = scenario
  const entryPath = "/tryout/" + scenario.key

  async function copyLink() {
    const link = window.location.origin + entryPath
    window.clearTimeout(reset.current)
    try {
      await navigator.clipboard.writeText(link)
      setCopy({ status: "copied" })
      reset.current = window.setTimeout(() => setCopy({ status: "idle" }), 2400)
    } catch {
      setCopy({ status: "failed", link })
    }
  }

  return (
    <>
      <Picture className="spic" scenarioKey={scenario.key} crop="tall" body={body} />
      <div className={scenario.full ? "sbody full" : "sbody"}>
        <Button variant="quiet" size="icon" className="x" aria-label={LIBRARY_TEXT.close} onClick={onClose}>
          <X aria-hidden="true" />
        </Button>
        <TypeLabel scenario={scenario} />
        <h2 id="tl-sheet-title">{scenario.title}</h2>
        <p className="sdesc">{scenario.description}</p>
        <div className="meta">
          <Time scenario={scenario} />
          <Skills scenario={scenario} />
        </div>
        <div className="req">
          <div className="who">
            <span className="av" aria-hidden="true">
              {initials(sheet.from)}
            </span>
            <span>
              <strong>{sheet.from}</strong>
              <small>{sheet.sender}</small>
            </span>
          </div>
          <p className="subj">{sheet.subject}</p>
          <p className="q">{sheet.request}</p>
        </div>
        <dl>
          <dt>{LIBRARY_TEXT.handIn}</dt>
          <dd>
            {sheet.handIn.map((item) => (
              <span key={item}>{item}</span>
            ))}
          </dd>
          <dt>{LIBRARY_TEXT.files}</dt>
          <dd>
            {sheet.files.map((item) => (
              <span key={item}>{item}</span>
            ))}
          </dd>
        </dl>
        {sheet.note ? <p className="note">{sheet.note}</p> : null}
        <div className="acts">
          {/* A plain link: a visit to the entry path creates the participant, so nothing may prefetch it. */}
          <a className={buttonVariants({ variant: "primary", size: "portal-lg", className: "begin" })} href={entryPath}>
            {LIBRARY_TEXT.begin}
          </a>
          <Button variant="ghost" size="portal-lg" className="copy" onClick={copyLink}>
            {copy.status === "copied" ? <Check aria-hidden="true" /> : <Link2 aria-hidden="true" />}
            {copy.status === "copied" ? LIBRARY_TEXT.linkCopied : LIBRARY_TEXT.copyLink}
          </Button>
        </div>
        <p className="copied" role="status">
          {copy.status === "failed" ? `${LIBRARY_TEXT.copyFailed} ${copy.link}` : copy.status === "copied" ? LIBRARY_TEXT.linkCopied : ""}
        </p>
      </div>
    </>
  )
}
