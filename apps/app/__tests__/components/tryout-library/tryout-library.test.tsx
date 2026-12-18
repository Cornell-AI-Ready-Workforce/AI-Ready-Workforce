import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { renderToStaticMarkup } from "react-dom/server"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { sceneArt } from "@/components/tryout-library/art/scenes"
import { SCENARIOS } from "@/components/tryout-library/content"
import { TryoutLibrary } from "@/components/tryout-library/tryout-library"

const art = sceneArt()

// jsdom has no showModal or close; these stand-ins open and close the dialog as a browser does.
beforeEach(() => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.setAttribute("open", "")
    },
  })
  Object.defineProperty(HTMLDialogElement.prototype, "close", {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.removeAttribute("open")
    },
  })
})

afterEach(() => {
  vi.restoreAllMocks()
  Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal")
  Reflect.deleteProperty(HTMLDialogElement.prototype, "close")
  Reflect.deleteProperty(navigator, "clipboard")
})

function stubClipboard(writeText: (text: string) => Promise<void>) {
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } })
}

const card = (title: string) => screen.getByRole("button", { name: new RegExp(title) })

describe("tryout scenario library", () => {
  it("shows the featured assessment and the three skill-practice tiles with their facts", () => {
    render(<TryoutLibrary art={art} />)

    expect(screen.getByRole("heading", { level: 1, name: "Choose a scenario" })).toBeInTheDocument()
    for (const scenario of SCENARIOS) {
      const button = card(scenario.title)
      for (const text of [scenario.type, scenario.time, scenario.description, ...scenario.skills]) {
        expect(button).toHaveTextContent(text)
      }
    }
    expect(document.querySelector(".feature")).toHaveAttribute("data-scenario", "recovery-day")
    expect(document.querySelectorAll(".tile")).toHaveLength(3)
  })

  it("opens the preview sheet with a plain Begin link to the entry path", async () => {
    render(<TryoutLibrary art={art} />)
    await userEvent.click(card("Write a Public Notice"))

    const sheet = screen.getByRole("dialog", { name: "Write a Public Notice" })
    expect(sheet).toHaveAttribute("open")
    expect(sheet).toHaveTextContent("Morgan Reyes")
    expect(sheet).toHaveTextContent("Postmortem - wrong times in reminder emails (internal)")
    const begin = within(sheet).getByRole("link", { name: "Begin" })
    expect(begin.tagName).toBe("A")
    expect(begin).toHaveAttribute("href", "/tryout/public-notice")
  })

  it("copies the absolute entry link and names the result", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    render(<TryoutLibrary art={art} />)
    await userEvent.click(card("Review Customer Complaints"))
    await userEvent.click(screen.getByRole("button", { name: "Copy link" }))

    expect(writeText).toHaveBeenCalledWith(window.location.origin + "/tryout/customer-complaints")
    expect(screen.getByRole("status")).toHaveTextContent("Link copied")
  })

  it("shows the link itself when the clipboard refuses", async () => {
    stubClipboard(vi.fn().mockRejectedValue(new Error("denied")))
    render(<TryoutLibrary art={art} />)
    await userEvent.click(card("Write a Customer FAQ"))
    await userEvent.click(screen.getByRole("button", { name: "Copy link" }))

    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("Copy did not work. The link is " + window.location.origin + "/tryout/customer-faq"),
    )
  })

  it("closes on Escape and gives focus back to the card that opened it", async () => {
    render(<TryoutLibrary art={art} />)
    const feature = card("Recovery Day")
    await userEvent.click(feature)
    const sheet = screen.getByRole("dialog", { name: "Recovery Day" })

    fireEvent(sheet, new Event("cancel", { cancelable: true }))

    expect(sheet).not.toHaveAttribute("open")
    expect(feature).toHaveFocus()
  })

  it("draws every picture inline, with nothing to fetch", () => {
    for (const body of [...Object.values(art.bodies), art.wedge]) {
      const markup = renderToStaticMarkup(<svg>{body}</svg>)
      expect(markup).toContain("<path")
      expect(markup).not.toMatch(/href=|url\(|<image/)
    }
  })
})
