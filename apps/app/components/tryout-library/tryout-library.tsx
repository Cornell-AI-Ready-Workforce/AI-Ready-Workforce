"use client"

import { useRef, useState } from "react"
import { flushSync } from "react-dom"

import { BrandMark } from "@/components/brand-mark"
import type { SceneArt } from "@/components/tryout-library/art/scenes"
import { FeatureCard, Tile } from "@/components/tryout-library/scenario-cards"
import { ScenarioSheet } from "@/components/tryout-library/scenario-sheet"
import { LIBRARY_TEXT, SCENARIOS, type ScenarioKey } from "@/components/tryout-library/content"

import "./library.css"

const PIC = "tl-pic"

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches

export function TryoutLibrary({ art }: { art: SceneArt }) {
  const [openKey, setOpenKey] = useState<ScenarioKey | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const lastCard = useRef<HTMLButtonElement | null>(null)
  const [feature, ...practice] = SCENARIOS
  const open = openKey ? SCENARIOS.find((s) => s.key === openKey) : undefined

  const sheetPic = () => dialog.current?.querySelector<HTMLElement>(".spic") ?? null
  const cardPic = () => (lastCard.current?.isConnected ? lastCard.current.querySelector<HTMLElement>(".pic") : null)

  // Opening and closing morph the card picture into the sheet picture with a
  // view transition where the browser has one; otherwise the sheet just opens.
  function openSheet(key: ScenarioKey, card: HTMLButtonElement) {
    lastCard.current = card
    const mount = () => {
      flushSync(() => setOpenKey(key))
      dialog.current?.showModal()
    }
    const pic = cardPic()
    if (!document.startViewTransition || reducedMotion() || !pic) {
      mount()
      return
    }
    pic.style.viewTransitionName = PIC
    const transition = document.startViewTransition(() => {
      pic.style.viewTransitionName = ""
      mount()
      const target = sheetPic()
      if (target) target.style.viewTransitionName = PIC
    })
    void transition.finished.finally(() => {
      const target = sheetPic()
      if (target) target.style.viewTransitionName = ""
    })
  }

  function closeSheet() {
    const node = dialog.current
    if (!node?.open) return
    const card = lastCard.current
    const unmount = () => {
      node.close()
      flushSync(() => setOpenKey(null))
    }
    const pic = cardPic()
    const from = sheetPic()
    if (!document.startViewTransition || reducedMotion() || !pic || !from) {
      unmount()
      card?.focus({ preventScroll: true })
      return
    }
    from.style.viewTransitionName = PIC
    const transition = document.startViewTransition(() => {
      from.style.viewTransitionName = ""
      unmount()
      pic.style.viewTransitionName = PIC
    })
    void transition.finished.finally(() => {
      pic.style.viewTransitionName = ""
      card?.focus({ preventScroll: true })
    })
  }

  return (
    <div className="tl" data-register="candidate">
      <header>
        <div className="wrap bar">
          <span className="brand">
            <BrandMark bare className="size-8" />
            {LIBRARY_TEXT.brand}
          </span>
        </div>
      </header>
      <main className="wrap">
        <h1>{LIBRARY_TEXT.title}</h1>
        <FeatureCard scenario={feature} body={art.bodies[feature.key]} wedge={art.wedge} at={0.1} onOpen={openSheet} />
        <div className="tiles">
          {practice.map((scenario, k) => (
            <Tile key={scenario.key} scenario={scenario} body={art.bodies[scenario.key]} at={0.4 + k * 0.13} onOpen={openSheet} />
          ))}
        </div>
      </main>
      {/* A backdrop click closes the sheet; it is a pointer shortcut, and Esc and Close cover the keyboard (DESIGN.md, public scenario library). */}
      {/* react-doctor-disable-next-line react-doctor/no-noninteractive-element-interactions */}
      <dialog
        ref={dialog}
        aria-labelledby="tl-sheet-title"
        onCancel={(event) => {
          event.preventDefault()
          closeSheet()
        }}
        onClick={(event) => {
          // A click on the backdrop lands on the dialog element itself, outside its box.
          if (event.target !== event.currentTarget) return
          const box = event.currentTarget.getBoundingClientRect()
          const inside = event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom
          if (!inside) closeSheet()
        }}
      >
        {open ? <ScenarioSheet key={open.key} scenario={open} body={art.bodies[open.key]} onClose={closeSheet} /> : null}
      </dialog>
    </div>
  )
}
