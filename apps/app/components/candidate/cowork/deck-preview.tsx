"use client"

import {
  type ClipboardEvent,
  type DragEvent,
  type FocusEvent,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  useCallback,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react"
import { BoldIcon, ItalicIcon, LinkIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { cn } from "@/lib/utils"

import {
  ContextSelectionAction,
  type AddWorkspaceContext,
  type ContextSelectionSource,
  type PreparedContextSelection,
} from "./context-selection"
import { DeckLinkDialog, type LinkRequest } from "./deck-link-dialog"
import { NotesToggle } from "./notes-toggle"
import {
  ASSUMED_BUBBLE_SIZE,
  type Box,
  type BubbleSize,
  placeBubble,
  plainLine,
  type SelectionLine,
  visiblePane,
} from "./selection-toolbar"
import { SlideFilmstrip } from "./slide-filmstrip"
import {
  beginEdit,
  createDeckDraft,
  type DeckDraft,
  draftElement,
  isDraftDirty,
  deleteIfEmpty,
  editableElementOf,
  endEdit,
  FONT_FIELDS,
  fontOptions,
  type FontField,
  type FontOption,
  insertPlainText,
  insertSiblingAfter,
  normalizeEditable,
  rangeHasMark,
  removeLink,
  restoreElement,
  setFont,
  setLink,
  toggleMark,
  touchDraft,
} from "./deck-editor"
import { readFontStyle, sanitizeDeck, type SanitizedDeck } from "./deck-sanitize"
import {
  deckCaret,
  deckRange,
  deckRangeLines,
  gotoDeckSlide,
  resolveDeckRange,
  type DeckSelection,
} from "./deck-selection"
import { Eyebrow } from "./eyebrow"

const SLIDE_WIDTH_PX = 960
const FONT_LABELS: Record<FontField, string> = { family: "Family", size: "Size", weight: "Weight" }
// The Default choice: no deck token, so the element's own style goes.
const DEFAULT_FONT = "default"

// Follows the deck's own style: one slide on a 960 × 540 box without the
// page around it, notes hidden whatever the deck says, the edited element's
// outline, and the markers that gotoDeckSlide and highlightDeckElement set.
// :host resets what the workspace would pass down, such as a dark-theme text
// color on the white slide.
const FRAME_CSS = [
  ":host{all:initial}",
  "body{display:block!important;width:960px!important;height:540px!important;margin:0!important;padding:0!important;overflow:hidden!important;background:transparent!important}",
  "main[data-deck]{display:block!important;margin:0!important;padding:0!important;background:transparent!important}",
  "section[data-slide]{box-sizing:border-box!important;width:960px!important;height:540px!important;margin:0!important;box-shadow:none!important}",
  "section[data-slide]:not([data-deck-current]),aside[data-notes]{display:none!important}",
  ":host([data-deck-editable]) :is(h1,h2,h3,p,li,td,th,figcaption)[data-id]:hover{outline:1px dashed var(--color-accent);outline-offset:6px}",
  "[contenteditable]{outline:2px solid var(--color-accent)!important;outline-offset:6px}",
  "[data-deck-highlight]{outline:2px solid var(--color-accent)!important;outline-offset:6px!important}",
].join("\n")

export type DeckView = {
  // Null when the file is not a deck, or the sanitizer refuses it.
  deck: SanitizedDeck | null
  // The live copy the canvas shows and the editor changes.
  draft: DeckDraft | null
  // Bumps on every edit, so views of the draft re-read it.
  version: number
  slide: number
  setSlide: (slide: number) => void
  notes: string | null
  notesOpen: boolean
  toggleNotes: () => void
  // Called after every edit of the draft.
  edited: () => void
  // Ids a new element never takes: those of unresolved changes kept outside the draft.
  reserved: ReadonlySet<string>
}

const NO_IDS: ReadonlySet<string> = new Set()

// The open deck, its draft and the candidate's place in it. One sanitized
// deck and one draft per file content: the mounted shadow trees follow their
// identity, so a re-render with the same content never remounts them or drops
// the selection or the draft. An adopted draft made from the same content
// (Return to editor's rebased draft) takes the place of a fresh one.
export function useDeckView(
  html: string | null,
  onDraftChange?: (dirty: boolean) => void,
  adopted: DeckDraft | null = null,
  reserved: ReadonlySet<string> = NO_IDS,
): DeckView {
  const deck = useMemo(() => (html === null ? null : sanitizeDeck(html)), [html])
  const draft = useMemo(
    () => (adopted && adopted.source === html ? adopted : deck && html !== null ? createDeckDraft(deck, html) : null),
    [adopted, deck, html],
  )
  const [chosenSlide, setSlide] = useState(1)
  const [notesOpen, setNotesOpen] = useState(false)
  const [draftState, setDraftState] = useState<{ draft: DeckDraft | null; version: number }>({ draft: null, version: 0 })
  const version = draftState.draft === draft ? draftState.version : (draft?.version ?? 0)
  // A newer revision can hold fewer slides than the one on screen.
  const slide = deck ? Math.min(chosenSlide, deck.slides.length) : 1
  return {
    deck,
    draft,
    version,
    reserved,
    slide,
    setSlide,
    notes: deck?.slides[slide - 1]?.notes ?? null,
    notesOpen,
    toggleNotes: () => setNotesOpen((open) => !open),
    edited: () => {
      if (!draft) return
      setDraftState({ draft, version: draft.version })
      onDraftChange?.(isDraftDirty(draft))
    },
  }
}

function styledRoot(host: Element): ShadowRoot {
  const root = host.shadowRoot ?? host.attachShadow({ mode: "open" })
  const ownerDocument = host.ownerDocument
  const deckStyle = ownerDocument.createElement("style")
  const frameStyle = ownerDocument.createElement("style")
  frameStyle.textContent = FRAME_CSS
  root.replaceChildren(deckStyle, frameStyle)
  return root
}

const mountedDrafts = new WeakMap<ShadowRoot, DeckDraft>()
const mountedThumbnails = new WeakMap<ShadowRoot, string>()

// The canvas mounts the draft's own body: edits live there, not in a copy.
function mountCanvasDeck(host: Element, draft: DeckDraft): ShadowRoot {
  if (host.shadowRoot && mountedDrafts.get(host.shadowRoot) === draft) return host.shadowRoot
  const root = styledRoot(host)
  root.firstElementChild!.textContent = draft.deck.css
  root.append(draft.body)
  mountedDrafts.set(root, draft)
  return root
}

// A filmstrip host shows one slide of the draft as it stands.
function mountThumbnail(host: Element, draft: DeckDraft, slide: number, version: number): ShadowRoot {
  const key = `${version}`
  if (host.shadowRoot && mountedThumbnails.get(host.shadowRoot) === key && mountedDrafts.get(host.shadowRoot) === draft) {
    return host.shadowRoot
  }
  const root = styledRoot(host)
  root.firstElementChild!.textContent = draft.deck.css
  const main = draft.main.cloneNode(false)
  main.appendChild(draft.main.children[slide - 1].cloneNode(true))
  const body = draft.body.cloneNode(false)
  body.appendChild(main)
  for (const editing of (body as Element).querySelectorAll("[contenteditable],[data-deck-highlight]")) {
    editing.removeAttribute("contenteditable")
    editing.removeAttribute("data-deck-highlight")
  }
  root.append(body)
  gotoDeckSlide(root, slide)
  mountedDrafts.set(root, draft)
  mountedThumbnails.set(root, key)
  return root
}

type DeckBubble = DeckSelection & {
  lines: SelectionLine[]
  visible: Box
  marks: { strong: boolean; em: boolean; a: boolean }
  fonts: Partial<Record<FontField, string>>
}

// A slide whose text overflows scrolls (the template's overflow:auto), so a
// line scrolled out of the slide's box is not on screen.
function onSlide(line: DOMRect, slideBox: DOMRect): boolean {
  return line.bottom > slideBox.top && line.top < slideBox.bottom && line.right > slideBox.left && line.left < slideBox.right
}

// The element's Family, Size and Weight tokens, as the bubble's font lists show them.
function elementFonts(element: Element | null): DeckBubble["fonts"] {
  const fonts = element ? readFontStyle(element) : new Map<string, string>()
  return Object.fromEntries(
    (Object.entries(FONT_FIELDS) as Array<[FontField, string]>).flatMap(([field, property]) => {
      const token = fonts.get(property)
      return token ? [[field, token]] : []
    }),
  )
}

// Serialized so useSyncExternalStore compares snapshots by value. Everything
// the bubble shows is read from the DOM here, on every render and event.
function readDeckBubble(root: ShadowRoot | null, slide: number, draft: DeckDraft | null): string {
  if (!root || !draft) return ""
  const selection = root.ownerDocument.getSelection()
  const range = deckRange(root, selection)
  const resolved = range ? resolveDeckRange(root, range) : null
  const preview = root.host.closest("[data-deck-preview]")
  const view = root.ownerDocument.defaultView
  const slideBox = root.querySelector("section[data-deck-current]")?.getBoundingClientRect()
  if (!range || !resolved || resolved.slide !== slide || !preview || !view || !slideBox) return ""
  const element = draftElement(draft, resolved.elementId)
  const caret = deckCaret(root, selection)
  const bubble: DeckBubble = {
    ...resolved,
    lines: deckRangeLines(root, range).filter((line) => onSlide(line, slideBox)).map(plainLine),
    visible: visiblePane(preview, view),
    marks: {
      strong: Boolean(caret && element && rangeHasMark(caret, "strong", element)),
      em: Boolean(caret && element && rangeHasMark(caret, "em", element)),
      a: Boolean(caret && element && rangeHasMark(caret, "a", element)),
    },
    fonts: elementFonts(element),
  }
  return JSON.stringify(bubble)
}

function DeckThumbnail({ draft, slide, version }: { draft: DeckDraft; slide: number; version: number }) {
  const mount = useCallback(
    (host: HTMLSpanElement | null) => {
      if (host) mountThumbnail(host, draft, slide, version)
    },
    [draft, slide, version],
  )
  return (
    <span
      ref={mount}
      aria-hidden="true"
      inert
      className="absolute left-0 top-0 block h-[540px] w-[960px] origin-top-left [transform:scale(0.1)]"
    />
  )
}

type DeckPreviewProps = {
  view: DeckView
  contextSource: ContextSelectionSource | null
  onAddContext?: AddWorkspaceContext
  // The editor on the Preview: an editable Output in a running session.
  editable?: boolean
  // History has no tab row, so its revisions carry their own Notes control.
  inlineNotesToggle?: boolean
  // The Save and Cancel row, shown under the filmstrip while the draft is dirty.
  footer?: ReactNode
}

export function DeckPreview({ view, ...props }: DeckPreviewProps) {
  if (!view.deck || !view.draft) {
    return (
      <p role="alert" className="rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-4 text-[14px] text-[var(--color-heading)]">
        This deck can’t be shown, reload the workspace.
      </p>
    )
  }
  return <DeckSlides deck={view.deck} draft={view.draft} view={view} {...props} />
}

// Events from the slide reach the host retargeted; the composed path names
// the node inside the shadow root.
function pathTarget(event: { nativeEvent: Event }): Node | null {
  const [first] = event.nativeEvent.composedPath()
  return first instanceof Node ? first : null
}

function focusEnd(element: Element): void {
  if (!(element instanceof HTMLElement)) return
  element.focus()
  const selection = element.ownerDocument.getSelection()
  selection?.selectAllChildren(element)
  selection?.collapseToEnd()
}

// The editor's event handlers on the canvas and in the selection bubble. Each
// changes the draft through deck-editor and then reports the edit.
function useDeckEditing({
  draft,
  canvasRoot,
  editable,
  slide,
  bubble,
  edited,
  reserved,
}: {
  draft: DeckDraft
  canvasRoot: ShadowRoot | null
  editable: boolean
  slide: number
  bubble: DeckBubble | null
  edited: () => void
  reserved: ReadonlySet<string>
}) {
  const [link, setLinkRequest] = useState<LinkRequest | null>(null)
  const editingElement = () => (draft.editingId ? draftElement(draft, draft.editingId) : null)

  const fromEditing = (event: { nativeEvent: Event }) => {
    const editing = editingElement()
    const target = pathTarget(event)
    return Boolean(editing && target && editing.contains(target))
  }

  const clickCanvas = (event: MouseEvent<HTMLDivElement>) => {
    // A link in the deck never navigates the workspace away.
    event.preventDefault()
    if (!editable) return
    const element = editableElementOf(pathTarget(event))
    if (!element || element.getAttribute("data-id") === draft.editingId) return
    beginEdit(draft, element)
    if (element instanceof HTMLElement) element.focus()
  }

  const keyInCanvas = (event: KeyboardEvent<HTMLDivElement>) => {
    const element = editingElement()
    if (!editable || !element || !fromEditing(event) || event.nativeEvent.isComposing) return
    const caret = canvasRoot ? deckCaret(canvasRoot, element.ownerDocument.getSelection()) : null
    if (event.key === "Escape") {
      // Esc restores this element; the file stays open.
      event.preventDefault()
      event.stopPropagation()
      restoreElement(draft, element)
      edited()
    } else if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault()
      const sibling = insertSiblingAfter(draft, element, slide, caret, reserved)
      if (sibling instanceof HTMLElement) sibling.focus()
      edited()
    } else if (event.key === "Backspace" && !event.shiftKey) {
      const next = deleteIfEmpty(draft, element)
      if (next || !element.isConnected) {
        event.preventDefault()
        if (next) focusEnd(next)
        edited()
      }
    } else if ((event.metaKey || event.ctrlKey) && ["b", "i", "u"].includes(event.key.toLowerCase())) {
      // The browser's own formatting writes tags outside the contract.
      event.preventDefault()
      if (caret && event.key.toLowerCase() !== "u") {
        toggleMark(draft, element, caret, event.key.toLowerCase() === "b" ? "strong" : "em")
        edited()
      }
    }
  }

  const inputInCanvas = (event: { nativeEvent: Event }) => {
    const element = editingElement()
    if (!element || !fromEditing(event)) return
    normalizeEditable(element)
    touchDraft(draft)
    edited()
  }

  const pasteInCanvas = (event: ClipboardEvent<HTMLDivElement>) => {
    const element = editingElement()
    if (!element || !fromEditing(event)) return
    event.preventDefault()
    const selection = element.ownerDocument.getSelection()
    const caret = canvasRoot ? deckCaret(canvasRoot, selection) : null
    const after = insertPlainText(draft, element, caret, event.clipboardData.getData("text/plain"))
    // The caret goes after the pasted text, inside the shadow root: a composed
    // range is a copy, so the selection itself is moved.
    selection?.collapse(after.startContainer, after.startOffset)
    edited()
  }

  // The selection's element, made the edited one, and the live range in it.
  const selectionTarget = (): { element: Element; range: Range } | null => {
    if (!bubble || !canvasRoot) return null
    const element = draftElement(draft, bubble.elementId)
    const range = deckCaret(canvasRoot, canvasRoot.ownerDocument.getSelection())
    if (!element || !range) return null
    beginEdit(draft, element)
    return { element, range }
  }

  const markSelection = (tag: "strong" | "em") => {
    const target = selectionTarget()
    if (!target) return
    toggleMark(draft, target.element, target.range, tag)
    edited()
  }

  const linkSelection = () => {
    const target = selectionTarget()
    if (!target) return
    if (rangeHasMark(target.range, "a", target.element)) {
      removeLink(draft, target.element, target.range)
      edited()
      return
    }
    setLinkRequest({ elementId: bubble!.elementId, range: target.range.cloneRange(), url: "", refused: false })
  }

  const confirmLink = () => {
    if (!link) return
    const element = draftElement(draft, link.elementId)
    if (!element || !setLink(draft, element, link.range, link.url)) {
      setLinkRequest({ ...link, refused: true })
      return
    }
    setLinkRequest(null)
    edited()
  }

  const fontChange = (field: FontField, token: string) => {
    if (!bubble) return
    const element = draftElement(draft, bubble.elementId)
    if (!element) return
    setFont(draft, element, field, token || null)
    edited()
  }

  return {
    fromEditing,
    canvas: {
      onClick: clickCanvas,
      onAuxClick: (event: MouseEvent<HTMLDivElement>) => event.preventDefault(),
      onKeyDown: keyInCanvas,
      onInput: inputInCanvas,
      onPaste: pasteInCanvas,
      onDrop: (event: DragEvent<HTMLDivElement>) => {
        if (editable) event.preventDefault()
      },
    },
    markSelection,
    linkSelection,
    fontChange,
    link,
    setLinkRequest,
    confirmLink,
  }
}

// The selection bubble's state: what is selected (read from the DOM through
// useSyncExternalStore, not an Effect), its measured size and its place.
function useDeckBubble({
  canvasRoot,
  slide,
  draft,
  editable,
  offersChat,
}: {
  canvasRoot: ShadowRoot | null
  slide: number
  draft: DeckDraft
  editable: boolean
  offersChat: boolean
}) {
  const [measured, setMeasured] = useState<Record<string, BubbleSize>>({})
  // The snapshot of a bubble in use, with the draft it was read from.
  const [pinned, setPinned] = useState<{ draft: DeckDraft; snapshot: string } | null>(null)
  // useSyncExternalStore, not an Effect, subscribes to the selection; a scroll
  // (the page's or the slide's own), a window resize or a canvas resize moves
  // the selected text, so each re-reads it.
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (!canvasRoot) return () => {}
      const ownerDocument = canvasRoot.ownerDocument
      const ownerWindow = ownerDocument.defaultView
      const observer = new ResizeObserver(onChange)
      if (canvasRoot.host.parentElement) observer.observe(canvasRoot.host.parentElement)
      ownerDocument.addEventListener("selectionchange", onChange)
      ownerWindow?.addEventListener("resize", onChange)
      ownerWindow?.addEventListener("scroll", onChange, true)
      // A scroll event does not leave the shadow root, so the slide's own scroll is heard here.
      canvasRoot.addEventListener("scroll", onChange, true)
      return () => {
        observer.disconnect()
        ownerDocument.removeEventListener("selectionchange", onChange)
        ownerWindow?.removeEventListener("resize", onChange)
        ownerWindow?.removeEventListener("scroll", onChange, true)
        canvasRoot.removeEventListener("scroll", onChange, true)
      }
    },
    [canvasRoot],
  )
  const liveSnapshot = useSyncExternalStore(subscribe, () => readDeckBubble(canvasRoot, slide, draft), () => "")
  // A bubble the candidate is using (a font select open) stays where it was,
  // but only on its own draft: another revision makes its offsets and quote stale.
  const bubbleSnapshot = liveSnapshot || (pinned?.draft === draft ? pinned.snapshot : "")
  const parsed = bubbleSnapshot ? (JSON.parse(bubbleSnapshot) as DeckBubble) : null
  // A pinned snapshot predates the font choices made from its bubble, so its fonts are read again.
  const bubble = parsed && !liveSnapshot ? { ...parsed, fonts: elementFonts(draftElement(draft, parsed.elementId)) } : parsed
  const addToChat = Boolean(bubble && offersChat)
  const kind = `${addToChat ? "add" : ""}:${editable ? "edit" : ""}`
  const size = measured[kind]
  const place = bubble && size && (addToChat || editable) ? placeBubble(bubble.lines, bubble.visible, size) : null
  const prepared: PreparedContextSelection | null = bubble && place
    ? {
        segments: [{
          textNodeId: bubble.elementId,
          startUtf16: bubble.startUtf16,
          endUtf16: bubble.endUtf16,
          quote: bubble.quote,
        }],
        position: place,
      }
    : null
  // A new selection starts the action fresh, not in a failed state.
  const selectionKey = bubble ? `${bubble.elementId}:${bubble.startUtf16}:${bubble.endUtf16}` : ""

  // The bubble is measured before it is placed: rendered once, hidden and inert.
  const measureBubble = useCallback(
    (bar: HTMLDivElement | null) => {
      if (!bar) return
      const box = bar.getBoundingClientRect()
      const next = box.width > 0 && box.height > 0 ? { width: box.width, height: box.height } : ASSUMED_BUBBLE_SIZE
      setMeasured((current) => (current[kind] ? current : { ...current, [kind]: next }))
    },
    [kind],
  )

  const keepWhileFocused = {
    onFocus: () => setPinned(bubbleSnapshot ? { draft, snapshot: bubbleSnapshot } : null),
    // A font list renders in a portal; its focus events still reach the bubble
    // through the React tree, so onFocus pins the bubble again in the same batch.
    onBlur: (event: FocusEvent<HTMLDivElement>) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setPinned(null)
    },
  }

  return {
    bubble,
    addToChat,
    size,
    place,
    prepared,
    selectionKey,
    measureBubble,
    keepWhileFocused,
    unpin: () => setPinned(null),
  }
}

function DeckSlides({
  deck,
  draft,
  view,
  contextSource,
  onAddContext,
  editable = false,
  inlineNotesToggle = false,
  footer,
}: DeckPreviewProps & { deck: SanitizedDeck; draft: DeckDraft }) {
  const { slide, setSlide, notes, notesOpen, edited, version, reserved } = view
  const [canvasRoot, setCanvasRoot] = useState<ShadowRoot | null>(null)
  const filmRef = useRef<HTMLDivElement | null>(null)
  const scaleObserver = useRef<ResizeObserver | null>(null)
  const count = deck.slides.length
  const options = useMemo(() => fontOptions(deck.tokens), [deck])

  // The slide box keeps 960 × 540 and scales to the canvas width. The ref is
  // called with null when the canvas leaves, which releases the observer.
  const measureCanvas = useCallback((frame: HTMLDivElement | null) => {
    scaleObserver.current?.disconnect()
    scaleObserver.current = null
    if (!frame) return
    const measure = () => frame.style.setProperty("--slide-scale", String(frame.clientWidth / SLIDE_WIDTH_PX))
    scaleObserver.current = new ResizeObserver(measure)
    scaleObserver.current.observe(frame)
    measure()
  }, [])

  const mountCanvas = useCallback(
    (host: HTMLDivElement | null) => {
      if (!host) return
      host.toggleAttribute("data-deck-editable", editable)
      if (!editable) endEdit(draft)
      const root = mountCanvasDeck(host, draft)
      gotoDeckSlide(root, slide)
      setCanvasRoot(root)
    },
    [draft, slide, editable],
  )

  const {
    bubble,
    addToChat,
    size,
    place,
    prepared,
    selectionKey,
    measureBubble,
    keepWhileFocused,
    unpin,
  } = useDeckBubble({ canvasRoot, slide, draft, editable, offersChat: Boolean(contextSource && onAddContext) })

  const select = (next: number) => {
    const target = Math.min(Math.max(next, 1), count)
    if (target === slide) return
    endEdit(draft)
    setSlide(target)
    filmRef.current
      ?.querySelector(`[data-slide-thumb="${target}"]`)
      ?.scrollIntoView({ block: "nearest", inline: "nearest" })
  }

  const editing = useDeckEditing({ draft, canvasRoot, editable, slide, bubble, edited, reserved })
  // The arrows belong to the canvas and the filmstrip only; another handler's
  // preventDefault wins, and so does the caret in an edited element.
  const navigate = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    if (editing.fromEditing(event)) return
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0
    if (step === 0) return
    event.preventDefault()
    select(slide + step)
  }

  const action = !addToChat
    ? null
    : prepared
      ? (
          <ContextSelectionAction
            key={selectionKey}
            inline
            source={contextSource!}
            selection={prepared}
            onAdd={onAddContext!}
            onAdded={unpin}
          />
        )
      // The measuring copy's stand-in: the same button, never shown or used.
      : <Button type="button" variant="dark" size="sm">Add to chat</Button>

  return (
    <div data-deck-preview="" className="flex w-full flex-col gap-3">
      <div
        role="group"
        tabIndex={0}
        aria-label={`Slide ${slide} of ${count}`}
        onKeyDown={navigate}
        className="rounded-[var(--radius-control)] outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"
      >
        <div className="overflow-hidden rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-white">
          {/* Paint containment keeps the deck's own CSS inside the canvas. */}
          <div ref={measureCanvas} data-testid="deck-canvas" className="relative aspect-video w-full overflow-hidden [contain:paint]">
            {/* Clicks, keys, typing and paste inside the slide arrive here. */}
            {/* react-doctor-disable-next-line react-doctor/no-static-element-interactions */}
            <div
              ref={mountCanvas}
              {...editing.canvas}
              className="absolute left-0 top-0 h-[540px] w-[960px] origin-top-left [transform:scale(var(--slide-scale))]"
            />
          </div>
        </div>
      </div>
      <SlideFilmstrip
        ref={filmRef}
        slides={deck.slides.map(({ number }) => number)}
        slide={slide}
        onSelect={select}
        onKeyDown={navigate}
        thumbnail={(number) => <DeckThumbnail draft={draft} slide={number} version={version} />}
      />
      {inlineNotesToggle ? (
        <div className="flex">
          <NotesToggle view={view} />
        </div>
      ) : null}
      {notesOpen && notes !== null ? (
        <section aria-label="Notes" className="flex flex-col gap-1.5 border-t border-[var(--color-border-default)] pt-3">
          <Eyebrow>Notes</Eyebrow>
          <p className="whitespace-pre-wrap text-[15px] leading-[1.55] text-[var(--color-label)]">{notes}</p>
        </section>
      ) : null}
      {footer}
      {bubble && (addToChat || editable) && !size ? (
        <DeckSelectionBar
          key="measure"
          editable={editable}
          bubble={bubble}
          options={options}
          action={action}
          onFont={editing.fontChange}
          onMark={editing.markSelection}
          onLink={editing.linkSelection}
          position={{ left: 0, top: 0 }}
          measuring
          onMeasure={measureBubble}
        />
      ) : null}
      {bubble && place ? (
        <DeckSelectionBar
          key="bubble"
          editable={editable}
          bubble={bubble}
          options={options}
          action={action}
          onFont={editing.fontChange}
          onMark={editing.markSelection}
          onLink={editing.linkSelection}
          position={place}
          focusHandlers={keepWhileFocused}
        />
      ) : null}
      <DeckLinkDialog
        link={editing.link}
        onUrl={(url) => editing.setLinkRequest((current) => (current ? { ...current, url, refused: false } : current))}
        onCancel={() => editing.setLinkRequest(null)}
        onConfirm={editing.confirmLink}
      />
    </div>
  )
}

type SelectionBarProps = {
  position: { left: number; top: number }
  editable: boolean
  bubble: DeckBubble
  options: Record<FontField, FontOption[]>
  // Add to chat, when the draft rule allows it.
  action: ReactNode
  onFont: (field: FontField, token: string) => void
  onMark: (tag: "strong" | "em") => void
  onLink: () => void
  // The measuring copy: rendered once, hidden and inert, to size the bubble.
  measuring?: boolean
  onMeasure?: (bar: HTMLDivElement | null) => void
  focusHandlers?: { onFocus: () => void; onBlur: (event: FocusEvent<HTMLDivElement>) => void }
}

// The selection bubble: Add to chat, then on an editable deck the Family,
// Size and Weight selects and Bold, Italic and Link, as in the mock-up.
function DeckSelectionBar({ position, editable, bubble, options, action, onFont, onMark, onLink, measuring = false, onMeasure, focusHandlers }: SelectionBarProps) {
  return (
    <div
      ref={onMeasure}
      role={measuring ? undefined : "toolbar"}
      aria-label={measuring ? undefined : "Selection"}
      aria-hidden={measuring || undefined}
      inert={measuring || undefined}
      data-deck-bubble={measuring ? "measuring" : ""}
      className={cn(
        "fixed z-40 flex items-center gap-1 rounded-[var(--radius-card)]",
        editable && "border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-1 shadow-[var(--shadow-ambient)]",
        measuring && "pointer-events-none invisible",
      )}
      style={{ left: position.left, top: position.top }}
      {...focusHandlers}
    >
      {action}
      {editable ? (
        <>
          {action ? <span aria-hidden="true" className="mx-1 h-[18px] w-px bg-[var(--color-border-default)]" /> : null}
          {(Object.keys(FONT_FIELDS) as FontField[]).map((field) => {
            const items = [
              { value: DEFAULT_FONT, label: "Default" },
              ...options[field].map((option) => ({ value: option.token, label: option.label })),
            ]
            return (
              <label key={field} className="flex items-center gap-1.5 pl-1.5 text-[13px] text-[var(--color-muted)]">
                {FONT_LABELS[field]}
                <Select
                  value={bubble.fonts[field] ?? DEFAULT_FONT}
                  items={items}
                  onValueChange={(value) => {
                    if (value !== null) onFont(field, value === DEFAULT_FONT ? "" : value)
                  }}
                >
                  <SelectTrigger size="sm" aria-label={FONT_LABELS[field]} className="text-[13px] text-[var(--color-heading)]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {items.map((item) => (
                      <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </label>
            )
          })}
          <span aria-hidden="true" className="mx-1 h-[18px] w-px bg-[var(--color-border-default)]" />
          {([["strong", "Bold", BoldIcon], ["em", "Italic", ItalicIcon]] as const).map(([tag, label, Icon]) => (
            <Button
              key={tag}
              type="button"
              variant="quiet"
              size="icon-xs"
              aria-label={label}
              aria-pressed={bubble.marks[tag]}
              onPointerDown={(event) => event.preventDefault()}
              onClick={() => onMark(tag)}
              className="aria-pressed:bg-[var(--color-accent-tint-hi)] aria-pressed:text-[var(--color-accent)]"
            >
              <Icon aria-hidden="true" />
            </Button>
          ))}
          <Button
            type="button"
            variant="quiet"
            size="icon-xs"
            aria-label="Link"
            aria-pressed={bubble.marks.a}
            onPointerDown={(event) => event.preventDefault()}
            onClick={onLink}
            className="aria-pressed:bg-[var(--color-accent-tint-hi)] aria-pressed:text-[var(--color-accent)]"
          >
            <LinkIcon aria-hidden="true" />
          </Button>
        </>
      ) : null}
    </div>
  )
}

/** A type-on-page editor's conflict view (a deck's, an output's): the latest saved version and its two actions. */
export function DeckConflictView({
  children,
  loading,
  error,
  onReturn,
  onLoadLatest,
}: {
  // The latest saved version, read-only.
  children: ReactNode
  loading: boolean
  error: string | null
  onReturn: () => void
  onLoadLatest?: () => void
}) {
  return (
    <div role="alert" className="flex flex-col gap-3 rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-4">
      <h3 className="text-[15px] font-medium">Latest saved version</h3>
      {children}
      <div className="flex gap-2">
        <Button autoFocus type="button" variant="neutral" disabled={loading} onClick={onReturn}>Return to editor</Button>
        {onLoadLatest ? (
          <Button type="button" variant="dark" disabled={loading} onClick={onLoadLatest}>
            {loading ? "Loading…" : "Load latest"}
          </Button>
        ) : null}
      </div>
      {error ? <p className="text-[14px] text-[var(--color-heading)]">{error}</p> : null}
    </div>
  )
}
