"use client"

import { type KeyboardEvent, type ReactNode, use, useCallback, useRef, useState } from "react"

import { useTheme } from "@/components/theme-control"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import type { DocLook } from "@/lib/aiw/cowork-session"

import { type AddWorkspaceContext, ContextSelectionAction, type ContextSelectionSource } from "@/components/candidate/cowork/context-selection"
import { gotoDeckSlide } from "@/components/candidate/cowork/deck-selection"
import { DocLookContext } from "@/components/candidate/cowork/doc-theme-tokens"
import { Eyebrow } from "@/components/candidate/cowork/eyebrow"
import { OUTPUT_FOCUS_BODY_END } from "@/components/candidate/cowork/output-body"
import { NotesToggle } from "@/components/candidate/cowork/notes-toggle"
import { SlideFilmstrip } from "@/components/candidate/cowork/slide-filmstrip"
import { drawCharts } from "./output-charts"
import { decorateEmail, mountOutput } from "./output-document"
import { endEdit, type OutputDraft, recordUndo, touchOutput } from "./output-editor"
import { editingCaret, revealCaret, useOutputEditing } from "./output-editing"
import type { OutputView } from "./output-view-state"
import { OutputToolbar, useOutputBubble } from "./output-toolbar"

const SLIDE_WIDTH_PX = 960
// The deck_html_v1 frame rules (deck-preview.tsx), for the deck profile: one
// slide on a 960 × 540 box without the page around it, notes hidden.
const DECK_FRAME_CSS = [
  "body{display:block!important;width:960px!important;height:540px!important;margin:0!important;padding:0!important;overflow:hidden!important;background:transparent!important}",
  "main[data-deck]{display:block!important;margin:0!important;padding:0!important;background:transparent!important}",
  "section[data-slide]{box-sizing:border-box!important;width:960px!important;height:540px!important;margin:0!important;box-shadow:none!important}",
  "section[data-slide]:not([data-deck-current]),aside[data-notes]{display:none!important}",
  "[data-chart-render]{flex:1 1 0;min-width:0}",
].join("\n")

function notesText(text: string, element: Element): void {
  const ownerDocument = element.ownerDocument
  element.replaceChildren(...text.split("\n").flatMap((line, index) => [
    ...(index > 0 ? [ownerDocument.createElement("br")] : []),
    ...(line ? [ownerDocument.createTextNode(line)] : []),
  ]))
}

// H16 (DESIGN.md): reason and action, two sentences.
function overflowMessage(slides: number[]): string {
  const names = slides.length === 1 ? `slide ${slides[0]}` : `slides ${slides.slice(0, -1).join(", ")} and ${slides.at(-1)}`
  return `Text runs past the bottom of ${names}. Shorten it so it fits.`
}

// The draft and version each thumbnail host shows: a thumbnail is drawn
// again only after an edit, a theme change or a new revision.
const thumbnailVersions = new WeakMap<Element, { draft: OutputDraft; key: string; look: DocLook | undefined }>()

// H16: how far a slide's content runs past its 960 × 540 box, in px.
function slideOverflow(root: ShadowRoot): number {
  const section = root.querySelector("section[data-slide]")
  if (!section) return 0
  return Math.max(0, section.scrollHeight - section.clientHeight, section.scrollWidth - section.clientWidth)
}

function OutputThumbnail({ draft, slide, version, onMeasure }: {
  draft: OutputDraft
  slide: number
  version: number
  // The overflow of the slide as saved, measured on a draft without changes.
  onMeasure: (slideId: string, overflow: number) => void
}) {
  const { resolved } = useTheme()
  const look = use(DocLookContext)
  const mount = useCallback(
    (host: HTMLSpanElement | null) => {
      const key = `${slide}:${version}:${resolved}`
      const shown = host ? thumbnailVersions.get(host) : undefined
      if (!host || (shown?.draft === draft && shown.key === key && shown.look === look)) return
      const section = draft.main.children[slide - 1]?.cloneNode(true) as Element | undefined
      if (!section) return
      for (const node of [section, ...section.querySelectorAll("*")]) {
        node.removeAttribute("contenteditable")
        node.removeAttribute("data-output-highlight")
      }
      section.setAttribute("data-deck-current", "")
      const wrapper = draft.root.cloneNode(false) as Element
      const body = draft.body.cloneNode(false) as Element
      const main = draft.main.cloneNode(false) as Element
      main.append(section)
      body.append(main)
      wrapper.append(body)
      const root = mountOutput(host, draft.document, wrapper, resolved, DECK_FRAME_CSS, look)
      thumbnailVersions.set(host, { draft, key, look })
      if (version === 0) onMeasure(section.getAttribute("data-id") ?? "", slideOverflow(root))
    },
    [draft, slide, version, resolved, look, onMeasure],
  )
  return <span ref={mount} aria-hidden="true" inert className="absolute left-0 top-0 block h-[540px] w-[960px] origin-top-left [transform:scale(0.1)]" />
}

// L628: a document page wider than its host marks the host data-wide, and the
// profile draws the host's scroll bars only then. The host is measured with the
// attribute off, as the browser draws it without the profile's bars, so the
// bars the attribute draws never change the result. The page counts as wide
// only when it runs more than 1 px past the client width: scrollWidth and
// clientWidth are whole pixels, and at a fractional zoom a page that fits can
// measure 1 px over. Dropping the bars can clamp the host's scroll position
// to a smaller maximum, so the measure puts the position back; on a page that
// now fits, the browser clamps it again, which is right. The attribute changes
// in the next animation frame, never inside the observer's delivery, where
// resizing the host would raise a ResizeObserver loop error. The bars the
// attribute draws take room from the page: a caret that typing or a paste
// just scrolled to the page's edge would end under one, so when the attribute
// comes on, the caret being edited comes back into view. WebKit keeps a box's
// native bars when the bar rule starts to match after they are drawn, so when
// the attribute comes on, the host's overflow is hidden for one layout and the
// bars are drawn again with the rule. A bar rule that stops matching needs no
// step. The step comes before the scroll restore, so a position it moves is put
// back. The step puts back the inline style it found (cssText, so a longhand or
// an !important value stays), and the observer sees only the change the
// attribute makes, as in Chrome.
function watchPageWidth(host: HTMLElement, page: Element): () => void {
  let frame = 0
  const measure = () => {
    frame = 0
    const { scrollLeft, scrollTop } = host
    const wide = host.hasAttribute("data-wide")
    host.removeAttribute("data-wide")
    host.toggleAttribute("data-wide", host.scrollWidth > host.clientWidth + 1)
    const widened = !wide && host.hasAttribute("data-wide")
    if (widened) {
      const { cssText } = host.style
      host.style.setProperty("overflow", "hidden", "important")
      void host.offsetWidth
      host.style.cssText = cssText
    }
    if (host.scrollLeft !== scrollLeft || host.scrollTop !== scrollTop) host.scrollTo({ left: scrollLeft, top: scrollTop, behavior: "instant" })
    const caret = widened && host.shadowRoot ? editingCaret(host.shadowRoot) : null
    if (caret) revealCaret(host, caret)
  }
  const observer = new ResizeObserver(() => {
    frame ||= requestAnimationFrame(measure)
  })
  observer.observe(host)
  observer.observe(page)
  return () => {
    observer.disconnect()
    cancelAnimationFrame(frame)
  }
}

// The draft version whose labels and charts each mounted body shows.
const drawnVersions = new WeakMap<Element, number>()

export type OutputPreviewProps = {
  view: OutputView
  contextSource: ContextSelectionSource | null
  onAddContext?: AddWorkspaceContext
  // The type-on-page editor: an editable output in a running session.
  editable?: boolean
  // The email's system-owned date, drawn by the app.
  date?: string | null
  // The title row's Notes switch follows the open deck, so a deck revision in
  // History carries its own.
  inlineNotesToggle?: boolean
  // The Work view warns when a save or an Assistant update made a slide overflow more (H16).
  showOverflow?: boolean
  // The Save and Cancel row, while the draft is dirty.
  footer?: ReactNode
  // Trusted rules the caller adds to a page that is not a deck (History's compare panes, L628).
  pageCss?: string
  // The tour shows this page: Escape ends the tour.
  tourDemo?: boolean
}

export function OutputPreview({ view, ...props }: OutputPreviewProps) {
  if (!view.document || !view.draft) {
    return (
      <p role="alert" className="rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-4 text-[14px] text-[var(--color-heading)]">
        This file can’t be shown, reload the workspace.
      </p>
    )
  }
  return <OutputPage view={view} draft={view.draft} {...props} />
}

function OutputPage({
  view,
  draft,
  contextSource,
  onAddContext,
  editable = false,
  date = null,
  inlineNotesToggle = false,
  showOverflow = false,
  footer,
  pageCss = "",
  tourDemo = false,
}: OutputPreviewProps & { draft: OutputDraft }) {
  const { resolved } = useTheme()
  const look = use(DocLookContext)
  const [root, setRoot] = useState<ShadowRoot | null>(null)
  const filmRef = useRef<HTMLDivElement | null>(null)
  const scaleObserver = useRef<ResizeObserver | null>(null)
  const deck = draft.document.profile === "deck"
  const { slide, setSlide, slideCount, version, edited } = view

  // A deck's slide box keeps 960 × 540 and scales to the canvas width.
  const measureCanvas = useCallback((frame: HTMLDivElement | null) => {
    scaleObserver.current?.disconnect()
    scaleObserver.current = null
    if (!frame) return
    const measure = () => frame.style.setProperty("--slide-scale", String(frame.clientWidth / SLIDE_WIDTH_PX))
    scaleObserver.current = new ResizeObserver(measure)
    scaleObserver.current.observe(frame)
    measure()
  }, [])

  // Mounts the draft's body once; a later call (an edit, a theme, a slide)
  // only updates it: the theme tokens, the current slide, and after an edit
  // (Cancel and Esc included) the email's drawn nodes and the charts, drawn again
  // from their tables.
  const mount = useCallback(
    (host: HTMLDivElement | null) => {
      if (!host) return
      host.toggleAttribute("data-output-editable", editable)
      if (!editable) endEdit(draft)
      const shadow = mountOutput(host, draft.document, draft.root, resolved, deck ? DECK_FRAME_CSS : pageCss, look)
      if (deck) gotoDeckSlide(shadow, slide)
      if (drawnVersions.get(draft.root) !== version) {
        if (draft.document.profile === "email") decorateEmail(draft.main, date)
        drawCharts(shadow)
        drawnVersions.set(draft.root, version)
      }
      setRoot(shadow)
      return draft.document.profile === "document" ? watchPageWidth(host, draft.root) : undefined
    },
    [draft, editable, resolved, look, deck, slide, date, version, pageCss],
  )

  const editing = useOutputEditing(draft, root, editable, edited, view.reserved, tourDemo)
  // The native beforeinput reaches the page's handler (React has no inputType),
  // and so does the tour's request for the caret at the body's end.
  const listen = useCallback(
    (element: HTMLDivElement | null) => {
      if (!element) return
      const handler = (event: Event) => editing.onBeforeInput(event as InputEvent)
      const focusBodyEnd = () => editing.focusBodyEnd()
      element.addEventListener("beforeinput", handler)
      element.addEventListener(OUTPUT_FOCUS_BODY_END, focusBodyEnd)
      return () => {
        element.removeEventListener("beforeinput", handler)
        element.removeEventListener(OUTPUT_FOCUS_BODY_END, focusBodyEnd)
      }
    },
    [editing],
  )
  const measure = useCallback(
    (slideId: string, overflow: number) => view.measureOverflow(draft.source, slideId, overflow),
    [view, draft],
  )
  const toolbar = useOutputBubble({ root, editable, slide: deck ? slide : null, version, offersChat: Boolean(contextSource && onAddContext) })

  const select = (next: number) => {
    const target = Math.min(Math.max(next, 1), slideCount)
    if (target === slide) return
    endEdit(draft)
    setSlide(target)
    filmRef.current?.querySelector(`[data-slide-thumb="${target}"]`)?.scrollIntoView({ block: "nearest", inline: "nearest" })
  }
  const navigate = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || editing.fromEditing(event)) return
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0
    if (step === 0) return
    event.preventDefault()
    select(slide + step)
  }

  const page = (
    // Clicks, keys, typing and paste inside the page arrive here.
    // react-doctor-disable-next-line react-doctor/no-static-element-interactions
    <div
      ref={mount}
      data-testid="output-page"
      data-file-body=""
      onClick={editing.onClick}
      onKeyDown={editing.onKeyDown}
      onInput={editing.onInput}
      onPaste={editing.onPaste}
      onDrop={editing.onDrop}
      // Trusted containment from the outer scope (architecture/output-html-v1.md § Styles).
      className={deck
        ? "absolute left-0 top-0 h-[540px] w-[960px] origin-top-left overflow-hidden isolate [contain:layout_paint] [transform:scale(var(--slide-scale))]"
        : "block min-h-[28rem] w-full flex-1 overflow-auto isolate [contain:layout_paint] rounded-[var(--radius-box)] border border-[var(--color-border-default)]"}
    />
  )

  return (
    <div ref={listen} data-output-preview="" className="flex min-h-0 w-full flex-1 flex-col gap-3">
      {deck ? (
        <>
          <div role="group" tabIndex={0} aria-label={`Slide ${slide} of ${slideCount}`} onKeyDown={navigate} className="rounded-[var(--radius-control)] outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]">
            <div className="overflow-hidden rounded-[var(--radius-control)] border border-[var(--color-border-default)]">
              <div ref={measureCanvas} data-testid="output-deck-canvas" className="relative aspect-video w-full overflow-hidden [contain:paint]">{page}</div>
            </div>
          </div>
          <SlideFilmstrip
            ref={filmRef}
            slides={Array.from({ length: slideCount }, (_, index) => index + 1)}
            slide={slide}
            onSelect={select}
            onKeyDown={navigate}
            thumbnail={(number) => <OutputThumbnail draft={draft} slide={number} version={version} onMeasure={measure} />}
          />
          {showOverflow && view.overflowGrown.length > 0 ? (
            <p role="status" className="rounded-[var(--radius-control)] border border-[var(--color-warn-bd)] bg-[var(--color-warn-bg)] px-3 py-2 text-[14px] text-[var(--color-heading)]">
              {overflowMessage(view.overflowGrown)}
            </p>
          ) : null}
          {inlineNotesToggle ? <div className="flex"><NotesToggle view={view} /></div> : null}
          <SlideNotes view={view} draft={draft} editable={editable} />
        </>
      ) : page}
      {footer}
      <PageToolbar toolbar={toolbar} editing={editing} editable={editable} contextSource={contextSource} onAddContext={onAddContext} />
    </div>
  )
}

// The current slide's speaker notes, when they are open: the notes editor on
// an editable page, else the text.
function SlideNotes({ view, draft, editable }: { view: OutputView; draft: OutputDraft; editable: boolean }) {
  const { slide, edited } = view
  const notesElement = Array.from(draft.main.children[slide - 1]?.children ?? []).find((child) => child.matches("aside[data-notes]")) ?? null
  if (!view.notesOpen || !notesElement) return null
  return (
    <section aria-label="Notes" className="flex flex-col gap-1.5 border-t border-[var(--color-border-default)] pt-3">
      <Eyebrow>Notes</Eyebrow>
      {editable ? (
        <Textarea
          aria-label="Notes"
          value={view.notes ?? ""}
          onChange={(event) => {
            recordUndo(draft, `notes:${slide}`)
            notesText(event.target.value, notesElement)
            touchOutput(draft)
            edited()
          }}
          className="min-h-20 text-[15px] leading-[1.55]"
        />
      ) : (
        <p className="whitespace-pre-wrap text-[15px] leading-[1.55] text-[var(--color-label)]">{view.notes}</p>
      )}
    </section>
  )
}

// The selection bubble: a hidden measuring copy until the toolbar has a size,
// then the placed toolbar.
function PageToolbar({ toolbar, editing, editable, contextSource, onAddContext }: {
  toolbar: ReturnType<typeof useOutputBubble>
  editing: ReturnType<typeof useOutputEditing>
  editable: boolean
  contextSource: ContextSelectionSource | null
  onAddContext?: AddWorkspaceContext
}) {
  const { bubble } = toolbar
  if (!bubble) return null
  const action = !toolbar.addToChat
    ? null
    : toolbar.prepared
      ? <ContextSelectionAction key="add" inline source={contextSource!} selection={toolbar.prepared} onAdd={onAddContext!} onAdded={toolbar.unpin} />
      // The measuring copy's stand-in: the same button, never shown or used.
      : <Button key="add" type="button" variant="dark" size="sm">Add to chat</Button>
  return (
    <>
      {!toolbar.size ? (
        <OutputToolbar key="measure" bubble={bubble} editable={editable} action={action} onAction={() => {}} position={{ left: 0, top: 0 }} measuring onMeasure={toolbar.measure} />
      ) : null}
      {toolbar.place ? (
        <OutputToolbar
          key="toolbar"
          bubble={bubble}
          editable={editable}
          action={action}
          onAction={(next) => editing.act(next, bubble.elementId)}
          position={toolbar.place}
          focusHandlers={toolbar.keepWhileFocused}
          onEscape={editable ? editing.resume : undefined}
        />
      ) : null}
    </>
  )
}
